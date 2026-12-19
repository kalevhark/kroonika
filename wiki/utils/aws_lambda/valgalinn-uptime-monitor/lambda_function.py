"""
valgalinn.ee uptime watchdog
----------------------------
Triggered by EventBridge every 2 minutes.

Logic
  1. Load (or create) the monitor state item in DynamoDB.
  2. If a restart was just initiated -> checks are paused for PAUSE_MINUTES (default 5).
  3. HTTP-check the site. Up = status < 400 within timeout.
  4. DOWN  -> consecutive_failures += 1, e-mail alert.
             if consecutive_failures >= FAILURE_THRESHOLD and no restart pending:
                 restart the EC2 instance, SMS alert, set pause window.
  5. UP    -> if a restart was pending: e-mail "restart successful" confirmation.
             reset counters.

Everything is persisted in one DynamoDB item so the function stays stateless,
and a short lock column prevents two overlapping invocations from double-restarting.
"""

import json
import logging
import os
import socket
import ssl
import time
import urllib.error
import urllib.request
from decimal import Decimal

import boto3
from botocore.exceptions import ClientError

# --------------------------------------------------------------------------- #
# Configuration (all via environment variables)
# --------------------------------------------------------------------------- #
TABLE_NAME        = os.environ["STATE_TABLE"]                       # DynamoDB table
MONITOR_ID        = os.environ.get("MONITOR_ID", "valgalinn.ee")
URL               = os.environ.get("TARGET_URL", "https://valgalinn.ee")
INSTANCE_ID       = os.environ["INSTANCE_ID"]                       # i-0123456789abcdef0
RESTART_MODE      = os.environ.get("RESTART_MODE", "reboot")        # reboot | stop_start
FAILURE_THRESHOLD = int(os.environ.get("FAILURE_THRESHOLD", "3"))
PAUSE_MINUTES     = int(os.environ.get("PAUSE_MINUTES", "5"))
HTTP_TIMEOUT      = int(os.environ.get("HTTP_TIMEOUT", "10"))       # seconds
HTTP_RETRIES      = int(os.environ.get("HTTP_RETRIES", "2"))        # attempts per invocation
EMAIL_TOPIC_ARN   = os.environ["EMAIL_TOPIC_ARN"]                   # SNS topic w/ email subs
SMS_TOPIC_ARN     = os.environ.get("SMS_TOPIC_ARN", "")             # SNS topic w/ SMS subs
SMS_PHONE_NUMBER  = os.environ.get("SMS_PHONE_NUMBER", "")          # or direct E.164 number
LOCK_SECONDS      = int(os.environ.get("LOCK_SECONDS", "60"))

logger = logging.getLogger()
logger.setLevel(logging.INFO)

dynamodb = boto3.resource("dynamodb")
table = dynamodb.Table(TABLE_NAME)
ec2 = boto3.client("ec2")
sns = boto3.client("sns")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def now() -> int:
    return int(time.time())


def iso(ts: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(ts))


def check_site() -> tuple[bool, str, int | None, float | None]:
    """Return (is_up, detail, status_code, latency_seconds)."""
    last_detail = "unknown error"
    for attempt in range(1, HTTP_RETRIES + 1):
        started = time.monotonic()
        try:
            req = urllib.request.Request(
                URL,
                method="GET",
                headers={
                    "User-Agent": "AWS-Lambda-Uptime-Monitor/1.0",
                    "Cache-Control": "no-cache",
                },
            )
            ctx = ssl.create_default_context()
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT, context=ctx) as resp:
                latency = time.monotonic() - started
                code = resp.status
                resp.read(2048)  # touch the body so we know the origin really answers
                if code < 400:
                    return True, f"HTTP {code}", code, round(latency, 3)
                last_detail = f"HTTP {code}"
        except urllib.error.HTTPError as e:            # 4xx / 5xx
            last_detail = f"HTTP {e.code}"
            if e.code < 400:
                return True, last_detail, e.code, round(time.monotonic() - started, 3)
        except urllib.error.URLError as e:
            last_detail = f"URLError: {e.reason}"
        except (socket.timeout, TimeoutError):
            last_detail = f"timeout after {HTTP_TIMEOUT}s"
        except Exception as e:                          # noqa: BLE001
            last_detail = f"{type(e).__name__}: {e}"
        logger.warning("Check attempt %s/%s failed: %s", attempt, HTTP_RETRIES, last_detail)
        if attempt < HTTP_RETRIES:
            time.sleep(2)
    return False, last_detail, None, None


def get_state() -> dict:
    """Fetch state, creating the item on first run."""
    resp = table.get_item(Key={"monitorId": MONITOR_ID}, ConsistentRead=True)
    item = resp.get("Item")
    if item:
        return item
    item = {
        "monitorId": MONITOR_ID,
        "consecutiveFailures": Decimal(0),
        "lastStatus": "UNKNOWN",
        "lastCheckTs": Decimal(0),
        "pauseUntilTs": Decimal(0),
        "restartPending": False,
        "restartCount": Decimal(0),
        "lockUntilTs": Decimal(0),
    }
    try:
        table.put_item(Item=item, ConditionExpression="attribute_not_exists(monitorId)")
    except ClientError as e:
        if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        item = table.get_item(Key={"monitorId": MONITOR_ID}, ConsistentRead=True)["Item"]
    return item


def acquire_lock() -> bool:
    """Guard against overlapping invocations (retries, manual runs)."""
    try:
        table.update_item(
            Key={"monitorId": MONITOR_ID},
            UpdateExpression="SET lockUntilTs = :new",
            ConditionExpression="attribute_not_exists(lockUntilTs) OR lockUntilTs < :now",
            ExpressionAttributeValues={
                ":new": Decimal(now() + LOCK_SECONDS),
                ":now": Decimal(now()),
            },
        )
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def release_lock() -> None:
    table.update_item(
        Key={"monitorId": MONITOR_ID},
        UpdateExpression="SET lockUntilTs = :z",
        ExpressionAttributeValues={":z": Decimal(0)},
    )


def notify_email(subject: str, message: str) -> None:
    sns.publish(TopicArn=EMAIL_TOPIC_ARN, Subject=subject[:100], Message=message)
    logger.info("E-mail notification sent: %s", subject)


def notify_sms(message: str) -> None:
    text = message[:140]
    attrs = {"AWS.SNS.SMS.SMSType": {"DataType": "String", "StringValue": "Transactional"}}
    if SMS_TOPIC_ARN:
        sns.publish(TopicArn=SMS_TOPIC_ARN, Message=text, MessageAttributes=attrs)
    elif SMS_PHONE_NUMBER:
        sns.publish(PhoneNumber=SMS_PHONE_NUMBER, Message=text, MessageAttributes=attrs)
    else:
        logger.error("No SMS destination configured - SMS skipped: %s", text)
        return
    logger.info("SMS notification sent")


def restart_instance() -> str:
    """Restart the EC2 instance. Returns a human readable description."""
    if RESTART_MODE == "stop_start":
        ec2.stop_instances(InstanceIds=[INSTANCE_ID], Force=True)
        ec2.get_waiter("instance_stopped").wait(
            InstanceIds=[INSTANCE_ID], WaiterConfig={"Delay": 10, "MaxAttempts": 18}
        )
        ec2.start_instances(InstanceIds=[INSTANCE_ID])
        return "stop + start"
    ec2.reboot_instances(InstanceIds=[INSTANCE_ID])
    return "reboot"


# --------------------------------------------------------------------------- #
# Handler
# --------------------------------------------------------------------------- #
def lambda_handler(event, context):  # noqa: ARG001
    ts = now()
    state = get_state()

    # ---- 1. Pause window after a restart -------------------------------- #
    pause_until = int(state.get("pauseUntilTs", 0))
    if ts < pause_until:
        remaining = pause_until - ts
        logger.info("Checks paused for another %ss (restart in progress).", remaining)
        return {"action": "paused", "secondsRemaining": remaining}

    if not acquire_lock():
        logger.info("Another invocation holds the lock - skipping.")
        return {"action": "skipped_locked"}

    try:
        # ---- 2. Probe the site ------------------------------------------ #
        is_up, detail, code, latency = check_site()
        failures = int(state.get("consecutiveFailures", 0))
        restart_pending = bool(state.get("restartPending", False))
        result = {"url": URL, "up": is_up, "detail": detail, "latency": latency}

        # ---- 3a. Site is UP --------------------------------------------- #
        if is_up:
            if restart_pending:
                notify_email(
                    subject=f"[RESOLVED] {MONITOR_ID} is back online after EC2 restart",
                    message=(
                        f"Restart confirmation\n"
                        f"--------------------\n"
                        f"Site            : {URL}\n"
                        f"Status          : UP ({detail}, {latency}s)\n"
                        f"EC2 instance    : {INSTANCE_ID}\n"
                        f"Restart mode    : {RESTART_MODE}\n"
                        f"Restarted at    : {iso(int(state.get('lastRestartTs', ts)))}\n"
                        f"Verified at     : {iso(ts)}\n\n"
                        f"The restart was successful - monitoring resumes normally "
                        f"(every 2 minutes)."
                    ),
                )
                result["action"] = "recovered_after_restart"
            else:
                result["action"] = "up"

            table.update_item(
                Key={"monitorId": MONITOR_ID},
                UpdateExpression=(
                    "SET consecutiveFailures = :z, lastStatus = :s, lastCheckTs = :t, "
                    "lastSuccessTs = :t, restartPending = :f, lastDetail = :d, "
                    "pauseUntilTs = :z"
                ),
                ExpressionAttributeValues={
                    ":z": Decimal(0), ":s": "UP", ":t": Decimal(ts),
                    ":f": False, ":d": detail,
                },
            )
            logger.info("Site UP (%s, %ss)", detail, latency)
            return result

        # ---- 3b. Site is DOWN ------------------------------------------- #
        failures += 1
        upd = table.update_item(
            Key={"monitorId": MONITOR_ID},
            UpdateExpression=(
                "SET consecutiveFailures = :f, lastStatus = :s, lastCheckTs = :t, "
                "lastFailureTs = :t, lastDetail = :d"
            ),
            ExpressionAttributeValues={
                ":f": Decimal(failures), ":s": "DOWN", ":t": Decimal(ts), ":d": detail,
            },
            ReturnValues="ALL_NEW",
        )["Attributes"]
        failures = int(upd["consecutiveFailures"])
        result["consecutiveFailures"] = failures

        notify_email(
            subject=f"[ALERT {failures}/{FAILURE_THRESHOLD}] {MONITOR_ID} check failed",
            message=(
                f"Uptime check FAILED\n"
                f"-------------------\n"
                f"Site                : {URL}\n"
                f"Reason              : {detail}\n"
                f"Checked at          : {iso(ts)}\n"
                f"Consecutive failures: {failures} (threshold {FAILURE_THRESHOLD})\n"
                f"EC2 instance        : {INSTANCE_ID}\n\n"
                + (
                    "Threshold reached - an EC2 restart is being initiated.\n"
                    if failures >= FAILURE_THRESHOLD and not restart_pending
                    else "No restart yet - will re-check in 2 minutes.\n"
                )
            ),
        )

        # ---- 4. Threshold reached -> restart EC2 ------------------------ #
        if failures >= FAILURE_THRESHOLD and not restart_pending:
            try:
                mode = restart_instance()
                pause_until = ts + PAUSE_MINUTES * 60
                table.update_item(
                    Key={"monitorId": MONITOR_ID},
                    UpdateExpression=(
                        "SET restartPending = :t, lastRestartTs = :ts, "
                        "pauseUntilTs = :p, consecutiveFailures = :z, "
                        "restartCount = if_not_exists(restartCount, :z) + :one, "
                        "lastRestartMode = :m"
                    ),
                    ExpressionAttributeValues={
                        ":t": True, ":ts": Decimal(ts), ":p": Decimal(pause_until),
                        ":z": Decimal(0), ":one": Decimal(1), ":m": mode,
                    },
                )
                notify_sms(
                    f"{MONITOR_ID} DOWN {FAILURE_THRESHOLD}x. EC2 {INSTANCE_ID} "
                    f"restart ({mode}) started {iso(ts)}. Checks paused {PAUSE_MINUTES}min."
                )
                notify_email(
                    subject=f"[RESTART] EC2 {INSTANCE_ID} restarted for {MONITOR_ID}",
                    message=(
                        f"EC2 restart initiated\n"
                        f"---------------------\n"
                        f"Site         : {URL}\n"
                        f"Instance     : {INSTANCE_ID}\n"
                        f"Mode         : {mode}\n"
                        f"Initiated at : {iso(ts)}\n"
                        f"Last error   : {detail}\n\n"
                        f"Monitoring is paused until {iso(pause_until)} "
                        f"({PAUSE_MINUTES} minutes) to let the instance boot."
                    ),
                )
                result["action"] = "restart_initiated"
                result["pauseUntil"] = iso(pause_until)
            except ClientError as e:
                logger.exception("EC2 restart failed")
                notify_email(
                    subject=f"[CRITICAL] EC2 restart FAILED for {MONITOR_ID}",
                    message=f"Could not restart {INSTANCE_ID}: {e}\nSite still down: {detail}",
                )
                notify_sms(f"CRITICAL: EC2 {INSTANCE_ID} restart FAILED - manual action needed")
                result["action"] = "restart_failed"
                result["error"] = str(e)
        else:
            result["action"] = "failure_recorded"

        logger.warning("Site DOWN (%s) - failures=%s", detail, failures)
        return result

    finally:
        # keep the pause window intact; only drop the short concurrency lock
        try:
            if now() >= int(state.get("pauseUntilTs", 0)):
                release_lock()
        except Exception:  # noqa: BLE001
            logger.exception("Could not release lock")
