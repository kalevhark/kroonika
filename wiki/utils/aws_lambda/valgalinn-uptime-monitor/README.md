# valgalinn.ee uptime watchdog — deploy & operate
## IAM user policies needed:
IAMFullAccess
CloudWatchEventsFullAccess
AWSLambda_FullAccess
AWSCloudFormationFullAccess
AmazonDynamoDBFullAccess

## Files
| file | purpose |
|---|---|
| `lambda_function.py` | the handler (pure stdlib + boto3, no dependencies, no layer needed) |
| `template.yaml` | AWS SAM template: Lambda + DynamoDB + 2 SNS topics + EventBridge 2-min rule + IAM |

## Deploy
```bash
sam build
sam deploy --guided \
  --parameter-overrides \
    InstanceId=i-0123456789abcdef0 \
    AlertEmail=ops@valgalinn.ee \
    AlertPhone=+3725123456
```
Then **confirm the e-mail subscription** in the inbox (SNS sends a confirmation link).

## DynamoDB item (single row, PK `monitorId = valgalinn.ee`)
| attribute | meaning |
|---|---|
| `consecutiveFailures` | counter, resets to 0 on success or after restart |
| `lastStatus` | `UP` / `DOWN` / `UNKNOWN` |
| `lastCheckTs`, `lastSuccessTs`, `lastFailureTs`, `lastRestartTs` | epoch seconds |
| `restartPending` | `true` between restart and first successful check → drives the confirmation e-mail |
| `pauseUntilTs` | checks are skipped while `now < pauseUntilTs` (5-minute cooldown) |
| `lockUntilTs` | 60 s concurrency lock, prevents double restarts from retries |
| `restartCount` | lifetime restart counter |
| `lastDetail` | last error string / HTTP code |

## Behaviour
1. **Every 2 min** EventBridge invokes the Lambda.
2. Each invocation does up to 2 HTTP GETs (10 s timeout) before declaring DOWN — avoids restarts caused by a single dropped packet.
3. **Every failure → e-mail** `[ALERT n/3]`.
4. **3rd consecutive failure → EC2 restart + SMS** + restart e-mail, counter reset, checks paused 5 min.
5. **First success after a restart → confirmation e-mail** `[RESOLVED] … back online`.
6. If the restart API call itself fails → `[CRITICAL]` e-mail **and** SMS.

## Tuning knobs (env vars, no code change)
- `RESTART_MODE=reboot` (fast, keeps instance store + IP) or `stop_start` (full power cycle — if you use this, raise Lambda `Timeout` to 300 s; note an instance without an Elastic IP gets a **new public IP**).
- `FAILURE_THRESHOLD`, `PAUSE_MINUTES`, `HTTP_TIMEOUT`, `HTTP_RETRIES`.

## Local / manual test
```bash
aws lambda invoke --function-name valgalinn-uptime-monitor out.json && cat out.json
# force the failure path:
aws lambda update-function-configuration --function-name valgalinn-uptime-monitor \
  --environment "Variables={TARGET_URL=https://valgalinn.ee/__nope__,...}"
# reset state:
aws dynamodb delete-item --table-name website-monitor-state \
  --key '{"monitorId":{"S":"valgalinn.ee"}}'
```

## Notes / gotchas
- **SMS**: a brand-new AWS account is in the SNS *SMS sandbox* — verify the destination number first, or request production access. Estonian numbers also need an origination identity / sender ID in some regions; `eu-central-1` and `eu-west-1` work well for EE.
- `ReservedConcurrentExecutions: 1` + the DynamoDB lock guarantee only one check runs at a time.
- Lambda runs outside your VPC, so it checks the site exactly as a real visitor does. Don't attach it to the VPC unless you add a NAT gateway.
- If the EC2 box also hosts the DNS/front proxy, consider adding a second target URL (health endpoint) for a more precise signal.
