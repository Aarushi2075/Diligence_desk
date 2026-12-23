#!/usr/bin/env bash
# Show application logs (metadata only; no document content is ever logged).
#   make logs                 local: last 200 lines of .localdata/logs/*.jsonl
#   make logs RUN=run_abc     local: only lines for that run
#   make logs ENV=aws SINCE=30m [RUN=run_abc] [PROFILE=dd-admin]
#                             CloudWatch via your SSO session (aws sso login --profile ...)
set -euo pipefail
cd "$(dirname "$0")/.."
ENV="${ENV:-local}"; RUN="${RUN:-}"; SINCE="${SINCE:-30m}"; PROFILE="${PROFILE:-${AWS_PROFILE:-}}"
if [[ "$ENV" == "local" ]]; then
  shopt -s nullglob; files=(.localdata/logs/*.jsonl)
  [[ ${#files[@]} -eq 0 ]] && { echo "no local logs yet (.localdata/logs/)"; exit 0; }
  if [[ -n "$RUN" ]]; then grep -hE "\"run_id\": ?\"$RUN\"" "${files[@]}" | tail -n 500; else tail -q -n 200 "${files[@]}"; fi
  exit 0
fi
command -v aws >/dev/null || { echo "aws CLI not installed"; exit 1; }
args=(--region ap-southeast-2 --since "$SINCE" --format short)
[[ -n "$PROFILE" ]] && args+=(--profile "$PROFILE")
[[ -n "$RUN" ]] && args+=(--filter-pattern "{ \$.run_id = \"$RUN\" }")
for fn in api worker; do
  group="/aws/lambda/diligence-desk-demo-${fn}"
  echo "== ${group}"
  aws logs tail "$group" "${args[@]}" || true
done
