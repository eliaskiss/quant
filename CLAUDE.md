# quant

ETF·주식 투자 분석 작업 폴더입니다. 2026-11-12 Claude Code 세션에서 진행한 분석 스크립트와 결과, 그리고 매일 생성되는 상승전환 리포트를 담고 있습니다.

## 폴더 구조

| 경로 | 내용 |
|---|---|
| `dca.py` | SPY·SCHD 적립식 시뮬레이션. 매월 1일 100만원, 2021-12~2026-11, 원화 기준, 배당 포함 |
| `dca2.py` | `dca.py`에 QQQ, KODEX 200(069500.KS)을 추가한 버전 |
| `trend10.py` | 10년 안정성 지표: CAGR, 변동성, MDD, Ulcer Index, 로그가격 R², 12개월 보유 시 수익 확률 |
| `mix.py` | 4종목 배분 백테스트. 원화 기준, 연 1회 리밸런싱. 실행 시 `trend10.py`를 exec하므로 이 폴더에서 실행해야 합니다. |
| `turn.py` | 추세 전환 판정 엔진. 대상은 SPY 30, QQQ 30, KODEX 200 50개(`LIMITS`). `run_all()`, `analyze(sym)`, `parse_sa()` 제공 |
| `turn.json` | `turn.py`를 단독 실행할 때 생성됩니다. 다른 코드에서는 읽지 않습니다. |
| `daily_report.py` | 상승전환 HTML 리포트 생성기 |
| `holdings_report.py` | 보유종목 분석 섹션(기술적 분석·펀더멘털·최근 시황). `python3 holdings_report.py NVDA 005930.KS`로 단독 확인(`cache/holdings_preview.html`). 재무제표는 `cache/financials.json`에 7일 캐시 |
| `portfolio/portfolio.json` | 사용자의 보유종목 목록(git 제외, **서버 파일이 원본**, 배포가 덮어쓰지 않음). 뷰어 '보유종목 관리'(`/portfolio`)에서 추가·삭제하며, 저장·검색 코드는 `viewer/portfolio.py`. ETF 구성종목을 담는 `holdings/`와는 다름 |
| `fundamentals.py` | 매수 후보 재무 조회·등급(`get_many`, `grade`). 캐시는 `fund_cache.json` |
| `run_daily.sh` | cron 진입점. 로그는 `logs/daily_report.log`에 쌓입니다. |
| `daily_report/` | `YYYY-MM-DD.html`, `latest.html`, `data/YYYY-MM-DD.json`(판정 스냅샷, 전일 비교용) |
| `viewer/` | 리포트 웹 뷰어(docker, 로그인 필요). 운영 주소는 `https://linefaber.store/quant`이며, 7007은 서버 `127.0.0.1`에만 열고 Caddy(`albacat_backend` 컨테이너)가 `/quant`를 넘깁니다. 이 설정은 `../albacat_backend/caddy/Caddyfile`에도 있어야 합니다(albacat 배포가 서버 Caddyfile을 덮어씀). 하위경로는 `BASE_PATH`, 접속자 IP는 `TRUST_PROXY`로 처리하며 compose는 `COOKIE_SECURE=1`입니다. `server.py`(표준 라이브러리), `passwd.py`(계정 관리), 로그인 정보는 `viewer/config/users.json`(git 제외, PBKDF2 해시). `docker compose up -d --build`로 실행하며 `daily_report/`를 읽기 전용으로 마운트합니다. users.json은 수정하면 재시작 없이 반영됩니다. |
| `deploy.sh` | `.env`(url, username)의 Lightsail 서버 `~/quant`로 배포. 코드 rsync, 기존 리포트·holdings는 서버에 없는 파일만 복사, users.json은 서버에 없을 때만 복사(`--users`로 덮어쓰기). 뷰어 이미지는 **로컬에서 빌드**(`--provenance=false --sbom=false`로 ID 고정)해 `docker save | gzip | ssh docker load`로 보내고, 서버 이미지 ID가 같으면 전송을 생략합니다. 서버는 빌드하지 않고(`up --no-build --pull never`) 교체 후 라벨 `app=quant-report-viewer` 또는 이름 `quant-report-viewer`인 이미지 중 최신 것만 남기고 모두 삭제합니다(다른 프로젝트 이미지는 대상 아님). cron 등록(서버 TZ가 UTC라 `0 22 * * *` = 07:00 KST, 기존 cron 보존). `--run`은 배포 후 리포트를 즉시 생성. 서버 apt에 깨진 postgresql 저장소가 있어 `apt-get update`는 실패해도 계속 진행합니다. 외부 7007 접속은 사용하지 않으며(Lightsail 방화벽에서 열 필요 없음), 배포 끝에 `https://<url>/quant/login` 응답을 확인합니다. **배포 전에 `git pull`로 최신인지 확인합니다**(뒤처진 작업 폴더에서 배포하면 서버 코드가 옛 버전으로 덮어써짐). |
| `collect/` | 멀티 agent 파이프라인 데이터 계층(설계 `docs/agents_design.md` 1단계). `python3 -m collect.run`으로 고정 ETF 5종, 네이버 테마, 한·미 거래대금 상위 100, 미국 테마 ETF·구성종목, 공포지수(CNN·VIX·코인·한국 합성)를 `daily_report/data/collect/YYYY-MM-DD.json`에 저장합니다. 모듈: `prices`(한국은 네이버 fchart, 그 외 Yahoo, 일 단위 캐시, 장중 미완성 봉 제외), `kr_market`, `us_market`, `events`(실적·배당락일, 한국 공시), `sentiment`, `http`(호스트별 간격·429 재시도, Yahoo는 UA `Mozilla/5.0`) |
| `agents/` | 멀티 agent(헤드리스 `claude -p`, 구독 인증). `llm.py`(공통 호출: `--json-schema`, 1회 재시도, 같은 날 같은 입력이면 `daily_report/data/llm/YYYY-MM-DD/`에 저장된 결과 재사용, `ANTHROPIC_API_KEY` 제거, `QUANT_LLM=0`이면 건너뜀), `prompts.py`(공통 프롬프트 6.1), `select.py`(2단계 선정 agent a·b: `python3 -m agents.select [--no-llm]` → `daily_report/data/select/YYYY-MM-DD.json`), `analyze.py`(3단계 분석 agent 기술·재무·뉴스·포트폴리오: `python3 -m agents.analyze [--no-llm] [SYM ...]` → `daily_report/data/analyze/YYYY-MM-DD.json`, 심볼 지정 시 `analyze/stock/`), `decide.py`(4단계 리스크·판정 규칙·조정자: `python3 -m agents.decide [--no-llm] [SYM ...]` → `daily_report/data/decide/YYYY-MM-DD.json`. R1·R2는 코드, R3·R4는 opus가 판정하되 R3 전제 조건은 코드가 확인. 판정은 코드 규칙이고 조정자는 서술만, `decision_echo` 불일치 시 서술 폐기) |
| `collect/etf_weights.py` | 고정 ETF 5종 구성종목 비중(포트폴리오 agent 겹침 계산). KODEX 200·SPY·QQQ는 holdings 전체, KODEX 코스닥150은 stockanalysis 상위 10, SCHD는 상위 25 |
| `stock.sh`, `.claude/commands/stock.md` | `/stock <종목명|코드>` 단일 종목 분석. `agents/stock.py`가 네이버 자동완성으로 종목을 찾고(한국 이름·코드, 미국 한글명·영문명·티커, ETF) analyze → decide를 그 종목 하나로 실행해 `daily_report/stock/{심볼}_{날짜}.html`을 만듭니다(LLM 6회, 약 1~3분). `stock.sh`는 기본으로 서버에서 실행(`--local`은 로컬). 뷰어 상단 '종목 리포트' 목록(`/?s=이름`, 페이지는 `/s/이름.html`)에서 봅니다 |
| `cache/` | `collect/` 캐시(일봉, ETF 구성종목, 일정). git 제외, 배포 시 서버 파일 보존 |
| `docs/agents_design.md` | 주식분석 멀티 agent 설계 문서 (확정본, 구현 단계 표 포함) |
| `holdings/` | 보유종목 원본(`spy.xlsx`, `qqq.html`, `k200_sa.html`), 전체 구성종목 CSV(`qqq_full.csv`, `k200_full.csv`), 한글명 캐시(`kr_names.json`) |

## 매일 리포트

| 항목 | 내용 |
|---|---|
| 스케줄 | 서버 cron `0 22 * * *` UTC = 07:00 KST (`deploy.sh`가 등록). 로컬 crontab 줄은 주석 처리 상태 |
| 처리 순서 | 1) ETF 구성종목 파일 갱신(실패하면 기존 파일 유지) 2) `turn.run_all()` 3) 주요 ETF·시장경제·시장심리 조회(시장심리는 `data/collect/날짜.json`에 저장하며 `/stock`도 읽음) 4) 보유종목 분석(`holdings_report.section`) 5) HTML과 JSON 저장 6) 직전 JSON과 비교해 신규 전환(NEW)과 이탈 종목 표시. 멀티 agent 파이프라인(`agents/pipeline.py`)은 2026-12-30부터 매일 리포트에서 실행하지 않으며, `agents/`는 `/stock`에서만 씁니다 |
| 리포트 섹션 | **주요 ETF**(SPY·QQQ·SCHD·JEPQ·KODEX 200) / **시장경제**(원/달러, 원/100엔, 국내 금 1돈(KRX 금 1g × 3.75, `fetch_krx_gold`, 네이버 `front-api/marketIndex/prices`의 `M04020000`), 국제 금 `GC=F`, WTI `CL=F`, 미국 10년물 `^TNX`·5년물 `^FVX`): 전일 대비 값·%와 6개월 그래프(`MARKET`·`fetch_market`) / **시장심리**(CNN 공포·탐욕, VIX, 한국 합성, 코인) / 상승전환 확인 / 전환 진행 / 전체 종목 / **보유종목 분석**. 하단(footer)은 없으며 실행 로그는 `logs/daily_report.log`에서 봅니다. 투자 자문이 아니라는 안내는 보유종목 섹션 끝에 있습니다 |
| 재무 분석 (`fundamentals.py`) | 코스닥(.KQ)은 `/quote/kosdaq/{code}/`, 코스피는 `/quote/krx/{code}/`. 분석 대상 종목만 stockanalysis.com의 `/statistics/`(PER, 선행 PER, PBR, PEG, ROE, 영업이익률, FCF 마진, 부채비율, 3년 매출성장 전망, 배당)와 메인 페이지(Sector)를 조회합니다. `fund_cache.json`에 7일 캐시하고, 실패하면 오래된 캐시를 씁니다. 4개 축(가치·수익성·안정성·성장)의 통과 비율로 A/B/C/D 등급을 매기며, 평가 가능 축이 2개 미만이면 N/A입니다. 금융업(Sector가 Financials)은 PBR·ROE 기준을 쓰고 안정성은 평가하지 않습니다. D등급은 멀티 agent 판정에서 '제외'가 됩니다. 상세 기준은 `fundamentals.py` docstring에 있습니다. |
| 보유종목 분석 (`holdings_report.py`) | 기술: 이동평균선(5·20·50·120·200일), 거래량, MACD, 볼린저밴드, 6개월 고점·저점 피보나치 되돌림, RSI, 52주 범위를 일봉 종가로 계산하고 6개월 SVG 그래프로 표시(뷰어 CSP 때문에 스크립트 없음). 펀더멘털: `fundamentals.py` 지표·등급과 stockanalysis 재무제표(최근 12개월 + 5개 회계연도), ETF와 우선주는 재무 페이지가 없어 생략. 최근 시황: 시장 대표 ETF(코스피 KODEX 200, 코스닥 KODEX 코스닥150, 미국 SPY) 대비 1일·1주·1개월·3개월 등락은 코드가 계산하고, LLM(opus, 5종목당 1회)이 상단 시장 지표·시장심리와 네이버·Yahoo RSS의 최근 14일 기사를 근거로 흐름, 시장 환경, 상승·하락 요인, 지켜볼 점을 분석. 뉴스 목록과 링크는 사용자 요청(2026-12-30)으로 싣지 않음. LLM 실패나 `QUANT_LLM=0`이면 등락 비교 표만 표시 |
| 멀티 agent (`/stock` 전용) | 선정·분석·판정 규칙은 `docs/agents_design.md`에 있습니다. LLM은 Claude Code CLI(구독 인증, `ANTHROPIC_API_KEY`는 호출 환경에서 제거, cron PATH 대비 `CLAUDE_BIN`), 같은 날 같은 입력이면 `daily_report/data/llm/`의 결과를 재사용합니다. LLM 끄기: `QUANT_LLM=0` |
| 수동 실행 | `./run_daily.sh` 또는 `python3 daily_report.py` |
| 분석 대상 수 | `turn.py`의 `LIMITS = {"SPY": 30, "QQQ": 30, "KODEX200": 50}`. 소스가 부족하면 받을 수 있는 만큼만 분석하고, 리포트 상단에 "(요청 N개, 소스 한계)"로 표시합니다. |
| 전체 목록 CSV | `holdings/qqq_full.csv`, `holdings/k200_full.csv`가 있으면 stockanalysis보다 우선 사용합니다. 형식은 헤더 1줄 + `ticker,name,weight(%)`이고, 한국 종목은 6자리 코드입니다. `daily_report.py`가 매일 자동으로 다시 만들며(`build_k200_csv`, `build_qqq_csv`), 갱신에 실패하면 기존 파일을 유지합니다. 수동으로 넣은 파일은 다음 실행에서 덮어써집니다. |
| 종목 링크 | 종목명 오른쪽에 국기(한국 `.KS`·`.KQ`는 태극기, 그 외는 성조기, `daily_report.py`의 `flag`, CSS 데이터 URI SVG)를 표시합니다. 종목명을 누르면 TradingView 차트(`https://kr.tradingview.com/chart/dt1Wuwdx/?symbol=`)가 새 탭으로 열립니다. 한국 종목은 `KRX:005930` 형식이고, 미국 종목은 Yahoo `exchangeName`을 TradingView 거래소로 바꿉니다(`daily_report.py`의 `TV_EXCH`: NMS → NASDAQ, NYQ → NYSE, PCX → AMEX). `BRK-B`는 `NYSE:BRK.B`로 바꿉니다. |
| 종목 한글명 | `daily_report.py`의 `KR_NAMES`를 먼저 보고, 없으면 네이버 `m.stock.naver.com/api/stock/{code}/basic`에서 받아 `holdings/kr_names.json`에 캐시합니다. |

## 데이터 소스

| 데이터 | 소스 | 비고 |
|---|---|---|
| 가격·배당·환율 | Yahoo Finance chart API `query1.finance.yahoo.com/v8/finance/chart/{sym}` | User-Agent 헤더가 필요합니다. 한국 종목은 `.KS`, 환율은 `KRW=X`입니다. |
| SPY 보유종목 | State Street xlsx `holdings-daily-us-en-spy.xlsx` | 6번째 행부터 데이터입니다. 열은 Name, Ticker, Identifier, SEDOL, Weight 순서입니다. |
| QQQ·SCHD·KODEX 200 보유종목 | `stockanalysis.com/etf/{qqq,schd}/holdings/`, `/quote/krx/069500/holdings/` | 기준일이 표시되지 않습니다. 무료 페이지는 **상위 25개까지만** 제공합니다(`__data.json`도 동일). |
| **KODEX 200 전체 구성종목** | 삼성자산운용 `samsungfund.com/api/v1/kodex/product-pdf/2ETF01.do?gijunYMD=YYYY.MM.DD` | 약 200종목, 한글명(`secNm`), 실제 비중(`ratio`)을 제공합니다. 현금은 `ratio`가 null입니다. |
| **QQQ 전체 구성종목** | Nasdaq `api.nasdaq.com/api/quote/list-type/nasdaq100` | 101종목의 시가총액만 제공합니다. 비중은 stockanalysis 상위 25개의 실제 비중을 쓰고, 나머지는 시가총액 비중을 보정한 추정치입니다. 브라우저 UA가 필요합니다. |
| KODEX 200 요약 | `m.stock.naver.com/api/stock/069500/etfAnalysis` | 상위 10개만 제공됩니다. |
| 안 되는 소스 | Invesco QQQ 다운로드(406), slickcharts(403), 네이버 `entryJongmok`(410), 네이버 `api/etf/{code}/component`(404), exa 검색(API 키 없음) | Invesco·Nasdaq·네이버 소스 탐색은 사용자 승인(2026-11-12) 후 진행했습니다. |
| openpyxl | `~/.local` 사용자 site-packages에 있습니다. | `python3 -I`로 실행하면 import되지 않습니다. |

## 추세 판정 기준 (`turn.py`)

| 판정 | 조건 |
|---|---|
| 상승추세 유지 | 종가 > 50일선 > 200일선, 200일선 상승(20거래일 전 대비), 52주 고점 대비 -10% 이내 |
| 상승전환 확인 | 최근 하락(6개월 내 고점 대비 -15% 이상 또는 최근 3개월 중 200일선 하회) + 높은 저점 + 직전 고점 종가 돌파 + 50일선 위. 돌파 후 기준가의 97% 아래로 밀리면 무효 |
| 전환 진행(골든크로스 대기) | 종가가 50일·200일선 위, 50일선은 200일선 아래 |
| 반등 중 / 조정 중 / 바닥 반등 시도 | 200일선 위에서 고점 미돌파 / 50일선 하회 / 50일선만 회복 |
| 하락추세 | 종가가 50일·200일선 아래. "(초기)"는 데드크로스 전, "+ 반등 신호"는 MACD 상향 & RSI > 45 또는 높은 저점 |
| 피벗 | 좌우 5거래일(`PIV`) 기준, 최근 약 190거래일 |
| 전환 기준가(`conf`) | 미돌파 종목은 가장 최근 피벗 고점, 돌파한 종목은 돌파한 고점 |
| 상장 기간이 짧은 종목 | 200일선 대신 가용 기간 이동평균으로 대체합니다(예: SPCX, 2026-06 상장). |

## 세션 분석 요약 (2026-11-12 기준)

### 1억원 포트폴리오 예시 (중립형)
미국 대형 25 / 나스닥100 15 / 배당성장 10 / 국내 10 / 신흥국 5 / 미국 장기채 10 / 국내채 10 / 금 10 / 현금성 5 (%)

### 적립식 5년 (2021-12~2026-11, 매월 100만원, 총 6,000만원, 원화 기준)

| 종목 | 평가손익 | 배당(세전) | 손익 + 배당 |
|---|---|---|---|
| KODEX 200 | +6,743만원 (+112.4%) | 351만원 | +7,093만원 (+118.2%) |
| QQQ | +3,750만원 (+62.5%) | 121만원 | +3,871만원 (+64.5%) |
| SPY | +2,850만원 (+47.5%) | 246만원 | +3,095만원 (+51.6%) |
| SCHD | +1,998만원 (+33.3%) | 616만원 | +2,614만원 (+43.6%) |

### 10년 안정성 (현지 통화, 배당 재투자)

| 종목 | CAGR | 변동성 | MDD | 로그가격 R² | 비고 |
|---|---|---|---|---|---|
| SPY | 15.2% | 18.1% | -33.7% | 0.958 | 가장 꾸준한 우상향 |
| SCHD | 13.6% | 16.8% | -33.4% | 0.942 | 변동성·Ulcer Index 최저 |
| QQQ | 20.4% | 22.8% | -35.1% | 0.949 | 수익 최고 |
| KODEX 200 | 15.1% | 26.7% | -46.9% | 0.567 | 박스권 후 2025년 급등, 2026-06-22 고점 이후 -43% |

### 4종목 배분 제안
SPY 40 / QQQ 25 / SCHD 20 / KODEX 200 15. 10년 백테스트에서 CAGR 18.4%, 변동성 18.8%, MDD -28.6%였습니다. 성향별로 공격형 35/40/10/15, 안정형 40/10/35/15입니다.

### 보유종목 메모
- 매그니피센트 7이 SPY의 약 32.9%, QQQ의 약 38.8%를 차지합니다.
- SCHD 상위 10개(TXN, PG, HD, KO, AMGN, PEP, QCOM, ABT, CVX, UNH)는 SPY·QQQ 상위 10개와 겹치지 않습니다.
- KODEX 200은 삼성전자와 SK하이닉스 두 종목이 약 59%입니다.

### 기타 논의
| 주제 | 결론 |
|---|---|
| 코카콜라 1년 +38% | 실적 호조와 가이던스 두 차례 상향(Q2, Q3), 신흥국 성장, 달러 약세, 병입 사업 매각, 방어주 로테이션. 2027년에는 매각 영향으로 매출 약 -8% 예고 |
| AI 투자 관점 | 인프라에서 응용(SW·휴머노이드)으로 이동하는 방향에는 동의. 다만 두 단계가 겹치는 기간이 길고, SW는 선별이 필요하며, 상장 주식으로는 매그7 같은 플랫폼을 통한 노출이 현실적 |
| CRWD | 질은 높지만 PS 43배, 선행 PER 162배로 고평가. 비중 3~5% 이내. 2026-07-02 4:1 분할, 2026-12-01 실적 발표 |
| 추세 전환 스냅샷 | AI 반도체·하드웨어(NVDA, AVGO, MU, 장비주, 삼성전자, SK하이닉스)는 하락추세, 헬스케어·금융·필수소비재와 AAPL·AMZN은 상승추세. 상승전환 확인: COST, 셀트리온 |

## 작업 규칙
- 사용자 대상 설명은 한국어로, 표 중심으로 정리합니다.
- 투자 관련 출력에는 투자 자문이 아니라는 점을 명시합니다.
- 가격 데이터가 이상하면(급락, 분할 등) 분할 이벤트와 원시 시계열을 먼저 확인합니다. 예: CRWD 2026-07 4:1 분할, KOSPI 2026-06 고점 이후 급락은 실제 데이터입니다.
- crontab에는 다른 작업(news_agent, stock_agent)이 함께 있습니다. 수정할 때 `crontab -l`로 기존 내용을 보존합니다.
