#!/bin/bash
# /stock 실행기: 단일 종목을 멀티 agent로 분석해 리포트를 만들고 결과 요약(JSON)을 출력합니다.
#
# 사용법:
#   ./stock.sh <종목명|코드>          서버(.env의 url, username)에서 실행. 뷰어 '종목 리포트' 목록에 표시됩니다.
#   ./stock.sh --local <종목명|코드>  로컬에서 실행 (daily_report/stock/에 저장)
#
# 종목을 못 찾으면 'NOT_FOUND: ...'를 출력하고 종료 코드 2로 끝납니다.
set -euo pipefail
cd "$(dirname "$0")"

LOCAL=0
if [ "${1:-}" = "--local" ]; then LOCAL=1; shift; fi
Q="$*"
if [ -z "$Q" ]; then
  echo "사용법: $0 [--local] <종목명|코드>   예: $0 삼성전자, $0 NVDA" >&2
  exit 1
fi

if [ "$LOCAL" = 1 ]; then
  TZ=Asia/Seoul exec python3 -m agents.stock "$Q"
fi

set -a; . ./.env; set +a
HOST=$(echo "$url" | sed -E 's#^[a-z]+://##; s#[:/].*$##')
QE=$(printf '%q' "$Q")
ssh -o BatchMode=yes -o ConnectTimeout=10 "$username@$HOST" \
  "cd ~/quant && TZ=Asia/Seoul PATH=\$HOME/.local/bin:\$PATH python3 -m agents.stock $QE"
echo "VIEWER: https://$HOST/quant/"
