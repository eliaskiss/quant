---
description: 종목 하나를 멀티 agent로 분석해 단일 종목 리포트를 만듭니다 (예: /stock 삼성전자, /stock NVDA)
argument-hint: <종목명 또는 코드> [--local]
allowed-tools: Bash(./stock.sh:*)
---

"$ARGUMENTS" 종목을 멀티 agent(기술·재무·뉴스·포트폴리오·리스크·조정자)로 분석합니다.

1. 인자가 비어 있으면 실행하지 말고 사용법(`/stock 삼성전자`, `/stock NVDA`, 로컬 실행은 `/stock --local 삼성전자`)을 알려 주세요.
2. 프로젝트 루트에서 `./stock.sh $ARGUMENTS`를 실행합니다. 기본은 서버에서 실행하며 약 3분 걸리므로 timeout은 600000ms로 둡니다.
3. 출력이 `NOT_FOUND:`로 시작하면 그 메시지를 전하고 다른 종목명이나 코드를 물어봅니다.
4. 성공하면 출력된 JSON을 읽어 한국어 표로 요약합니다.
   - 종목(이름, 심볼, 주식/ETF), 추세 상태, 종가와 기준일
   - 최종 판정과 규칙 근거(`rule_reasons`)
   - agent별 판정: 기술·재무·뉴스·포트폴리오(`verdicts`), 리스크(`risk`, `risk_triggers`)
   - 조정자 요약(`coordinator`)과 확인할 점(`checkpoints`)
   - 리포트 링크: 서버 실행이면 `VIEWER:` 줄의 주소 뒤에 JSON의 `viewer` 값을 붙인 주소, 로컬 실행이면 `page` 경로
5. `others`가 있으면 "검색어와 정확히 일치하지 않아 첫 후보로 분석함, 다른 후보: ..."라고 알려 줍니다.
6. 숫자는 JSON에 있는 값만 쓰고, 마지막에 투자 자문이 아니라는 문구를 붙입니다.
