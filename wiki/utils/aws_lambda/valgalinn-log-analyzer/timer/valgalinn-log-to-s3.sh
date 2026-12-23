#!/usr/bin/env bash
#
# valgalinn-log-to-s3.sh — ship nginx access log to S3 (run by systemd timer, every 10 min)
#
# Modes:
#   incremental (default) — upload only the bytes appended since the last run, gzipped,
#                           as  valgalinn.access.log-<UTC stamp>.gz
#   full                  — upload the whole current log file every run
#
# Handles logrotate: if the inode changed or the file shrank, the tail of the rotated
# file is flushed first and the offset is reset, so no lines are lost or duplicated.
#
set -Eeuo pipefail

CONF=/etc/default/valgalinn-log-to-s3
[[ -r "$CONF" ]] && . "$CONF"

LOG_FILE="${LOG_FILE:-/home/ec2-user/django/kroonika/logs/valgalinn.access.log}"
S3_BUCKET="${S3_BUCKET:-valgalinn-logs}"
S3_PREFIX="${S3_PREFIX:-nginx/}"
MODE="${MODE:-incremental}"
STATE_DIR="${STATE_DIR:-/var/lib/valgalinn-log-to-s3}"
AWS_BIN="${AWS_BIN:-/usr/bin/aws}"
SSE="${SSE:-AES256}"
STORAGE_CLASS="${STORAGE_CLASS:-STANDARD}"
BASENAME="$(basename "$LOG_FILE")"
STATE="$STATE_DIR/offset"
LOCK="$STATE_DIR/.lock"

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" >&2; }
die() { log "ERROR: $*"; exit 1; }

command -v "$AWS_BIN" >/dev/null 2>&1 || AWS_BIN="$(command -v aws)" || die "aws CLI not found"
mkdir -p "$STATE_DIR"
exec 9>"$LOCK"
flock -n 9 || { log "another run in progress, skipping"; exit 0; }

put() {  # put <local-file> <s3-key-suffix>
  "$AWS_BIN" s3 cp "$1" "s3://${S3_BUCKET}/${S3_PREFIX}$2" \
      --only-show-errors --sse "$SSE" --storage-class "$STORAGE_CLASS"
}

# ---------------------------------------------------------------- full mode
if [[ "$MODE" == "full" ]]; then
  [[ -r "$LOG_FILE" ]] || die "cannot read $LOG_FILE"
  TMP="$(mktemp -t valgalinn-log.XXXXXX.gz)"
  trap 'rm -f "$TMP"' EXIT
  gzip -c -- "$LOG_FILE" > "$TMP"
  put "$TMP" "${BASENAME}.gz"
  log "full upload ok: $(stat -c%s "$TMP") gz bytes -> ${S3_PREFIX}${BASENAME}.gz"
  exit 0
fi

# --------------------------------------------------------- incremental mode
[[ -r "$LOG_FILE" ]] || die "cannot read $LOG_FILE"

CUR_INODE="$(stat -c%i -- "$LOG_FILE")"
CUR_SIZE="$(stat -c%s -- "$LOG_FILE")"
OFFSET=0 PREV_INODE=""
if [[ -r "$STATE" ]]; then
  read -r OFFSET PREV_INODE < "$STATE" || true
  [[ "$OFFSET" =~ ^[0-9]+$ ]] || OFFSET=0
fi

upload_range() {  # upload_range <file> <from-offset> <label>
  local src="$1" from="$2" label="$3" tmp key bytes
  bytes="$(stat -c%s -- "$src")"
  (( bytes > from )) || return 0
  tmp="$(mktemp -t valgalinn-chunk.XXXXXX.gz)"
  # tail -c +N is 1-based; streamed straight into gzip, never buffered in RAM
  tail -c "+$((from + 1))" -- "$src" | gzip -c > "$tmp"
  key="${BASENAME}-$(date -u +%Y%m%dT%H%M%SZ)${label}.gz"
  put "$tmp" "$key"
  log "uploaded $((bytes - from)) raw bytes ($(stat -c%s "$tmp") gz) -> ${S3_PREFIX}${key}"
  rm -f "$tmp"
}

# logrotate detection: inode changed or file truncated -> flush rotated tail first
if [[ -n "$PREV_INODE" && "$PREV_INODE" != "$CUR_INODE" ]] || (( CUR_SIZE < OFFSET )); then
  log "rotation detected (inode ${PREV_INODE:-none} -> $CUR_INODE, size $CUR_SIZE, offset $OFFSET)"
  for ROT in "${LOG_FILE}.1" "${LOG_FILE}.0"; do
    if [[ -r "$ROT" ]]; then
      upload_range "$ROT" "$OFFSET" "-rotated"
      break
    fi
  done
  OFFSET=0
fi

upload_range "$LOG_FILE" "$OFFSET" ""
printf '%s %s\n' "$CUR_SIZE" "$CUR_INODE" > "$STATE"
log "state saved: offset=$CUR_SIZE inode=$CUR_INODE"
