"""보유종목 분석 섹션: 기술적 분석, 펀더멘털 분석, 최근 시황.

종목 목록은 viewer/portfolio.py(portfolio/portfolio.json)에서 읽는다. 추가·삭제는 뷰어의 '보유종목 관리'에서 한다.
  기술: 일봉 종가 기준 이동평균선, 거래량, MACD, 볼린저밴드, 피보나치 되돌림, RSI (모두 코드 계산)
  재무: fundamentals.py 지표·등급 + stockanalysis 재무제표(최근 5개 회계연도와 최근 12개월), 7일 캐시
  시황: 시장(KODEX 200·코스닥150·SPY) 대비 등락은 코드가 계산하고, LLM(opus)이 시장 지표와 최근 기사
        (네이버·Yahoo RSS)를 근거로 흐름과 상승·하락 요인을 해석한다. 기사 목록은 리포트에 싣지 않는다.
        LLM이 실패하거나 꺼져 있으면(QUANT_LLM=0) 등락 비교 표만 보여 준다.
단독 확인: python3 holdings_report.py [심볼 ...]  -> cache/holdings_preview.html
"""
import datetime as dt
import email.utils
import html
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

import fundamentals
import turn
from agents import llm, prompts
from collect import events, http, prices
from collect.config import CACHE
from viewer import portfolio

E = html.escape
KST = ZoneInfo("Asia/Seoul")
CHART_DAYS = 126  # 약 6개월
FIB_LEVELS = (0.236, 0.382, 0.5, 0.618, 0.786)
FIN_CACHE = os.path.join(CACHE, "financials.json")
FIN_TTL_DAYS = 7
NEWS_DAYS, NEWS_NAMED, NEWS_GENERAL, OUTLOOK_BATCH = 14, 10, 4, 5  # 기사 기간(일), 종목 기사 수, 시황 기사 수, 호출당 종목 수
BENCH = {".KS": ("KODEX 200", "069500.KS"), ".KQ": ("KODEX 코스닥150", "229200.KS"), "": ("SPY", "SPY")}
RET_LABEL = {1: "1일", 5: "1주", 21: "1개월", 63: "3개월"}
NEWS_KR_PAGES = 5  # 네이버는 한 번에 많이 받을 수 없어 20건씩 나눠 받는다
TONE = {"+": ("긍정", "--up"), "0": ("중립", "--muted"), "-": ("부정", "--down")}

CSS = """
.hold{border:1px solid var(--line);border-radius:10px;background:var(--card);padding:4px 14px;margin:10px 0}
.hold summary{padding:8px 0}.hold h4{font-size:14px;margin:18px 0 6px}.hold .tw{margin:8px 0}.hold table{min-width:640px}
.hold td.w{white-space:normal}.lg{font-size:12px;color:var(--sub);display:flex;flex-wrap:wrap;gap:4px 14px}
.lg i{display:inline-block;width:14px;height:0;border-top:2px solid var(--c);vertical-align:3px;margin-right:5px}
.chart{overflow-x:auto}.chart svg{display:block;width:100%;min-width:640px;height:auto}
.chart text{fill:var(--sub);font-size:10.5px;font-variant-numeric:tabular-nums}
.hold{--s1:#257de0;--s2:#f47230;--s3:#00b894}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]) .hold{--s1:#338ced;--s2:#e76624;--s3:#00a888}}
.ol{margin:0;padding-left:18px}
"""


# ---------- 기술적 분석 ----------

def _sma_series(c, n):
    out, s = [None] * len(c), 0.0
    for i, x in enumerate(c):
        s += x - (c[i - n] if i >= n else 0)
        if i >= n - 1:
            out[i] = s / n
    return out


def _bollinger(c, n=20, k=2):
    mid = _sma_series(c, n)
    up, lo = [None] * len(c), [None] * len(c)
    for i in range(n - 1, len(c)):
        sd = (sum((x - mid[i]) ** 2 for x in c[i - n + 1:i + 1]) / n) ** 0.5
        up[i], lo[i] = mid[i] + k * sd, mid[i] - k * sd
    return mid, up, lo


def _last_cross(a, b):
    """a가 b를 마지막으로 교차한 시점 -> (며칠 전, 상향 여부) 또는 None."""
    for i in range(len(a) - 1, 0, -1):
        if None in (a[i], b[i], a[i - 1], b[i - 1]):
            return None
        if (a[i] > b[i]) != (a[i - 1] > b[i - 1]):
            return len(a) - 1 - i, a[i] > b[i]
    return None


def _fib(c):
    """최근 6개월 종가 고점·저점의 되돌림 수준. 고점이 나중이면 상승 후 되돌림, 저점이 나중이면 하락 후 반등."""
    w = c[-CHART_DAYS:]
    hi, lo = max(w), min(w)
    if hi <= lo:
        return None
    up = len(w) - 1 - w[::-1].index(hi) > len(w) - 1 - w[::-1].index(lo)
    lv = [(r, hi - (hi - lo) * r if up else lo + (hi - lo) * r) for r in FIB_LEVELS]
    now = (hi - c[-1]) / (hi - lo) if up else (c[-1] - lo) / (hi - lo)
    pts = [(f"{r * 100:.1f}%", p) for r, p in lv] + [("6개월 고점", hi), ("6개월 저점", lo)]
    return {"up": up, "hi": hi, "lo": lo, "levels": lv, "now": now * 100,
            "sup": max((x for x in pts if x[1] < c[-1]), key=lambda x: x[1], default=None),
            "res": min((x for x in pts if x[1] > c[-1]), key=lambda x: x[1], default=None)}


def technical(rows):
    c, v = [r[1] for r in rows], [r[2] for r in rows]
    ma = {n: _sma_series(c, n) for n in (5, 20, 50, 120, 200)}
    mid, bu, bl = _bollinger(c)
    macd = [a - b for a, b in zip(turn.ema(c, 12), turn.ema(c, 26))]
    sig = turn.ema(macd, 9)
    val = lambda s: s[-1]
    t = {"date": rows[-1][0].isoformat(), "last": c[-1], "ma": {n: val(s) for n, s in ma.items()},
         "ret": {n: (c[-1] / c[-1 - n] - 1) * 100 if len(c) > n else None for n in (1, 5, 21, 63, 126, 252)},
         "hi52": max(c[-252:]), "lo52": min(c[-252:]), "rsi": turn.rsi(c),
         "cross": _last_cross(ma[20], ma[50]),
         "macd": macd[-1], "sig": sig[-1], "macd_cross": _last_cross(macd, sig),
         "bb": (bu[-1], mid[-1], bl[-1]), "fib": _fib(c)}
    t["pctb"] = (c[-1] - bl[-1]) / (bu[-1] - bl[-1]) * 100 if bu[-1] > bl[-1] else 50.0
    bw = [(u - l) / m * 100 for u, m, l in zip(bu, mid, bl) if m][-CHART_DAYS:]
    t["bw"], t["bw_rank"] = bw[-1], sum(x <= bw[-1] for x in bw) / len(bw) * 100
    avg = sum(v[-21:-1]) / 20
    t["vol"], t["vol_ratio"] = v[-1], v[-1] / avg if avg else None
    upv = sum(v[i] for i in range(-20, 0) if c[i] > c[i - 1])
    dnv = sum(v[i] for i in range(-20, 0) if c[i] < c[i - 1])
    t["upvol"] = upv / (upv + dnv) * 100 if upv + dnv else None
    t["series"] = {"d": [r[0] for r in rows], "c": c, "v": v, "ma": ma, "bu": bu, "bl": bl, "macd": macd, "sig": sig}
    return t


def signals(t, px):
    """[(지표, 값, 해석 부호, 해석)]. 부호는 TONE 키. 매매 신호가 아니라 지표별 상태 설명이다."""
    out, last, m = [], t["last"], t["ma"]
    known = [(n, x) for n, x in m.items() if x]
    above = [n for n, x in known if last > x]
    ma_s = " · ".join(f"{n}일 {px(x)} ({(last / x - 1) * 100:+.1f}%)" for n, x in known)
    if m[200] and m[20] > m[50] > m[200]:
        tone, txt = "+", "정배열(20일 > 50일 > 200일)"
    elif m[200] and m[20] < m[50] < m[200]:
        tone, txt = "-", "역배열(20일 < 50일 < 200일)"
    else:
        tone, txt = "0", "이동평균선 혼조"
    txt += f", {len(known)}개 중 {len(above)}개 선 위"
    if t["cross"] and t["cross"][0] <= 20:
        txt += f". 20일선이 50일선을 {'상향' if t['cross'][1] else '하향'} 돌파({t['cross'][0]}거래일 전)"
    out.append(("이동평균선", ma_s, tone, txt))

    if t["vol_ratio"] is not None and t["upvol"] is not None:
        r, u = t["vol_ratio"], t["upvol"]
        tone = "+" if u >= 60 else "-" if u <= 40 else "0"
        txt = ("상승일에 거래가 몰림(매수 우위)" if tone == "+" else "하락일에 거래가 몰림(매도 우위)" if tone == "-"
               else "상승일과 하락일의 거래량이 비슷함")
        if r >= 2:
            txt += f". 최근 거래일 거래량 급증({'상승' if (t['ret'][1] or 0) > 0 else '하락'} 마감)"
        out.append(("거래량", f"{t['vol']:,.0f}주 · 20일 평균의 {r:.1f}배 · 20일 상승일 거래 비중 {u:.0f}%", tone, txt))

    up, pos = t["macd"] > t["sig"], t["macd"] > 0
    tone = "+" if up and pos else "-" if not up and not pos else "0"
    txt = f"시그널선 {'위' if up else '아래'}, 0선 {'위' if pos else '아래'}"
    if t["macd_cross"]:
        txt += f". {t['macd_cross'][0]}거래일 전 {'상향' if t['macd_cross'][1] else '하향'} 교차"
    pct = lambda x: f"{x / last * 100:+.2f}%"
    out.append(("MACD (12, 26, 9)", f"MACD {pct(t['macd'])} · 시그널 {pct(t['sig'])} · 차이 {pct(t['macd'] - t['sig'])} (주가 대비)",
                tone, txt))

    b, (u, mid, lo) = t["pctb"], t["bb"]
    txt = ("상단 밴드 돌파(강한 상승 또는 단기 과열)" if b > 100 else "하단 밴드 이탈(강한 하락 또는 단기 과매도)" if b < 0
           else "밴드 상단부" if b >= 80 else "밴드 하단부" if b <= 20 else f"밴드 중간({'중심선 위' if last > mid else '중심선 아래'})")
    if t["bw_rank"] <= 15:
        txt += ". 밴드 폭이 6개월 중 최저 수준(변동성 확대 가능성)"
    out.append(("볼린저밴드 (20, 2)", f"상단 {px(u)} · 중심 {px(mid)} · 하단 {px(lo)} · %B {b:.0f}", "0", txt))

    f = t["fib"]
    if f:
        name = "상승폭 되돌림" if f["up"] else "하락폭 반등"
        deep = f["now"] > 61.8
        tone = ("-" if deep else "+" if f["now"] <= 38.2 else "0") if f["up"] else ("+" if deep else "-" if f["now"] < 38.2 else "0")
        lvl = lambda x: f"{x[0]} {px(x[1])}" if x else "없음"
        out.append(("피보나치 되돌림", f"6개월 고점 {px(f['hi'])} · 저점 {px(f['lo'])} · {name} {f['now']:.0f}%", tone,
                    f"아래 지지 후보 {lvl(f['sup'])}, 위 저항 후보 {lvl(f['res'])}"))

    r = t["rsi"]
    txt = ("과열권(70 이상)" if r >= 70 else "과매도권(30 이하)" if r <= 30 else "50 위, 상승 힘 우위" if r > 50 else "50 이하, 하락 힘 우위")
    out.append(("RSI (14)", f"{r:.0f}", "0" if r >= 70 or r <= 30 else "+" if r > 50 else "-", txt))

    pos52 = (last - t["lo52"]) / (t["hi52"] - t["lo52"]) * 100 if t["hi52"] > t["lo52"] else 50
    out.append(("52주 범위", f"저점 {px(t['lo52'])} · 고점 {px(t['hi52'])}", "0",
                f"범위의 {pos52:.0f}% 위치, 고점 대비 {(last / t['hi52'] - 1) * 100:.1f}%"))
    return out


def _ticks(lo, hi, n=4):
    raw = (hi - lo) / n
    mag = 10 ** len(str(int(raw))) / 10 if raw >= 1 else 10 ** -next(i for i in range(1, 12) if raw * 10 ** i >= 1)
    st = next(s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= raw)
    k, out = int(lo / st), []
    while k * st <= hi:
        if k * st >= lo:
            out.append(k * st)
        k += 1
    return out


def chart(t):
    """6개월 가격(이동평균·볼린저·피보나치), 거래량, MACD를 세로로 나눈 정적 SVG. 리포트 CSP상 스크립트는 쓰지 않는다."""
    s = t["series"]
    n = min(CHART_DAYS, len(s["c"]))
    cut = lambda x: x[-n:]
    d, c, v = cut(s["d"]), cut(s["c"]), cut(s["v"])
    W, L, R = 860, 58, 92
    X = lambda i: L + (W - L - R) * i / (n - 1)
    P0, P1, V0, V1, M0, M1 = 12, 232, 256, 306, 332, 392
    bu, bl = cut(s["bu"]), cut(s["bl"])
    pool = c + [x for x in bu + bl if x is not None]
    lo, hi = min(pool), max(pool)
    pad = (hi - lo) * 0.03 or 1
    lo, hi = lo - pad, hi + pad
    Y = lambda p: P1 - (p - lo) / (hi - lo) * (P1 - P0)
    o = []

    def text(x, y, s_, anchor="start"):
        o.append(f"<text x='{x:.1f}' y='{y:.1f}' text-anchor='{anchor}'>{E(s_)}</text>")

    def hline(y, dash=False):
        style = "stroke='var(--sub)' stroke-dasharray='6 4' stroke-opacity='.55'" if dash else "stroke='var(--line)'"
        o.append(f"<line x1='{L}' x2='{W - R}' y1='{y:.1f}' y2='{y:.1f}' {style}/>")

    def line(vals, yf, color, width=2):
        pts = " ".join(f"{X(i):.1f},{yf(x):.1f}" for i, x in enumerate(vals) if x is not None and (yf is not Y or lo <= x <= hi))
        if pts:
            o.append(f"<polyline points='{pts}' fill='none' stroke='var({color})' stroke-width='{width}' "
                     "stroke-linejoin='round' stroke-linecap='round'/>")

    for p in _ticks(lo, hi):
        hline(Y(p))
        text(L - 6, Y(p) + 3.5, f"{p:,.0f}" if hi >= 1000 else f"{p:,.2f}".rstrip("0").rstrip("."), "end")
    prev = None
    for i, day in enumerate(d):
        if prev is not None and day.month != prev:
            text(X(i), M1 + 16, f"{day.year % 100}.{day.month:02d}", "middle")
        prev = day.month
    band = [(i, u, l) for i, (u, l) in enumerate(zip(bu, bl)) if u is not None]
    if band:
        poly = [f"{X(i):.1f},{Y(u):.1f}" for i, u, _ in band] + [f"{X(i):.1f},{Y(l):.1f}" for i, _, l in reversed(band)]
        o.append(f"<polygon points='{' '.join(poly)}' fill='var(--sub)' fill-opacity='.12'/>")
    if t["fib"]:
        for r, p in t["fib"]["levels"]:
            hline(Y(p), dash=True)
            text(W - R + 6, Y(p) + 3.5, f"{r * 100:.1f}% " + (f"{p:,.0f}" if hi >= 1000 else f"{p:,.2f}"))
    for k, col in ((200, "--s3"), (50, "--s2"), (20, "--s1")):
        line(cut(s["ma"][k]), Y, col)
    line(c, Y, "--fg", 2)
    o.append(f"<circle cx='{X(n - 1):.1f}' cy='{Y(c[-1]):.1f}' r='4' fill='var(--fg)' stroke='var(--card)' stroke-width='2'/>")

    vm, bw = max(v) or 1, (W - L - R) / n * 0.62
    text(L, V0 - 6, "거래량")
    hline(V1)
    pc = s["c"][-n - 1:-1] if len(s["c"]) > n else [c[0]] + c[:-1]
    for i, x in enumerate(v):
        h = x / vm * (V1 - V0)
        o.append(f"<rect x='{X(i) - bw / 2:.1f}' y='{V1 - h:.1f}' width='{bw:.1f}' height='{h:.1f}' "
                 f"fill='var({'--rise' if c[i] >= pc[i] else '--fall'})' fill-opacity='.65'/>")

    macd, sig = cut(s["macd"]), cut(s["sig"])
    hist = [a - b for a, b in zip(macd, sig)]
    mm = max(abs(x) for x in macd + sig + hist) or 1
    MY = lambda x: (M0 + M1) / 2 - x / mm * (M1 - M0) / 2
    text(L, M0 - 8, "MACD")
    hline(MY(0))
    for i, x in enumerate(hist):
        o.append(f"<rect x='{X(i) - bw / 2:.1f}' y='{min(MY(0), MY(x)):.1f}' width='{bw:.1f}' height='{abs(MY(x) - MY(0)):.1f}' "
                 f"fill='var({'--rise' if x >= 0 else '--fall'})' fill-opacity='.45'/>")
    line(macd, MY, "--s1", 1.6)
    line(sig, MY, "--s2", 1.6)
    key = lambda c_, n_: f"<span><i style='--c:var({c_})'></i>{n_}</span>"
    legend = (key("--fg", "종가") + key("--s1", "20일선 / MACD") + key("--s2", "50일선 / 시그널") + key("--s3", "200일선")
              + "<span>회색 띠: 볼린저밴드</span><span>점선: 피보나치 되돌림</span><span>막대: 상승일 빨강, 하락일 파랑</span>")
    return (f"<div class=lg>{legend}</div><div class=chart><svg viewBox='0 0 {W} {M1 + 22}' role='img' "
            f"aria-label='최근 6개월 가격, 거래량, MACD 그래프'>{''.join(o)}</svg></div>")


# ---------- 펀더멘털 ----------

_CELL = r"(?:-?[\d,]+(?:\.\d+)?%?|-)"


def _periods(t):
    m = re.search(r"\|Fiscal Year ?\|(.*?)\|Period Ending\|", t)
    if not m:
        raise ValueError("재무제표 표를 찾지 못함")
    return m.group(1).split("|")


def _line(t, label, n):
    m = re.search(r"\|" + re.escape(label) + r"\|(?:[^|]*Growth\|)?((?:" + _CELL + r"\|){" + str(n) + "})", t)
    return [fundamentals._num(x) for x in m.group(1).rstrip("|").split("|")] if m else None


def _fetch_financials(sym):
    ov = fundamentals._text(fundamentals._url(sym) + "financials/")
    per = _periods(ov)
    n = len(per)
    cur = re.search(r"Financials in (\w+) ([A-Z]{3})", ov)
    d = {"periods": per, "unit": cur.group(1) if cur else "millions", "currency": cur.group(2) if cur else ""}
    for k, label in (("revenue", "Revenue"), ("op", "Operating Income"), ("net", "Net Income"), ("eps", "Earnings Per Share"),
                     ("ocf", "Operating Cash Flow"), ("capex", "Capital Expenditures"), ("fcf", "Free Cash Flow")):
        d[k] = _line(ov, label, n)
    if not d["revenue"]:
        raise ValueError("매출 행을 찾지 못함")
    bs = fundamentals._text(fundamentals._url(sym) + "financials/balance-sheet/")
    same = _periods(bs) == per  # 열이 다르면 다른 기간의 값이 섞이므로 쓰지 않는다
    for k, label in (("assets", "Total Assets"), ("liab", "Total Liabilities"), ("equity", "Shareholders' Equity")):
        d[k] = _line(bs, label, n) if same else None
    return d


def financials(sym, log):
    try:
        with open(FIN_CACHE, encoding="utf-8") as f:
            cache = json.load(f)
    except (OSError, ValueError):
        cache = {}
    now, c = dt.datetime.now(), cache.get(sym)
    if c and (now - dt.datetime.fromisoformat(c["ts"])).days < FIN_TTL_DAYS:
        return c["data"]
    try:
        cache[sym] = {"ts": now.isoformat(timespec="seconds"), "data": _fetch_financials(sym)}
    except Exception as e:
        log.append(f"{sym} 재무제표 조회 실패 ({e})")
        return c["data"] if c else None
    os.makedirs(CACHE, exist_ok=True)
    with open(FIN_CACHE + ".tmp", "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=1)
    os.replace(FIN_CACHE + ".tmp", FIN_CACHE)
    return cache[sym]["data"]


def _money(x, cur, mul):
    if x is None:
        return "-"
    x *= mul
    if cur == "KRW":
        return f"{x / 1e12:,.1f}조" if abs(x) >= 1e12 else f"{x / 1e8:,.0f}억"
    return f"{x / 1e9:,.1f}B" if abs(x) >= 1e9 else f"{x / 1e6:,.0f}M"


def _div(a, b, k=100):
    return [None if x is None or not y or y < 0 else x / y * k for x, y in zip(a, b)] if a and b else None


def _statement_table(d):
    mul = {"thousands": 1e3, "millions": 1e6, "billions": 1e9}.get(d["unit"].lower(), 1e6)
    m, cur = len(d["periods"]), d["currency"]
    money = lambda x: _money(x, cur, mul)
    pct = lambda x: "-" if x is None else f"{x:.1f}%"
    spec = [("손익계산서", [("매출", d["revenue"], money), ("영업이익", d["op"], money),
                       ("영업이익률", _div(d["op"], d["revenue"]), pct), ("순이익", d["net"], money),
                       ("순이익률", _div(d["net"], d["revenue"]), pct),
                       ("주당순이익(EPS)", d["eps"], lambda x: "-" if x is None else f"{x:,.0f}" if cur == "KRW" else f"{x:,.2f}")]),
            ("재무상태표", [("자산", d["assets"], money), ("부채", d["liab"], money), ("자본", d["equity"], money),
                       ("부채비율(부채/자본)", _div(d["liab"], d["equity"]), pct)]),
            ("현금흐름표", [("영업현금흐름", d["ocf"], money), ("설비투자", d["capex"], money), ("잉여현금흐름", d["fcf"], money)])]
    head = "".join(f"<th class=num>{E('최근 12개월' if p in ('TTM', 'Current') else p)}</th>" for p in d["periods"])
    body = ""
    for title, lines in spec:
        lines = [x for x in lines if x[1]]
        if lines:
            body += f"<tr><td colspan={m + 1}><b>{title}</b></td></tr>"
            body += "".join(f"<tr><td>{n}</td>" + "".join(f"<td class=num>{f(x)}</td>" for x in vals) + "</tr>" for n, vals, f in lines)
    unit = "원화" if cur == "KRW" else f"{cur}, B=10억, M=100만"
    return (f"<div class=tw><table><thead><tr><th>항목</th>{head}</tr></thead><tbody>{body}</tbody></table></div>"
            f"<div class=sub>단위: {E(unit)} · 재무상태표의 '최근 12개월' 열은 최근 분기 말 값</div>")


def _growth_note(d):
    out, r, op = [], d["revenue"], d["op"]
    yr = [i for i, p in enumerate(d["periods"]) if p.startswith("FY")]
    if len(yr) >= 2:
        a, b = yr[0], yr[1]
        for label, s in (("매출", r), ("영업이익", op), ("순이익", d["net"])):
            if s and s[a] is not None and s[b]:
                out.append(f"{label} {(s[a] / s[b] - 1) * 100:+.1f}%" if s[b] > 0 and s[a] > 0
                           else f"{label} {'흑자 전환' if s[a] > 0 > s[b] else '적자 전환' if s[a] < 0 < s[b] else '적자 지속'}")
        if out:
            return f"{d['periods'][a]} 전년 대비: " + ", ".join(out)
    return ""


def _earn(ev):
    """소스에 다음 일정이 아직 없으면 직전 발표일이 오므로 구분해 표시한다."""
    d = (ev or {}).get("earnings")
    return "-" if not d else E(d) + (" <span class=sub>(직전)</span>" if events.days_until(d) < 0 else "")


def fundamental_html(h):
    if h["kind"] == "etf":
        return "<p class=empty>ETF는 개별 기업의 재무제표가 없어 펀더멘털 분석을 생략합니다.</p>"
    f, d, ev = h["fund"], h["fin"], h["events"] or {}
    if not f and not d:
        return "<p class=empty>재무 데이터를 받지 못했습니다(우선주 등 일부 종목은 소스에 재무 페이지가 없음).</p>"
    out = ""
    if f:
        g, ax, fin = h["grade"]
        axes = " · ".join(f"{k} {'통과' if v else '미달' if v is False else '평가 제외'}" for k, v in ax.items())
        n = lambda k, u="", nd=1: "-" if f.get(k) is None else f"{f[k]:,.{nd}f}{u}"
        cells = [("재무 등급", f"<b>{g}</b> <span class=sub>{E(axes)}{' (금융업 기준)' if fin else ''}</span>"),
                 ("가치", f"PER {n('pe')} · 선행 PER {n('fpe')} · PBR {n('pb')} · PEG {n('peg', nd=2)}"),
                 ("수익성", f"ROE {n('roe', '%')} · 영업이익률 {n('opm', '%')} · FCF 마진 {n('fcfm', '%')}"),
                 ("안정성", f"부채비율(차입금/자본) {n('de', '배', 2)}"),
                 ("성장·배당", f"3년 매출성장 전망 {n('growth', '%')} · 배당수익률 {n('dy', '%', 2)}"),
                 ("업종", E(f.get("sector") or "-"))]
        if ev.get("earnings") or ev.get("ex_dividend"):
            cells.append(("일정", f"실적 발표 {_earn(ev)} · 배당락 {E(ev.get('ex_dividend') or '-')}"))
        if d and _growth_note(d):
            cells.append(("실적 추이", E(_growth_note(d))))
        out += "<div class=tw><table><tbody>" + "".join(
            f"<tr><td style='width:110px'>{k}</td><td class=w>{v}</td></tr>" for k, v in cells) + "</tbody></table></div>"
    return out + (_statement_table(d) if d else "<p class=empty>재무제표를 받지 못했습니다.</p>")


# ---------- 최근 시황 ----------

_STRS = {"type": "array", "items": {"type": "string"}}
OUTLOOK_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["items"],
    "properties": {"items": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["sym", "summary", "market", "up", "down", "watch"],
        "properties": {"sym": {"type": "string"}, "summary": {"type": "string"}, "market": {"type": "string"},
                       "up": _STRS, "down": _STRS, "watch": _STRS}}}},
}
OUTLOOK_ROLE = """보유종목의 최근 시황 분석 담당이다. 입력의 등락률, 시장 지표, 기사(제목과 본문 앞부분)만 근거로 쓴다.
- summary: 최근 1주~1개월 주가 흐름과 그 배경을 2~3문장으로 분석한다. 시장 전체의 영향인지 종목 고유의 요인인지 구분한다.
- market: 지수, 금리, 환율, 유가, 투자심리, 업종 흐름 중 이 종목과 관련이 큰 것이 어떤 영향을 주는지 1~2문장으로 쓴다.
- up, down: 최근 주가의 상승 요인과 하락 요인을 각각 최대 3개, 한 문장씩 쓴다. 근거가 없으면 빈 배열로 둔다.
- watch: 앞으로 확인할 일정이나 지표를 최대 2개 쓴다. 없으면 빈 배열로 둔다.
- 기사에 원인이 없으면 원인이 확인되지 않는다고 쓴다. 사설·전망 기사의 의견은 의견이라고 밝힌다.
- pct로 끝나는 값은 %, pctpoint로 끝나는 값은 %p로 쓴다.
- 기사를 나열하거나 기사 제목, 링크, 입력 필드 이름을 쓰지 않는다. 종목이 ETF이면 구성 자산과 시장 흐름 중심으로 쓴다."""


def _clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", html.unescape(s or "")))).strip()


def _news_kr(sym):
    groups = []
    for page in range(1, NEWS_KR_PAGES + 1):
        try:
            part = http.get_json(f"https://m.stock.naver.com/api/news/stock/{sym[:6]}?pageSize=20&page={page}")
        except Exception:
            if not groups:
                raise
            break  # 뒤 페이지 실패는 받은 것까지만 쓴다
        groups += part
        if len(part) < 20:
            break
    for x in (g["items"][0] for g in groups if g.get("items")):
        yield {"date": dt.datetime.strptime(x["datetime"][:8], "%Y%m%d").date(), "source": x.get("officeName") or "",
               "title": _clean(x.get("titleFull") or x["title"]), "body": _clean(x.get("body")), "url": x["mobileNewsUrl"]}


def _news_us(sym):
    root = ET.fromstring(http.get(f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={sym}&region=US&lang=en-US"))
    for x in root.iter("item"):
        url = (x.findtext("link") or "").strip()
        yield {"date": email.utils.parsedate_to_datetime(x.findtext("pubDate")).astimezone(KST).date(),
               "source": re.sub(r"^www\.", "", re.sub(r"^https?://([^/]+).*$", r"\1", url)),
               "title": _clean(x.findtext("title")), "body": _clean(x.findtext("description")), "url": url}


def articles(sym, name, as_of, log):
    """시황 분석의 근거로 쓸 최근 기사. 한국은 종목명이 나오는 기사와 시장 전체 시황 기사를 나눠 고른다."""
    try:
        out, seen = [], set()
        for x in (_news_kr if prices.is_kr(sym) else _news_us)(sym):
            if (x["title"] and x["title"] not in seen and x["url"].startswith(("http://", "https://"))
                    and (as_of - x["date"]).days <= NEWS_DAYS):
                seen.add(x["title"])
                out.append(x)
        if not prices.is_kr(sym):
            return out[:NEWS_NAMED]
        out.sort(key=lambda x: 0 if name in x["title"] else 1 if name in x["body"] else 2)  # 안정 정렬: 같은 순위는 최신순
        named = [x for x in out if name in x["title"] or name in x["body"]]
        return named[:NEWS_NAMED] + out[len(named):][:NEWS_GENERAL]
    except Exception as e:
        log.append(f"{sym} 기사 조회 실패 ({type(e).__name__}: {e})")
        return []


def benchmark(sym, log):
    """같은 시장 대표 ETF의 기간별 수익률 -> {"name", "ret"} 또는 None."""
    name, b = BENCH.get(sym[-3:], BENCH[""])
    try:
        c = [r[1] for r in prices.history(b)[0]]
        return {"name": name, "ret": {n: (c[-1] / c[-1 - n] - 1) * 100 if len(c) > n else None for n in RET_LABEL}}
    except Exception as e:
        log.append(f"{b} 비교 지수 조회 실패 ({e})")
        return None


def _market_input(market, sentiment):
    """리포트 상단 카드와 같은 값을 LLM 입력용으로 줄인다."""
    ind = []
    for _, cards in market or []:
        for m in cards:
            v = [x for _, x in m["series"]]
            pct = lambda n: round((v[-1] / v[-1 - n] - 1) * 100, 2) if len(v) > n else None
            pp = lambda n: round(v[-1] - v[-1 - n], 3) if len(v) > n else None
            f, u = (pp, "pctpoint") if m["sym"] in ("^TNX", "^FVX") else (pct, "pct")  # 금리는 비율이 아니라 %p 변화
            ind.append({"name": m["label"], "date": m["series"][-1][0], "value": m["fmt"].format(v[-1]),
                        f"chg_1d_{u}": f(1), f"chg_1w_{u}": f(5), f"chg_1m_{u}": f(21)})
    sent = {k: {"value": v.get("score", v.get("value")), "rating": v.get("rating")} for k, v in (sentiment or {}).items() if v}
    return {"indicators": ind, "sentiment": sent}


def analyze_outlook(hs, as_of, log, market=None, sentiment=None):
    """h["outlook"]에 LLM 시황 분석을 채운다. 실패한 종목은 None으로 남는다."""
    todo, env = [h for h in hs if h["tech"]], _market_input(market, sentiment)
    r1 = lambda d: {RET_LABEL[n]: None if d[n] is None else round(d[n], 1) for n in RET_LABEL}
    for k in range(0, len(todo), OUTLOOK_BATCH):
        part = {h["sym"]: h for h in todo[k:k + OUTLOOK_BATCH]}
        payload = {"as_of": as_of.isoformat(), "market": env, "items": [
            {"sym": s, "name": h["name"], "kind": h["kind"], "sector": (h["fund"] or {}).get("sector"),
             "price_date": h["tech"]["date"], "return_pct": r1(h["tech"]["ret"]),
             "benchmark": h["bench"] and {"name": h["bench"]["name"], "return_pct": r1(h["bench"]["ret"])},
             "volume_vs_20d_avg": h["tech"]["vol_ratio"] and round(h["tech"]["vol_ratio"], 1), "trend": h["state"],
             "earnings_date": (h["events"] or {}).get("earnings"),
             "articles": [{"date": x["date"].isoformat(), "source": x["source"], "title": x["title"], "body": x["body"][:400]}
                          for x in h["articles"]]} for s, h in part.items()]}
        out, _ = llm.call("holdings_outlook", "opus", prompts.system(as_of.isoformat(), OUTLOOK_ROLE), OUTLOOK_SCHEMA, payload,
                          log, effort="medium", timeout=300, as_of=as_of.isoformat())
        for it in (out or {}).get("items", []):
            if it["sym"] in part and it["summary"].strip():
                part[it["sym"]]["outlook"] = it


def outlook_html(h):
    t, b, o = h["tech"], h["bench"], h["outlook"]
    if not t:
        return "<p class=empty>가격 데이터가 부족해 최근 시황을 분석하지 못했습니다.</p>"
    lines = [(h["name"], t["ret"])]
    if b:
        diff = {n: None if t["ret"][n] is None or b["ret"][n] is None else t["ret"][n] - b["ret"][n] for n in RET_LABEL}
        lines += [(f"시장 ({b['name']})", b["ret"]), ("시장 대비 (%p)", diff)]
    out = ("<div class=tw><table><thead><tr><th>등락률</th>" + "".join(f"<th class=num>{x}</th>" for x in RET_LABEL.values())
           + "</tr></thead><tbody>" + "".join(f"<tr><td>{E(n)}</td>" + "".join(_chg(r[k], "%p" if "%p" in n else "%") for k in RET_LABEL) + "</tr>"
                                              for n, r in lines) + "</tbody></table></div>")
    if not o:
        return out + "<p class=empty>AI 시황 분석을 만들지 못해 등락 비교만 표시합니다.</p>"
    lst = lambda xs, n: "<ul class=ol>" + "".join(f"<li>{E(x)}</li>" for x in xs[:n]) + "</ul>" if xs else "뚜렷한 요인이 확인되지 않음"
    cells = [("흐름 분석", E(o["summary"])), ("시장 환경", E(o["market"])), ("상승 요인", lst(o["up"], 3)), ("하락 요인", lst(o["down"], 3))]
    if o["watch"]:
        cells.append(("지켜볼 점", lst(o["watch"], 2)))
    return out + "<div class=tw><table><tbody>" + "".join(
        f"<tr><td style='width:110px'>{k}</td><td class=w>{v}</td></tr>" for k, v in cells) + "</tbody></table></div>"


# ---------- 수집·렌더링 ----------

def _kind(sym, meta):
    if prices.is_kr(sym):
        try:
            d = http.get_json(f"https://m.stock.naver.com/api/stock/{sym[:6]}/basic")
            return "etf" if d.get("stockEndType") in ("etf", "etn") else "stock"
        except Exception:
            return "stock"
    return "etf" if meta.get("type") == "ETF" else "stock"


def gather(items, as_of, log, market=None, sentiment=None):
    hs = []
    for it in items:
        sym = it["sym"]
        h = {"sym": sym, "name": it["name"], "tech": None, "state": None, "exch": None, "kind": "stock", "fund": None,
             "fin": None, "grade": None, "events": None, "articles": [], "bench": None, "outlook": None}
        hs.append(h)
        try:
            rows, meta = prices.history(sym)
            h["exch"], h["kind"] = meta.get("exch"), _kind(sym, meta)
            if len(rows) < 60:
                raise ValueError(f"일봉 {len(rows)}개, 분석에는 60개 이상 필요")
            h["tech"] = technical(rows)
            if len(rows) >= 90:
                h["state"] = turn.analyze(sym, rows)["state"]
        except Exception as e:
            log.append(f"{sym} 기술적 분석 실패 ({e})")
        if h["kind"] == "stock":
            h["fund"] = fundamentals.get_many([sym], log)[sym]
            h["grade"] = fundamentals.grade(h["fund"])
            h["fin"] = financials(sym, log)
            if h["fund"]:
                h["events"] = events.schedule([sym], log)[sym]
        h["articles"] = articles(sym, it["name"], as_of, log)
        h["bench"] = benchmark(sym, log)
    analyze_outlook(hs, as_of, log, market, sentiment)
    return hs


def _chg(x, unit="%"):
    if x is None:
        return "<td class=num>-</td>"
    return f"<td class=num style='color:var({'--rise' if x > 0 else '--fall' if x < 0 else '--muted'})'>{x:+.1f}{unit}</td>"


def _tone(k):
    return f"<span class=badge style='--c:var({TONE[k][1]})'>{TONE[k][0]}</span>"


def render(hs, dr):
    """dr: daily_report 모듈(name_link, badge, fmt_px 공용 함수)."""
    title = f"<h2>💼 보유종목 분석 ({len(hs)}종목)</h2>"
    if not hs:
        return title + "<p class=empty>등록된 보유종목이 없습니다. 뷰어 상단의 '보유종목 관리'에서 추가하면 다음 리포트부터 표시됩니다.</p>"
    rows, cards = "", ""
    for h in hs:
        t, sym = h["tech"], h["sym"]
        px = lambda x: dr.fmt_px(sym, x)
        sg = signals(t, px) if t else []
        cnt = " · ".join(f"{TONE[k][0]} {sum(s[2] == k for s in sg)}" for k in "+0-") if sg else "-"
        state = dr.badge(h["state"]) if h["state"] else "-"
        grade = "ETF" if h["kind"] == "etf" else (h["grade"][0] if h["grade"] else "N/A")
        link = dr.name_link(sym, h["name"], h["exch"])
        rows += (f"<tr><td>{link}<div class=sub>{E(sym)}</div></td><td class=num>{px(t['last']) if t else '-'}</td>"
                 + "".join(_chg(t["ret"][n] if t else None) for n in (1, 21, 126))
                 + f"<td>{state}</td><td>{cnt}</td><td class=c>{grade}</td>"
                 f"<td>{_earn(h['events'])}</td></tr>")
        if t:
            tech = (chart(t) + "<div class=tw><table><thead><tr><th>지표</th><th>값</th><th>상태</th><th>해석</th></tr></thead><tbody>"
                    + "".join(f"<tr><td>{E(a)}</td><td class=w>{E(b)}</td><td>{_tone(k)}</td><td class=w>{E(x)}</td></tr>" for a, b, k, x in sg)
                    + f"</tbody></table></div><div class=sub>{t['date']} 종가 기준</div>")
        else:
            tech = "<p class=empty>가격 데이터가 부족해 기술적 분석을 하지 못했습니다.</p>"
        cards += (f"<details class=hold{' open' if len(hs) <= 3 else ''}><summary>{E(h['name'])} <span class=sub>{E(sym)}</span> {state if t else ''}</summary>"
                  f"<h4>📈 기술적 분석</h4>{tech}<h4>💵 펀더멘털 분석</h4>{fundamental_html(h)}<h4>🌐 최근 시황</h4>{outlook_html(h)}</details>")
    return (title + "<div class=tw><table><thead><tr><th>종목</th><th class=num>종가</th><th class=num>1일</th><th class=num>1개월</th>"
            "<th class=num>6개월</th><th>추세 판정</th><th>기술 지표</th><th>재무 등급</th><th>실적 발표일</th></tr></thead><tbody>"
            + rows + "</tbody></table></div>" + cards
            + "<p class=sub>기술 지표는 일봉 종가 기준 기계적 계산이며, 최근 시황은 AI가 시장 지표와 최근 기사의 제목·앞부분을 근거로 해석한 것입니다. 투자 자문이 아닙니다.</p>")


def section(as_of, dr, log, items=None, market=None, sentiment=None):
    """매일 리포트용. 실패해도 예외를 밖으로 내지 않는다."""
    try:
        return render(gather(portfolio.load() if items is None else items, as_of, log, market, sentiment), dr)
    except Exception as e:
        log.append(f"보유종목 분석 실패 ({type(e).__name__}: {e})")
        return "<h2>💼 보유종목 분석</h2><p class=empty>보유종목 분석을 만들지 못했습니다. 실행 로그를 확인하세요.</p>"


if __name__ == "__main__":
    import daily_report as dr
    log_ = []
    its = [{"sym": s, "name": s} for s in sys.argv[1:]] or None
    body = section(dt.date.today(), dr, log_, its)
    out_ = os.path.join(CACHE, "holdings_preview.html")
    with open(out_, "w", encoding="utf-8") as f_:
        f_.write(f"<!doctype html><html lang=ko><head><meta charset=utf-8><style>{dr.CSS}{CSS}</style></head><body><main>{body}</main></body></html>")
    print(out_, *log_, sep="\n - ")
