#!/bin/bash
# cron: 매일 07:00(KST) 상승전환 리포트 생성
# 터미널에서 실행하면 단계별 진행 상황을 화면에 출력하면서 로그 파일에도 기록하고,
# cron(터미널 없음)에서는 로그 파일에만 기록합니다.
set -o pipefail
cd "$(dirname "$0")" || exit 1
# 서버 시간대와 관계없이 리포트 날짜·생성 시각은 KST 기준
export TZ=Asia/Seoul
export PATH="$HOME/.local/bin:$PATH"
mkdir -p logs
LOG=logs/daily_report.log
if [ -t 1 ]; then
  /usr/bin/python3 -u daily_report.py 2>&1 | tee -a "$LOG"
else
  /usr/bin/python3 -u daily_report.py >> "$LOG" 2>&1
fi
