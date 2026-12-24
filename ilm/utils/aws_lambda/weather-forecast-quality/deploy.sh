#!/usr/bin/env bash
# deploy.sh - Lambda (raport) + tunnine EventBridge ajastus
#             ning juhised bash-logikoguja paigaldamiseks serverisse.
set -euo pipefail

REGION=${REGION:-eu-west-1}
BUCKET=${BUCKET:-valgalinn-logs}
FUNC=${FUNC:-weather-forecast-quality}
ROLE_NAME=${ROLE_NAME:-weather-forecast-quality-role}
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)

echo "== IAM roll =="
aws iam get-role --role-name "$ROLE_NAME" >/dev/null 2>&1 || aws iam create-role \
  --role-name "$ROLE_NAME" \
  --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow",
     "Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
aws iam put-role-policy --role-name "$ROLE_NAME" \
  --policy-name weather-forecast-quality --policy-document file://iam-policy.json

echo "== pakend =="
rm -f function.zip && zip -q function.zip lambda_function.py

echo "== Lambda =="
if aws lambda get-function --function-name "$FUNC" --region "$REGION" >/dev/null 2>&1; then
  aws lambda update-function-code --function-name "$FUNC" --zip-file fileb://function.zip \
      --region "$REGION" >/dev/null
else
  aws lambda create-function --function-name "$FUNC" --runtime python3.12 \
      --handler lambda_function.lambda_handler --zip-file fileb://function.zip \
      --role "arn:aws:iam::${ACCOUNT}:role/${ROLE_NAME}" \
      --timeout 300 --memory-size 1024 --region "$REGION" >/dev/null
fi
aws lambda update-function-configuration --function-name "$FUNC" --region "$REGION" \
  --environment "Variables={BUCKET=$BUCKET,WEATHER_PREFIX=weather/,REPORT_PREFIX=reports/,MAX_DAYS=370,REPORT_TZ=Europe/Tallinn,LOG_TZ=Europe/Tallinn}" >/dev/null

echo "== ajastus: kord tunnis (iga tunni 5. minutil) =="
aws events put-rule --name "${FUNC}-hourly" \
    --schedule-expression "cron(5 * * * ? *)" --region "$REGION" >/dev/null
aws lambda add-permission --function-name "$FUNC" --statement-id events-hourly \
    --action lambda:InvokeFunction --principal events.amazonaws.com \
    --source-arn "arn:aws:events:${REGION}:${ACCOUNT}:rule/${FUNC}-hourly" \
    --region "$REGION" >/dev/null 2>&1 || true
aws events put-targets --rule "${FUNC}-hourly" --region "$REGION" \
    --targets "Id"="1","Arn"="arn:aws:lambda:${REGION}:${ACCOUNT}:function:${FUNC}" >/dev/null

cat <<'EOF'

== Serveri pool: bash-logikoguja (kord tunnis) ==
  sudo useradd -r -s /usr/sbin/nologin weather || true
  sudo install -d -o weather -g weather /home/ec2-user/bin /var/lib/kroonika.weather-shipper
  sudo install -m 0755 weather-log-shipper.sh /home/ec2-user/bin
  sudo cp kroonika.weather-log-shipper.service kroonika.weather-log-shipper.timer /etc/systemd/system/
  sudo systemctl daemon-reload
  sudo systemctl enable --now kroonika.weather-log-shipper.timer

  # kontroll
  sudo -u weather /home/ec2-user/bin/kroonika.weather-log-shipper.sh --dry-run -v
  sudo systemctl start kroonika.weather-log-shipper.service
  journalctl -u kroonika.weather-log-shipper.service -n 30 --no-pager
  systemctl list-timers kroonika.weather-log-shipper.timer

  # alternatiiv ilma systemd'ita (cron):
  # 0 * * * * /home/ec2-user/bin/kroonika.weather-log-shipper.sh >/dev/null
EOF
echo "Valmis. Raport: s3://${BUCKET}/reports/weather-forecast-quality.html"
