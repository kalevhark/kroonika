
from datetime import datetime
import json
import re
import subprocess
from zoneinfo import ZoneInfo

import boto3
from django.http import HttpRequest
import redis

EST_TZ = ZoneInfo("Europe/Tallinn")

def get_aws_log_data_old(
    request: HttpRequest = None
) -> list:
    r = redis.Redis(host='localhost', port=6379, decode_responses=True)
    reports = [
        "aws_compute_resource_usage",
        "aws_cpucredit_balance",
        "valgalinn_access_log_requests_total",
        "valgalinn_access_log_requests_403",
        "valgalinn_access_log_requests_bots"
    ]
    aws_data = {}
    for report in reports:
        if report in ["aws_compute_resource_usage", "aws_cpucredit_balance"]:
            data = json.loads(r.get(report))
            aws_data[report] = {
                str(int(el['Timestamp'])): el
                for el
                in data
            }
        else:
            aws_data[report] = json.loads(r.get(report))

    monitoring_data = []
    AWS_CPUCREDIT_BALANCE_MAX = 576

    for timestamp in sorted(aws_data["aws_compute_resource_usage"].keys(), reverse=True):
        dt_local = timestamp
        # dt_local = datetime.fromtimestamp(int(timestamp) / 1000).astimezone(ZoneInfo('Europe/Tallinn')).isoformat()

        try:
            aws_compute_resource_usage = aws_data["aws_compute_resource_usage"][timestamp]['Average']
        except:
            aws_compute_resource_usage = None

        try:
            aws_cpucredit_balance = aws_data["aws_cpucredit_balance"][timestamp][
                                        'Average'] / AWS_CPUCREDIT_BALANCE_MAX * 100
        except:
            aws_cpucredit_balance = None

        try:
            valgalinn_access_log_requests_total = aws_data["valgalinn_access_log_requests_total"][timestamp]['ip']
        except:
            valgalinn_access_log_requests_total = None

        try:
            valgalinn_access_log_requests_403 = aws_data["valgalinn_access_log_requests_403"][timestamp]['ip']
        except:
            valgalinn_access_log_requests_403 = None

        try:
            valgalinn_access_log_requests_bots = aws_data["valgalinn_access_log_requests_bots"][timestamp]['ip']
        except:
            valgalinn_access_log_requests_bots = None

        monitoring_data.append(
            [
                dt_local,
                aws_compute_resource_usage,
                aws_cpucredit_balance,
                valgalinn_access_log_requests_total,
                valgalinn_access_log_requests_403,
                valgalinn_access_log_requests_bots,
            ]
        )
    return monitoring_data


def get_aws_log_data(
    request: HttpRequest = None
) -> list:

    reports = [
        "aws_compute_resource_usage",
        "aws_cpucredit_balance",
        "latest-per_5min",
    ]
    
    monitoring_data = []
    AWS_CPUCREDIT_BALANCE_MAX = 576

    # Create S3 client
    s3 = boto3.client(
        "s3",
    )
    # Store bucket name
    bucket_name = "valgalinn-logs"

    # Read an object from the bucket
    response = s3.get_object(
        Bucket=bucket_name, 
        Key=f"reports/valgalinn/{reports["aws_compute_resource_usage"]}.json"
    )
    # Read the object’s content as text
    object_content = response["Body"].read()

    monitoring_data["aws_compute_resource_usage"] = json.loads(object_content)

    return monitoring_data


def get_aws_restarts_data(
    request: HttpRequest = None,
    hours: int = 24
) -> list:
    # r = redis.Redis(host='localhost', port=6379, decode_responses=True)
    # report = 'restarts_from_journal'
    # data = json.loads(r.get(report))
    # data.sort(reverse=True)
    # return data
    now = datetime.now(EST_TZ)
    try:
        # --list-boots shows all boots; --no-pager prevents the UI hang
        cmd = ['journalctl', '--list-boots', '--no-pager']
        output = subprocess.check_output(cmd, text=True)
        
        lines = output.strip().split('\n')
        restarts = []
        for line in lines:        
            # Example line format:
            # 0 8c2b53... Mon 2023-10-23 14:05:00 UTC—Mon 2023-10-23 15:00:00 UTC
            
            # Regex to find the first timestamp in the line
            match = re.search(r'\w{3} (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \w+)', line)
            
            if match:
                dt_str = match.group(1)[:19]
                dt_aware = datetime.datetime.strptime(dt_str, '%Y-%m-%d %H:%M:%S').astimezone(tz=EST_TZ)
                if now - dt_aware < datetime.timedelta(hours=hours):
                    restarts.append(dt_aware.isoformat())
                    # restarts.append(dt.datetime.strptime(dt_str, '%Y-%m-%d %H:%M:%S').timestamp() * 1000)
        return restarts.sort(reverse=True)
    except Exception as e:
        return [f'Last restart status: error {e}']