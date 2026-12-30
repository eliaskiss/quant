"""매일 아침 상승전환 종목 리포트(HTML) 생성.

1. holdings/ 의 보유종목 파일 갱신 (실패 시 기존 파일 유지)
2. turn.run_all() 로 SPY / QQQ / KODEX200 상위 종목(turn.LIMITS) 추세 판정
3. daily_report/YYYY-MM-DD.html 저장 (+ latest.html), 판정 결과는 daily_report/data/YYYY-MM-DD.json
4. 직전 리포트 JSON 과 비교해 신규 상승전환 / 이탈 종목 표시
5. 상단 카드(주요 ETF, 시장경제, 시장심리)와 보유종목 분석(holdings_report.py) 섹션 표시
"""
import datetime as dt
import glob
import html
import json
import os
import shutil
import sys
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
HOLD = os.path.join(BASE, "holdings")
OUT = os.path.join(BASE, "daily_report")
DATA = os.path.join(OUT, "data")
sys.path.insert(0, BASE)
import holdings_report  # noqa: E402
import turn  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130 Safari/537.36"}
SOURCES = {
    "spy.xlsx": "https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/holdings-daily-us-en-spy.xlsx",
    "qqq.html": "https://stockanalysis.com/etf/qqq/holdings/",
    "k200_sa.html": "https://stockanalysis.com/quote/krx/069500/holdings/",
}
KR_NAMES = {
    "005930.KS": "삼성전자", "000660.KS": "SK하이닉스", "402340.KS": "SK스퀘어", "009150.KS": "삼성전기",
    "105560.KS": "KB금융", "005380.KS": "현대차", "055550.KS": "신한지주", "068270.KS": "셀트리온",
    "086790.KS": "하나금융지주", "006400.KS": "삼성SDI", "028260.KS": "삼성물산", "035420.KS": "NAVER",
    "000270.KS": "기아", "012330.KS": "현대모비스", "012450.KS": "한화에어로스페이스", "316140.KS": "우리금융지주",
    "032830.KS": "삼성생명", "034020.KS": "두산에너빌리티", "005490.KS": "POSCO홀딩스", "000810.KS": "삼성화재",
    "034730.KS": "SK", "373220.KS": "LG에너지솔루션", "207940.KS": "삼성바이오로직스", "051910.KS": "LG화학",
    "035720.KS": "카카오", "015760.KS": "한국전력", "329180.KS": "HD현대중공업", "042660.KS": "한화오션",
    "267260.KS": "HD현대일렉트릭", "010130.KS": "고려아연", "096770.KS": "SK이노베이션", "066570.KS": "LG전자",
}
STATE_ORDER = ["상승전환 확인", "전환 진행", "바닥 반등 시도", "반등 중", "상승추세 유지", "조정 중", "하락추세", "판정 불가"]
STATE_COLOR = {"상승전환 확인": "--up", "전환 진행": "--turn", "바닥 반등 시도": "--turn", "반등 중": "--turn2",
               "상승추세 유지": "--trend", "조정 중": "--warn", "하락추세": "--down", "판정 불가": "--muted"}


_shown = 0  # step()이 이미 출력한 log 항목 수


def step(msg=None, log=None):
    """진행 상황을 즉시 출력. log에 새로 쌓인 항목을 먼저 출력하고 msg(다음 단계)를 출력."""
    global _shown
    if log is not None:
        for x in log[_shown:]:
            print(f"    - {x}", flush=True)
        _shown = len(log)
    if msg:
        print(f"[{dt.datetime.now():%T}] {msg}", flush=True)


def refresh_holdings(log):
    for fn, url in SOURCES.items():
        dst = os.path.join(HOLD, fn)
        tmp = dst + ".tmp"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r, open(tmp, "wb") as f:
                f.write(r.read())
            if os.path.getsize(tmp) < 20_000:
                raise ValueError(f"too small ({os.path.getsize(tmp)} bytes)")
            os.replace(tmp, dst)
            log.append(f"{fn}: 갱신")
        except Exception as e:  # 기존 파일 유지
            if os.path.exists(tmp):
                os.remove(tmp)
            log.append(f"{fn}: 갱신 실패, 기존 파일 사용 ({e})")


def _get_json(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={**UA, "Accept": "*/*"}), timeout=60) as r:
        return json.load(r)


def _write_csv(path, rows):
    import csv
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ticker", "name", "weight"])
        w.writerows(rows)


def build_k200_csv(log):
    """삼성자산운용 KODEX 200(2ETF01) PDF API -> holdings/k200_full.csv (전 종목, 한글명, 실제 비중)."""
    for back in range(0, 7):
        day = (dt.date.today() - dt.timedelta(days=back)).strftime("%Y.%m.%d")
        try:
            pdf = _get_json(f"https://www.samsungfund.com/api/v1/kodex/product-pdf/2ETF01.do?gijunYMD={day}")["pdf"]
            rows = [(x["itmNo"], x["secNm"], x["ratio"]) for x in pdf["list"]
                    if x.get("ratio") and len(x.get("itmNo", "")) == 6 and x["itmNo"].isdigit()]
            if len(rows) < 100:
                raise ValueError(f"{len(rows)} rows")
            _write_csv(os.path.join(HOLD, "k200_full.csv"), rows)
            for code, name, _ in rows:
                KR_NAMES.setdefault(code + ".KS", name)
            log.append(f"k200_full.csv: 삼성자산운용 PDF {pdf['gijunYMD']} 기준 {len(rows)}종목")
            return
        except Exception as e:
            err = e
    log.append(f"k200_full.csv: 갱신 실패, 기존 파일 사용 ({err})")


def build_qqq_csv(log):
    """Nasdaq-100 구성종목(시가총액) -> holdings/qqq_full.csv.
    stockanalysis 상위 25개는 실제 비중을 쓰고, 나머지는 시총 비중을 실제 비중 스케일로 보정한 추정치."""
    try:
        n = _get_json("https://api.nasdaq.com/api/quote/list-type/nasdaq100")["data"]
        caps = {}
        names = {}
        for r in n["data"]["rows"]:
            t = r["symbol"].replace(".", "-")
            t = "GOOGL" if t in ("GOOG", "GOOGL") else t
            caps[t] = caps.get(t, 0) + float(r["marketCap"].replace(",", "") or 0)
            names[t] = r["companyName"].replace(" Common Stock", "").replace(" Class A", "").strip()
        tot = sum(caps.values())
        share = {t: c / tot * 100 for t, c in caps.items()}
        actual = {}
        qh = os.path.join(HOLD, "qqq.html")
        if os.path.exists(qh):
            for t, _, w in turn.parse_sa(qh, 100):
                actual[t] = w
        overlap = [t for t in actual if t in share]
        # 실제 비중이 있는 종목 중 하위 절반으로 스케일(상위 대형주는 캡 규칙 영향이 커서 제외)
        tail = sorted(overlap, key=lambda t: actual[t])[: max(1, len(overlap) // 2)]
        scale = sum(actual[t] for t in tail) / sum(share[t] for t in tail) if tail else 1.0
        rows = [(t, names[t], f"{actual.get(t, share[t] * scale):.4f}") for t in caps]
        _write_csv(os.path.join(HOLD, "qqq_full.csv"), rows)
        log.append(f"qqq_full.csv: Nasdaq-100 {n['date']} 기준 {len(rows)}종목 (실제 비중 {len(overlap)}개, 나머지 시총 추정)")
    except Exception as e:
        log.append(f"qqq_full.csv: 갱신 실패, 기존 파일 사용 ({e})")


def group(state):
    for g in STATE_ORDER:
        if state.startswith(g):
            return g
    return "판정 불가"


NAME_CACHE = os.path.join(HOLD, "kr_names.json")


def load_kr_names(tickers, log):
    """KR_NAMES 에 없는 한국 종목은 네이버 종목 기본정보에서 한글명을 받아 캐시."""
    cache = {}
    if os.path.exists(NAME_CACHE):
        with open(NAME_CACHE, encoding="utf-8") as f:
            cache = json.load(f)
    missing = [t for t in tickers if t.endswith(".KS") and t not in KR_NAMES and t not in cache]
    for t in missing:
        try:
            u = f"https://m.stock.naver.com/api/stock/{t[:6]}/basic"
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=15) as r:
                cache[t] = json.load(r)["stockName"]
        except Exception as e:
            log.append(f"{t} 한글명 조회 실패 ({e})")
    if missing:
        with open(NAME_CACHE, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=1)
    KR_NAMES.update(cache)


def name_of(t, name):
    return KR_NAMES.get(t, name)


def fmt_px(t, x):
    if x is None:
        return "-"
    return f"{x:,.0f}원" if t.endswith((".KS", ".KQ")) else f"${x:,.2f}"


def prev_snapshot(today):
    files = sorted(f for f in glob.glob(os.path.join(DATA, "*.json")) if os.path.basename(f) < f"{today}.json")
    if not files:
        return None, None
    with open(files[-1], encoding="utf-8") as f:
        return os.path.basename(files[-1])[:-5], json.load(f)


def badge(state):
    g = group(state)
    return f'<span class="badge" style="--c:var({STATE_COLOR[g]})">{html.escape(state)}</span>'


def yn(b):
    return '<span class="y">●</span>' if b else '<span class="n">○</span>'


# 리포트 공용 스타일 (매일 리포트와 /stock 단일 종목 페이지가 같이 쓴다)
CSS = """:root{--bg:#f7f7f5;--fg:#1d1d1f;--sub:#6b6b70;--card:#fff;--line:#e4e4e0;
--rise:#d62f3a;--fall:#1f5fd1;--up:#0a8f5a;--trend:#2f7d4f;--turn:#c98a00;--turn2:#d4a64a;--warn:#c4682b;--down:#c0392b;--muted:#9a9a9a}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#141416;--fg:#ececee;--sub:#9a9aa2;--card:#1e1e22;--line:#2e2e34;
--rise:#ff6b6b;--fall:#5b9cff;--up:#3fcf8e;--trend:#5fb37f;--turn:#e5b23a;--turn2:#d9b86a;--warn:#e08a52;--down:#ef6a5a;--muted:#77777d}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.55 -apple-system,"Apple SD Gothic Neo","Noto Sans KR",sans-serif}
main{max-width:1180px;margin:0 auto;padding:24px 16px 48px}h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:32px 0 10px}h3{font-size:15px;margin:20px 0 4px}
.sub{color:var(--sub);font-size:12px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px;margin-top:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}.ct{display:flex;justify-content:space-between;align-items:baseline}
.kpi{display:flex;gap:24px;margin:10px 0}.kpi b{font-size:20px;display:block}.lbl{font-size:12px;color:var(--sub)}
.bar{display:flex;height:10px;border-radius:5px;overflow:hidden;background:var(--line)}.legend{font-size:11.5px;color:var(--sub);margin-top:8px}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--c);margin-right:4px}
.tw{overflow-x:auto;border:1px solid var(--line);border-radius:10px;background:var(--card)}table{border-collapse:collapse;width:100%;min-width:980px}
th,td{padding:8px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top;white-space:nowrap}th{font-size:12px;color:var(--sub);font-weight:600}
tr:last-child td{border-bottom:0}.num{text-align:right;font-variant-numeric:tabular-nums}.c{text-align:center}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;color:var(--c);border:1px solid var(--c)}
.y{color:var(--up)}.n{color:var(--muted)}.new{background:var(--up);color:#fff;font-size:10px;padding:1px 5px;border-radius:4px;vertical-align:middle}
.empty,.note{color:var(--sub)}details{margin:10px 0}summary{cursor:pointer;font-weight:600;padding:6px 0}
.crit td{white-space:normal}td a{color:inherit;text-decoration:none;border-bottom:1px dotted var(--sub)}td a:hover{color:var(--up);border-bottom-color:var(--up)}footer{margin-top:36px;color:var(--sub);font-size:12px}
.mkgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin-top:16px}
.mk{padding:12px}.mk svg{display:block;margin:6px 0 4px}.mkp{font-size:19px;font-weight:700;font-variant-numeric:tabular-nums;margin-top:4px}
tr.hasai td{border-bottom:0;padding-bottom:4px}tr.ai td{white-space:normal;padding-top:0;font-size:12.5px;line-height:1.6;border-bottom:3px double var(--c)}tr.ai:last-child td{border-bottom:0}
.ailbl{font-size:11px;color:var(--sub);margin-right:6px}.aiev{color:var(--sub);white-space:nowrap}
.aiflags{margin-top:3px}.aiflag{display:inline-block;font-size:11px;color:var(--sub);border:1px solid var(--line);border-radius:4px;padding:0 6px;margin:0 4px 2px 0}
"""


TV_CHART = "https://kr.tradingview.com/chart/dt1Wuwdx/?symbol="
# Yahoo exchangeName -> TradingView 거래소 접두어
TV_EXCH = {"NMS": "NASDAQ", "NGM": "NASDAQ", "NCM": "NASDAQ", "NAS": "NASDAQ", "NasdaqGS": "NASDAQ",
           "NYQ": "NYSE", "NYS": "NYSE", "NYSE": "NYSE", "PCX": "AMEX", "ASE": "AMEX", "BTS": "CBOE"}


def tv_url(t, exch=None):
    if t.endswith(".KS") or t.endswith(".KQ"):
        sym = f"KRX:{t[:6]}"
    else:
        sym = f"{TV_EXCH.get(exch or '', 'NASDAQ')}:{t.replace('-', '.')}"  # BRK-B -> NYSE:BRK.B
    return TV_CHART + urllib.parse.quote(sym, safe="")


def _flag_svgs():
    """국기 SVG (윈도 크롬은 국기 이모지를 글자로 보여 주므로 이미지로 그린다)."""
    h = 20 / 13
    red = "".join(f"M0 {i * h:.2f}h30v{h:.2f}H0z" for i in range(0, 13, 2))
    us = (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 30 20'><rect width='30' height='20' fill='#fff'/>"
          f"<path d='{red}' fill='#b22234'/><rect width='12' height='{7 * h:.2f}' fill='#3c3b6e'/></svg>")
    bars = ""
    for cx, cy, ang in ((5.2, 4.2, 34), (24.8, 15.8, 34), (24.8, 4.2, -34), (5.2, 15.8, -34)):
        bars += f"<g transform='translate({cx} {cy}) rotate({ang})'>" + "".join(
            f"<rect x='{dx:.1f}' y='-1.9' width='0.8' height='3.8'/>" for dx in (-1.4, -0.4, 0.6)) + "</g>"
    kr = ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 30 20'>"
          "<rect x='.5' y='.5' width='29' height='19' fill='#fff' stroke='#ccc'/>"
          "<g transform='rotate(34 15 10)'><circle cx='15' cy='10' r='5' fill='#0047a0'/>"
          "<path d='M10 10a5 5 0 0 1 10 0a2.5 2.5 0 0 1-5 0a2.5 2.5 0 0 0-5 0z' fill='#cd2e3a'/></g>"
          f"<g fill='#000'>{bars}</g></svg>")
    q = lambda x: "url(\"data:image/svg+xml," + urllib.parse.quote(x, safe="/:=' ") + "\")"
    return (".flag{display:inline-block;width:15px;height:10px;margin-left:5px;vertical-align:-1px;"
            "background-size:cover;border-radius:1px;box-shadow:0 0 0 .5px rgba(0,0,0,.15)}"
            f".flag.kr{{background-image:{q(kr)}}}.flag.us{{background-image:{q(us)}}}\n")


CSS += _flag_svgs()


def is_kr(t):
    return t.endswith((".KS", ".KQ"))


def flag(t):
    return "<span class='flag kr' title='한국'></span>" if is_kr(t) else "<span class='flag us' title='미국'></span>"


def name_link(t, name, exch=None):
    return (f'<a href="{html.escape(tv_url(t, exch))}" target="_blank" rel="noopener">'
            f"<b>{html.escape(name_of(t, name))}</b></a>{flag(t)}")


def row(t, name, etfs, a, new=False):
    gap = a.get("conf_gap")
    gap_s = "-" if gap is None else (f"돌파" if gap <= 0 else f"+{gap:.1f}%")
    vol = a.get("brk_vol")
    return (f"<tr><td>{name_link(t, name, a.get('exch'))}{' <span class=new>NEW</span>' if new else ''}"
            f"<div class=sub>{html.escape(t)} · {html.escape(etfs)}</div></td>"
            f"<td>{badge(a['state'])}</td><td class=num>{fmt_px(t, a['last'])}</td>"
            f"<td class=num>{a['dd']:.1f}%</td><td class=num>{a['rsi']:.0f}</td>"
            f"<td class=c>{yn(a['a50'])}</td><td class=c>{yn(a['a200'])}</td><td class=c>{yn(a['gc'])}</td>"
            f"<td class=c>{yn(a['hl'])}</td><td class=c>{yn(a['brk'])}</td><td class=c>{yn(a['macd'])}</td>"
            f"<td class=num>{fmt_px(t, a.get('conf'))}<div class=sub>{gap_s}</div></td>"
            f"<td class=num>{'-' if vol is None else f'{vol:.1f}x'}</td></tr>")


THEAD = ("<thead><tr><th>종목</th><th>판정</th><th>현재가</th><th>52주 고점 대비</th><th>RSI</th>"
         "<th>&gt;50일선</th><th>&gt;200일선</th><th>골든크로스</th><th>높은 저점</th><th>고점 돌파</th><th>MACD↑</th>"
         "<th>전환 기준가</th><th>돌파 거래량</th></tr></thead>")


def table(items, empty="해당 종목 없음"):
    if not items:
        return f'<p class="empty">{empty}</p>'
    return f'<div class="tw"><table>{THEAD}<tbody>{"".join(items)}</tbody></table></div>'


# 리포트 상단 카드: (묶음, [(표시명, Yahoo 심볼, 배수, 값 형식, 등락 형식)])
MARKET = [
    ("주요 ETF", [("SPY", "SPY", 1, "${:,.2f}", "${:,.2f}"), ("QQQ", "QQQ", 1, "${:,.2f}", "${:,.2f}"),
                ("SCHD", "SCHD", 1, "${:,.2f}", "${:,.2f}"), ("JEPQ", "JEPQ", 1, "${:,.2f}", "${:,.2f}"),
                ("KODEX 200", "069500.KS", 1, "{:,.0f}원", "{:,.0f}원")]),
    ("시장경제", [("원/달러", "KRW=X", 1, "{:,.2f}원", "{:,.2f}원"), ("원/엔 (100엔)", "JPYKRW=X", 100, "{:,.2f}원", "{:,.2f}원"),
              ("국내 금 (1돈)", "KRXGOLD", 3.75, "{:,.0f}원", "{:,.0f}원"), ("국제 금 (1온스)", "GC=F", 1, "${:,.2f}", "${:,.2f}"),
              ("WTI 원유", "CL=F", 1, "${:,.2f}", "${:,.2f}"), ("미국 10년물 국채금리", "^TNX", 1, "{:,.3f}%", "{:,.3f}%p"),
              ("미국 5년물 국채금리", "^FVX", 1, "{:,.3f}%", "{:,.3f}%p")]),
]
CHART_MONTHS_DAYS = 183  # 그래프 기간: 6개월(달력일)


def fetch_krx_gold():
    """KRX 금 현물 1g 종가(원), 네이버 증권. turn.fetch와 같은 [(날짜, 종가, 거래량)] 형식. 1돈은 3.75g."""
    from collect import http
    rows = {}
    for page in range(1, 4):  # 60일씩, 6개월에 필요한 만큼
        d = http.get_json("https://m.stock.naver.com/front-api/marketIndex/prices?category=metals"
                          f"&reutersCode=M04020000&page={page}&pageSize=60")["result"]
        rows.update({dt.date.fromisoformat(x["localTradedAt"][:10]): float(x["closePrice"].replace(",", "")) for x in d})
        if len(d) < 60:
            break
    return [(k, rows[k], 0) for k in sorted(rows)]


def fetch_market(log):
    """[(묶음, [카드 데이터])]. 조회에 실패한 항목은 빼고 log에 남긴다."""
    out = []
    for title, specs in MARKET:
        cards = []
        for label, sym, mul, fmt, dfmt in specs:
            try:
                rows = fetch_krx_gold() if sym == "KRXGOLD" else turn.fetch(sym)
                rows = [r for r in rows if (rows[-1][0] - r[0]).days <= CHART_MONTHS_DAYS]
                if len(rows) < 2:
                    raise ValueError(f"{len(rows)} rows")
                cards.append({"label": label, "sym": sym, "fmt": fmt, "dfmt": dfmt,
                              "series": [(d.isoformat(), c * mul) for d, c, _ in rows]})
            except Exception as e:
                log.append(f"{sym} 시장 요약 조회 실패 ({e})")
        out.append((title, cards))
    return out


def fetch_sentiment(as_of, log):
    """시장심리 지수를 조회해 data/collect/날짜.json에 저장한다(/stock 분석도 이 파일을 읽는다)."""
    from collect import sentiment
    p = os.path.join(DATA, "collect", f"{as_of}.json")
    try:
        with open(p, encoding="utf-8") as f:
            col = json.load(f)
    except (OSError, ValueError):
        col = {"as_of": as_of}
    col["sentiment"] = sentiment.all_indices(log)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(col, f, ensure_ascii=False, indent=1)
    os.replace(p + ".tmp", p)
    return col


def _spark(vals, w=150, h=36, color=None):
    """종가 선 그래프. color를 주면 한 색으로 그린다(기간이 길어 일별 색 구분이 뭉개질 때). 국내 증시 관례대로 전일 대비 오른 구간은 --rise(빨강), 내린 구간은 --fall(파랑)로 칠한다.
    같은 방향이 이어지는 구간은 하나의 polyline 으로 묶고(경계점 공유), 보합 구간은 앞 구간 색을 따른다."""
    lo, hi = min(vals), max(vals)
    rng = (hi - lo) or 1
    xy = [f"{i * w / (len(vals) - 1):.1f},{h - 2 - (v - lo) / rng * (h - 4):.1f}" for i, v in enumerate(vals)]
    runs = [[color, xy]] if color else []  # [color, [points]]
    for i in range(1, len(vals) if not color else 0):
        d = vals[i] - vals[i - 1]
        c = "--rise" if d > 0 else "--fall" if d < 0 else (runs[-1][0] if runs else "--muted")
        if runs and runs[-1][0] == c:
            runs[-1][1].append(xy[i])
        else:
            runs.append([c, [xy[i - 1], xy[i]]])
    lines = "".join(f"<polyline points='{' '.join(p)}' fill=none stroke='var({c})' stroke-width=1.6 "
                    f"vector-effect=non-scaling-stroke stroke-linejoin=round stroke-linecap=round />" for c, p in runs)
    return (f"<svg viewBox='0 0 {w} {h}' width='100%' height='{h}' preserveAspectRatio='none' aria-hidden=true>"
            f"{lines}</svg>")


def market_section(market):
    dirc = lambda x: "--rise" if x > 0 else "--fall" if x < 0 else "--muted"
    out = ""
    for title, items in market or []:
        cards = []
        for m in items:
            s = m["series"]
            (d0, p0), (d1, p1) = s[-2], s[-1]
            chg, total = p1 - p0, (p1 / s[0][1] - 1) * 100
            arrow = "▲" if chg > 0 else "▼" if chg < 0 else "–"
            cards.append(
                f"<div class='card mk'><div class=ct><b>{html.escape(m['label'])}</b><span class=sub>{d1[5:]}</span></div>"
                f"<div class=mkp>{m['fmt'].format(p1)}</div>"
                f"<div style='color:var({dirc(chg)})'>{arrow} {m['dfmt'].format(abs(chg))} ({(p1 / p0 - 1) * 100:+.2f}%)</div>"
                f"{_spark([v for _, v in s], color=dirc(total))}"
                f"<div class=sub>전일({d0[5:]}) {m['fmt'].format(p0)} · 6개월 {total:+.1f}%</div></div>")
        wide = " style='grid-template-columns:repeat(auto-fit,minmax(230px,1fr))'" if len(cards) > 5 else ""  # 한 장만 다음 줄로 밀리지 않게
        body = f"<div class=mkgrid{wide}>" + "".join(cards) + "</div>" if cards else "<p class=empty>조회하지 못했습니다.</p>"
        out += f"<h3>{title}</h3>{body}"
    return out + ("<div class=sub style='margin-top:4px'>전일 대비는 직전 거래일 종가 기준 · 그래프는 최근 6개월 종가"
                  "(6개월 동안 <span style='color:var(--rise)'>상승</span>/<span style='color:var(--fall)'>하락</span>) · "
                  "국내 금은 KRX 금시장 1g 종가 × 3.75(부가세·세공비 제외, 금은방 판매가와 다름) · 환율·국제 금·원유·국채금리는 Yahoo Finance 일별 값이며 당일 값은 진행 중일 수 있음</div>" if out else "")


GRADE_COLOR = {"A": "--up", "B": "--trend", "C": "--warn", "D": "--down", "N/A": "--muted"}


def build(lists, res, market=None, sentiment_html="", holdings_html=""):
    now = dt.datetime.now()
    today = now.strftime("%Y-%m-%d")
    prev_day, prev = prev_snapshot(today)
    prev_res = (prev or {}).get("res", {})

    # 종목 -> 소속 ETF / 이름
    meta = {}
    for etf, L in lists.items():
        for t, name, w in L:
            m = meta.setdefault(t, {"name": name, "etfs": []})
            m["etfs"].append(f"{etf} {w:.2f}%")
    ok = {t: a for t, a in res.items() if "error" not in a}
    for t, a in res.items():
        if "error" in a:
            ok[t] = None
    data_date = max((a["date"] for a in ok.values() if a), default="-")

    def g(t):
        return group(ok[t]["state"]) if ok.get(t) else "판정 불가"

    def mk(ts, new_set=frozenset()):
        ts = sorted(ts, key=lambda t: -max(float(e.split()[-1][:-1]) for e in meta[t]["etfs"]))
        return [row(t, meta[t]["name"], ", ".join(meta[t]["etfs"]), ok[t], t in new_set) for t in ts]

    up = [t for t in ok if ok[t] and g(t) == "상승전환 확인"]
    prev_up = {t for t, a in prev_res.items() if a and "error" not in a and group(a["state"]) == "상승전환 확인"}
    new_up = {t for t in up if prev and t not in prev_up}
    lost_up = [t for t in prev_up if t in ok and ok[t] and g(t) != "상승전환 확인"]
    turning = [t for t in ok if ok[t] and g(t) in ("전환 진행", "바닥 반등 시도")]

    all_rows = []
    for etf, L in lists.items():
        rows_ = [row(t, name, f"{etf} {w:.2f}%", ok[t]) if ok.get(t) else
                 f"<tr><td>{name_link(t, name)}<div class=sub>{t}</div></td><td colspan=12>"
                 f"{badge('판정 불가')} {html.escape(res[t].get('error', ''))}</td></tr>" for t, name, w in L]
        all_rows.append(f"<details><summary>{etf} 상위 {len(L)}개 전체</summary>{table(rows_)}</details>")
    scope = " · ".join(f"{etf} 상위 {len(L)}개" + (f"(요청 {turn.LIMITS[etf]}개, 소스 한계)" if len(L) < turn.LIMITS[etf] else "")
                       for etf, L in lists.items())

    lost_html = ""
    if lost_up:
        lost_html = ("<p class=note>전일 상승전환 확인에서 이탈: " +
                     ", ".join(f"{html.escape(name_of(t, meta[t]['name']))} → {html.escape(ok[t]['state'])}" for t in lost_up) + "</p>")

    page = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>상승전환 리포트 {today}</title>
<style>
{CSS}{holdings_report.CSS}
</style></head><body><main>
<h1>상승전환 리포트 · {today}</h1>
<div class="sub">데이터 기준 {data_date} 종가 · 생성 {now.strftime('%Y-%m-%d %H:%M')} · 비교 대상 {prev_day or '없음(첫 리포트)'} · 대상: {scope}</div>
{market_section(market)}
{'<h3>시장심리</h3>' + sentiment_html if sentiment_html else ''}

<h2>🟢 상승전환 확인 ({len(up)}종목{f', 신규 {len(new_up)}' if new_up else ''})</h2>
<p class="sub">최근 하락(고점 대비 -15% 이상 또는 200일선 이탈) 후 높은 저점 형성 + 직전 고점 돌파 + 50일선 위</p>
{table(mk(up, new_up))}{lost_html}

<h2>🔄 전환 진행 ({len(turning)}종목)</h2>
<p class="sub">주가가 이동평균선 위로 올라섰지만 골든크로스(50일선 &gt; 200일선) 전, 또는 200일선 회복 전</p>
{table(mk(turning))}

<h2>전체 종목</h2>
{''.join(all_rows)}

{holdings_html}
</main></body></html>"""
    return today, page


def main():
    os.makedirs(DATA, exist_ok=True)
    os.makedirs(HOLD, exist_ok=True)  # git 제외 폴더라 새로 clone하면 없음
    log = []
    print(f"===== 상승전환 리포트 생성 시작 {dt.datetime.now().astimezone():%F %T %Z} =====", flush=True)
    step("1/6 보유종목 파일 갱신 (SPY xlsx, QQQ·KODEX 200 html)")
    refresh_holdings(log)
    step("2/6 전체 구성종목 CSV 갱신 (KODEX 200, QQQ)", log)
    build_k200_csv(log)
    build_qqq_csv(log)

    step("3/6 추세 판정 (turn.run_all)", log)
    marks = set()

    def progress(i, n, sym):
        q = i * 4 // n  # 25% 단위로 출력
        if q and q not in marks:
            marks.add(q)
            print(f"    - {i}/{n} 종목 완료", flush=True)

    lists, res = turn.run_all(progress)
    load_kr_names(res.keys(), log)
    step("4/6 시장 요약 (주요 ETF·시장경제·시장심리)", log)
    market = fetch_market(log)
    today = dt.date.today()
    dr = sys.modules[__name__]
    col = {}
    try:
        from agents import report as agent_report
        col = fetch_sentiment(today.isoformat(), log)
        sentiment_html = agent_report.sentiment_section(col, dr)
    except Exception as e:
        log.append(f"시장심리 실패 ({type(e).__name__}: {e})")
        sentiment_html = ""
    step("5/6 보유종목 분석 (기술·펀더멘털·최근 시황)", log)
    holdings_html = holdings_report.section(today, dr, log, market=market, sentiment=col.get("sentiment"))
    step("6/6 리포트 구성·파일 저장", log)
    today, page = build(lists, res, market, sentiment_html, holdings_html)
    path = os.path.join(OUT, f"{today}.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    shutil.copyfile(path, os.path.join(OUT, "latest.html"))
    with open(os.path.join(DATA, f"{today}.json"), "w", encoding="utf-8") as f:
        json.dump({"lists": lists, "res": res}, f, ensure_ascii=False, default=str)
    step(log=log)
    errs = [t for t, a in res.items() if "error" in a]
    print(f"[{dt.datetime.now():%F %T}] report: {path} | {len(res)} symbols, errors: {errs or 'none'}", flush=True)


if __name__ == "__main__":
    main()
