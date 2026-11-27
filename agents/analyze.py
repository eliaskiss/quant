"""3단계: 분석 agent (기술·재무·뉴스·포트폴리오). 실행: python3 -m agents.analyze [--no-llm] [SYM ...]

설계 4~6장. 종목 카드(숫자)는 코드가 만든다.
  기술·재무: 코드가 기본 판정(base)을 내고, LLM(opus)은 입력 근거가 있을 때만 한 단계 조정
  뉴스: LLM(sonnet + WebSearch·WebFetch)이 판정. 출처 없는 이벤트는 코드가 버림
  포트폴리오: 판정은 코드(표시만), LLM(opus)은 서술과 고정 ETF 비중 의견
입력: 인자로 심볼을 주면 그 종목만(/stock용), 없으면 select 결과 후보 + 고정 ETF 5종
출력: daily_report/data/analyze/YYYY-MM-DD.json (심볼 지정 시 analyze/stock/)
"""
import datetime as dt, json, os, statistics, sys, time
from concurrent.futures import ThreadPoolExecutor

import fundamentals
import turn
from collect import etf_weights, events, kr_market, prices
from collect.config import DATA, FIXED_ETFS

from . import llm, prompts

OPUS, SONNET = "opus", "sonnet"
NEWS_TOOLS = ["WebSearch", "WebFetch"]
VERDICTS = ["positive", "neutral", "negative"]
STEP = {"negative": 0, "neutral": 1, "positive": 2}
FLAGS = ["overheated", "earnings_soon", "high_valuation", "low_liquidity", "theme_fading", "data_missing", "event_risk"]
MIN_VALUE_AVG20 = {"KR": 100e8, "US": 50e6}
FIXED = {s: n for n, s in FIXED_ETFS}
FUND_KEYS = ("pe", "fpe", "pb", "peg", "roe", "opm", "fcfm", "de", "growth", "dy")


def _r(x, n=2):
    return None if x is None else round(x, n)


def _market(sym):
    return "KR" if sym.endswith((".KS", ".KQ")) else "US"


# ---------- 종목 카드 (코드) ----------

def _levels(close, a, market):
    """진입·손절 시나리오 (설계 5.1). LLM은 이 값만 참조한다."""
    nd = 0 if market == "KR" else 2
    out = {}
    conf, low = a.get("conf"), a.get("last_low")
    if conf:
        entry = max(close, conf)
        out["breakout"] = {"entry": _r(entry, nd), "stop": _r(low, nd) if low and low < entry else None,
                           "basis": "기준가(conf) 돌파 진입, 손절은 최근 피벗 저점(last_low)"}
    if a.get("ma50"):
        out["pullback"] = {"entry": _r(a["ma50"], nd), "stop": _r(a["ma50"] * 0.97, nd),
                           "basis": "50일선 눌림 진입, 손절은 50일선 -3%"}
    return out


def _corr(rows_a, rows_b, n=60):
    ma, mb = {d: c for d, c, _ in rows_a}, {d: c for d, c, _ in rows_b}
    ds = sorted(set(ma) & set(mb))[-(n + 1):]
    if len(ds) < 30:
        return None
    ra = [ma[ds[i]] / ma[ds[i - 1]] - 1 for i in range(1, len(ds))]
    rb = [mb[ds[i]] / mb[ds[i - 1]] - 1 for i in range(1, len(ds))]
    try:
        return round(statistics.correlation(ra, rb), 2)
    except statistics.StatisticsError:
        return None


def _sector_median(sector, cache):
    if not sector:
        return None, 0
    peers = [v["data"] for v in cache.values() if v.get("data") and v["data"].get("sector") == sector]
    if len(peers) < 3:  # 표본이 3개 미만이면 비교 생략 (설계 5.1)
        return None, len(peers)
    med = {}
    for k in FUND_KEYS:
        xs = [p[k] for p in peers if p.get(k) is not None]
        med[k] = _r(statistics.median(xs)) if len(xs) >= 3 else None
    return med, len(peers)


def build_cards(items, as_of, log):
    """items: [{sym, name, kind, origin, themes, select_note, volume_rank}] -> {id: card}"""
    syms = [i["sym"] for i in items]
    etf_syms = [s for _, s in FIXED_ETFS]
    res = prices.many(sorted(set(syms) | set(etf_syms)))
    stocks = [i["sym"] for i in items if i["kind"] == "stock"]
    fund = fundamentals.get_many(stocks, log)
    fcache = fundamentals._load_cache()
    sched = events.schedule(stocks, log)
    weights = etf_weights.weights(log)

    cards = {}
    for it in items:
        s = it["sym"]
        r = res.get(s)
        if r is None or isinstance(r, Exception) or len(r[0]) < 60:
            log.append(f"{s}: 가격 데이터 부족으로 분석 제외 ({r if isinstance(r, Exception) else 'rows'})")
            continue
        rows, meta = r
        m = prices.metrics(rows)
        try:
            a = turn.analyze(s, rows)
        except Exception as e:
            log.append(f"{s}: 추세 판정 실패 ({e})")
            continue
        mk = _market(s)
        close = m["close"]
        gap = _r((close / a["conf"] - 1) * 100) if a.get("conf") else None
        c = {
            "id": s, "name": it.get("name") or s, "market": mk, "kind": it["kind"], "exch": meta.get("exch"),
            "currency": "KRW" if mk == "KR" else "USD",
            "origin": it.get("origin", []), "themes": it.get("themes", []), "select_note": it.get("select_note"),
            "price": {k: m[k] for k in ("date", "close", "chg_1d", "chg_5d", "chg_20d")},
            "trend": {"state": a["state"], "conf": _r(a.get("conf")), "gap_from_conf": gap,
                      "last_low": _r(a.get("last_low")), "ma50": _r(a.get("ma50")), "ma200": _r(a.get("ma200")),
                      "above_ma50_pct": _r((close / a["ma50"] - 1) * 100) if a.get("ma50") else None,
                      "rsi": _r(a["rsi"], 1), "macd_up": a["macd"], "higher_low": a["hl"], "breakout": a["brk"],
                      "dist_52w_high": _r(a["dd"]), "short_history": a["short"]},
            "levels": _levels(close, a, mk),
            "volume": {"value": _r(m["value"], 0), "value_avg20": _r(m["value_avg20"], 0),
                       "ratio_20d": m["value_ratio_20d"], "rank": it.get("volume_rank")},
        }
        if it["kind"] == "stock":
            f = fund.get(s)
            grade, axes, fin = fundamentals.grade(f)
            med, n = _sector_median((f or {}).get("sector"), fcache)
            c["fund"] = {"grade": grade, "axes": axes, "financial": fin, "sector": (f or {}).get("sector"),
                         **{k: (f or {}).get(k) for k in FUND_KEYS}, "sector_median": med, "sector_n": n}
            sc = sched.get(s) or {}
            c["events"] = {"earnings": sc.get("earnings"), "ex_dividend": sc.get("ex_dividend"),
                           "earnings_in_days": events.days_until(sc.get("earnings"), dt.date.fromisoformat(as_of))}
            if mk == "KR":
                try:
                    c["events"]["disclosures"] = kr_market.disclosures(s, as_of=dt.date.fromisoformat(as_of))
                except Exception as e:
                    c["events"]["disclosures"] = None
                    log.append(f"{s} 공시 조회 실패 ({e})")
        key = etf_weights.key_of(s)
        c["etf"] = {"overlap": {e: _r(w.get(key, 0)) for e, w in weights.items() if e != s},
                    "corr_60d": {e: _corr(rows, res[e][0]) for e in etf_syms
                                 if e != s and not isinstance(res.get(e), Exception) and res.get(e)}}
        c["base"] = base_verdicts(c)
        cards[s] = c
    return cards


# ---------- 코드 기본 판정 (설계 6.2) ----------

def base_verdicts(c):
    t, out, flags = c["trend"], {}, []
    if t["rsi"] is not None and t["rsi"] > 75:
        flags.append("overheated")
    if c["kind"] == "stock" and (c["volume"]["value_avg20"] or 0) < MIN_VALUE_AVG20[c["market"]]:
        flags.append("low_liquidity")
    ev = c.get("events") or {}
    if ev.get("earnings_in_days") is not None and 0 <= ev["earnings_in_days"] <= 7:
        flags.append("earnings_soon")

    st, close = t["state"], c["price"]["close"]
    if st.startswith("하락추세") or (t["last_low"] and close < t["last_low"]):
        tv = "negative"
    elif st.startswith(("상승전환 확인", "상승추세 유지")) and t["rsi"] <= 72 and (
            (t["gap_from_conf"] is not None and t["gap_from_conf"] <= 8)
            or (t["above_ma50_pct"] is not None and 0 <= t["above_ma50_pct"] <= 4)):
        tv = "positive"   # 돌파 후 +8% 이내 또는 50일선 위 0~4%(눌림목)
    else:
        tv = "neutral"
    out["technical"] = tv

    if c["kind"] == "stock":
        f = c["fund"]
        med_de = (f.get("sector_median") or {}).get("de")
        if f["grade"] == "D" or (f.get("fcfm") is not None and f["fcfm"] < 0 and f.get("de") is not None
                                 and med_de and f["de"] > 2 * med_de):
            fv = "negative"
        elif f["grade"] in ("A", "B"):
            fv = "positive"
        else:
            fv = "neutral"
        if f["grade"] == "N/A":
            flags.append("data_missing")
        out["fundamental"] = fv
        corr = [v for v in c["etf"]["corr_60d"].values() if v is not None]
        dup = any(c["etf"]["overlap"].get(e, 0) > 5 and (c["etf"]["corr_60d"].get(e) or 0) > 0.85
                  for e in c["etf"]["overlap"])
        out["portfolio"] = "negative" if dup else "positive" if corr and max(corr) < 0.6 else "neutral"
    out["flags"] = flags
    return out


# ---------- LLM 스키마·역할 ----------

def _item_schema(extra, required_extra, verdict=True, adjust=False):
    props = {"id": {"type": "string"}}
    req = ["id"]
    if verdict:
        props.update(verdict={"type": "string", "enum": VERDICTS},
                     confidence={"type": "string", "enum": ["high", "mid", "low"]},
                     reasons={"type": "array", "items": {"type": "string"}},
                     flags={"type": "array", "items": {"type": "string", "enum": FLAGS}})
        req += ["verdict", "confidence", "reasons", "flags"]
    if adjust:
        props["adjust_reason"] = {"type": "string"}
        req.append("adjust_reason")
    props.update(extra)
    return {"type": "object", "properties": props, "required": req + required_extra, "additionalProperties": False}


def _list_schema(key, item, more=None):
    props = {key: {"type": "array", "items": item}, **(more or {})}
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


ADJUST_RULE = """입력의 base_verdict는 코드가 정한 기본 판정이다. 입력 근거가 있을 때만 한 단계
(positive↔neutral, neutral↔negative) 조정할 수 있다. 두 단계 조정은 허용되지 않는다.
조정하면 adjust_reason에 입력 필드를 근거로 이유를 쓴다. 조정하지 않으면 adjust_reason은 빈 문자열로 둔다.
reasons는 최대 3개, 각 60자 이내. flags는 주어진 목록에서만 고른다."""

TECH_ROLE = """기술 agent. 추세 상태와 지표를 종합해 진입 시나리오를 고른다. 도구는 쓰지 않는다.
코드 기본 판정 기준:
  positive: 상승전환 확인 또는 상승추세 유지 + RSI ≤ 72 + (기준가 대비 +8% 이내 또는 50일선 위 0~4%)
  negative: 하락추세, 또는 종가 < last_low
  그 외 neutral
""" + ADJUST_RULE + """
- scenario: breakout(기준가 돌파 진입) / pullback(50일선 눌림 진입) / wait(관망)
- 진입가·손절가는 levels에 있는 값만 참조하고 새 가격을 제시하지 않는다.
- invalidation: 시나리오가 무효가 되는 조건을 입력 필드 이름으로 쓴다 (예: "종가 < last_low").
- kind가 etf인 항목도 같은 기준으로 판단한다."""

FUND_ROLE = """재무 agent. 재무 등급과 지표를 해석한다. 도구는 쓰지 않는다.
코드 기본 판정 기준:
  positive: A·B등급
  negative: D등급, 또는 FCF 마진(fcfm) 적자이면서 부채비율(de)이 섹터 중앙값의 2배 초과
  그 외 neutral (N/A 등급은 data_missing)
""" + ADJUST_RULE + """
- positive를 유지하려면 고평가가 아니거나, 고평가가 성장률(growth)로 설명되어야 한다. 그렇지 않으면 neutral로 조정할 수 있다.
- valuation: 저평가 / 적정 / 고평가 / 불명
- strengths, weaknesses: 각 최대 3개, 입력 지표를 인용한다.
- sector_median이 null이면 절대 기준으로만 판단하고 "업계 대비", "섹터 대비" 표현을 쓰지 않는다.
- 금융업(financial=true)은 PBR·ROE 중심으로 보고 부채비율은 판단에 쓰지 않는다.
- 지표 단위: roe, opm, fcfm, growth, dy는 %, de는 배수."""

NEWS_ROLE = """뉴스·이벤트 agent. 종목마다 지난 14일 뉴스·공시와 앞으로 30일 일정을 확인한다.
종목마다 WebSearch를 1회 이상 실행하고, 필요하면 WebFetch로 기사를 열어 날짜와 내용을 확인한다.
한국 종목은 한국어 종목명으로, 미국 종목은 영문 종목명이나 티커로 검색한다.
입력의 schedule(실적 발표일·배당락일)과 disclosures(공시 제목)는 코드가 수집한 사실이다. 이것을 먼저 참고한다.
kind가 etf인 항목은 해당 시장의 매크로 이벤트(통화정책 회의, 금리, 환율, 수출·고용·물가 지표 등)를 본다.
- verdict positive: 출처가 있는 호재(가이던스 상향, 대형 수주·계약, 호실적 등)가 있음
- verdict negative: 출처가 있는 악재(실적 하향, 규제, 소송, 유상증자, 대주주 매도, 감사 의견 문제 등)가 있음
- 일정이 가깝다는 것만으로는 negative로 하지 않는다 (flags에 earnings_soon).
- 아직 결론이 나지 않은 규제·소송 등은 flags에 event_risk를 넣는다.
- events: 확인한 사건 최대 5개. url은 실제로 확인한 기사·공시 주소만 쓴다. date는 YYYY-MM-DD.
- key_risk: 가장 중요한 위험 1문장 (없으면 빈 문자열)
- reasons는 최대 3개, 각 60자 이내."""

PORT_ROLE = """포트폴리오 agent. 고정 ETF 5종(KODEX 200, KODEX 코스닥150, SPY, QQQ, SCHD)을 기준으로 해석한다. 도구는 쓰지 않는다.
stocks: 각 종목이 고정 ETF와 얼마나 겹치는지(overlap, ETF 내 비중 %)와 60일 수익률 상관계수(corr_60d)를 해석한다.
  portfolio_verdict는 코드가 정한 값이며 바꾸지 않는다 (positive: 모든 ETF와 상관 < 0.6, negative: 특정 ETF 비중 5% 초과이면서 상관 > 0.85).
  - diversification: 높음 / 중간 / 낮음 (고정 ETF 대비 분산 효과)
  - overlap_note: 겹침과 상관에 대한 1문장
etfs: 고정 ETF 5종 각각의 비중 의견 stance(확대 / 유지 / 축소)와 reasons(최대 3개, 각 60자 이내).
  추세 상태, 20일 수익률, ETF 간 상관, 시장 심리 지표(sentiment)를 근거로 쓴다. 시장 심리 지표는 참고만 한다.
summary: 고정 ETF 구성 전체에 대한 의견 2문장 이내."""

TECH_SCHEMA = _list_schema("items", _item_schema(
    {"scenario": {"type": "string", "enum": ["breakout", "pullback", "wait"]}, "invalidation": {"type": "string"}},
    ["scenario", "invalidation"], adjust=True))
FUND_SCHEMA = _list_schema("items", _item_schema(
    {"valuation": {"type": "string", "enum": ["저평가", "적정", "고평가", "불명"]},
     "strengths": {"type": "array", "items": {"type": "string"}},
     "weaknesses": {"type": "array", "items": {"type": "string"}}},
    ["valuation", "strengths", "weaknesses"], adjust=True))
EVENT = {"type": "object", "properties": {
    "date": {"type": "string"},
    "type": {"type": "string", "enum": ["earnings", "guidance", "contract", "regulation", "litigation", "offering",
                                        "insider", "audit", "dividend", "split", "macro", "other"]},
    "title": {"type": "string"}, "impact": {"type": "string", "enum": ["긍정", "부정", "중립"]},
    "url": {"type": "string"}},
    "required": ["date", "type", "title", "impact", "url"], "additionalProperties": False}
NEWS_SCHEMA = _list_schema("items", _item_schema(
    {"events": {"type": "array", "items": EVENT}, "key_risk": {"type": "string"}}, ["events", "key_risk"]))
PORT_SCHEMA = _list_schema("stocks", _item_schema(
    {"diversification": {"type": "string", "enum": ["높음", "중간", "낮음"]}, "overlap_note": {"type": "string"},
     "reasons": {"type": "array", "items": {"type": "string"}}},
    ["diversification", "overlap_note", "reasons"], verdict=False),
    {"etfs": {"type": "array", "items": _item_schema(
        {"stance": {"type": "string", "enum": ["확대", "유지", "축소"]},
         "reasons": {"type": "array", "items": {"type": "string"}}}, ["stance", "reasons"], verdict=False)},
     "summary": {"type": "string"}})


# ---------- 입력 조각 ----------

def _tech_in(c):
    return {"id": c["id"], "name": c["name"], "kind": c["kind"], "currency": c["currency"], "price": c["price"],
            "trend": c["trend"], "levels": c["levels"], "volume_ratio_20d": c["volume"]["ratio_20d"],
            "base_verdict": c["base"]["technical"]}


def _fund_in(c):
    return {"id": c["id"], "name": c["name"], "fund": c["fund"], "base_verdict": c["base"]["fundamental"]}


def _news_in(c):
    return {"id": c["id"], "name": c["name"], "market": c["market"], "kind": c["kind"],
            "themes": c["themes"], "select_note": c.get("select_note"), "schedule": c.get("events")}


def _port_in(cards, sentiment):
    stocks = [{"id": c["id"], "name": c["name"], "market": c["market"], "overlap": c["etf"]["overlap"],
               "corr_60d": c["etf"]["corr_60d"], "portfolio_verdict": c["base"]["portfolio"]}
              for c in cards.values() if c["kind"] == "stock"]
    etfs = [{"id": c["id"], "name": c["name"], "trend_state": c["trend"]["state"], "rsi": c["trend"]["rsi"],
             "chg_20d": c["price"]["chg_20d"], "dist_52w_high": c["trend"]["dist_52w_high"],
             "corr_60d": c["etf"]["corr_60d"]} for c in cards.values() if c["kind"] == "etf"]
    sent = {k: (v and {"score": v.get("score", v.get("value")), "rating": v.get("rating")})
            for k, v in (sentiment or {}).items()}
    return {"stocks": stocks, "etfs": etfs, "sentiment": sent}


# ---------- 검증 ----------

def _common(x):
    return {"confidence": x.get("confidence"), "reasons": [r[:80] for r in x.get("reasons", [])][:3],
            "flags": [f for f in x.get("flags", []) if f in FLAGS]}


def _adjusted(base, x, agent, log):
    """한 단계 조정만 허용, 조정 이유 필수 (설계 6.2)."""
    v, why = x["verdict"], (x.get("adjust_reason") or "").strip()
    if v != base and (abs(STEP[v] - STEP[base]) > 1 or not why):
        log.append(f"{agent} {x['id']}: 허용되지 않은 조정({base}→{v}, 이유 {'없음' if not why else '있음'}) → 기본 판정 유지")
        v, why = base, ""
    out = {"verdict": v, **_common(x)}
    if v != base:
        out.update(adjusted_from=base, adjust_reason=why)
    return out


def _in_window(date, as_of, back=30, fwd=45):
    try:
        d = (dt.date.fromisoformat(str(date)[:10]) - dt.date.fromisoformat(as_of)).days
    except ValueError:
        return False
    return -back <= d <= fwd


def _news_clean(x, as_of, log):
    evs = [e for e in x.get("events", []) if str(e.get("url", "")).startswith(("http://", "https://"))
           and _in_window(e.get("date"), as_of)]
    v = x["verdict"]
    need = {"negative": "부정", "positive": "긍정"}.get(v)
    if need and not any(e["impact"] == need for e in evs):  # 근거 이벤트가 남지 않으면 중립
        log.append(f"news {x['id']}: {v} 근거 이벤트(출처) 없음 → neutral")
        v = "neutral"
    return {"verdict": v, **_common(x), "events": evs[:5], "key_risk": x.get("key_risk", "")}


# ---------- 실행 ----------

def run_agents(cards, as_of, sentiment, log, use_llm=True):
    for c in cards.values():
        c["analysis"] = {"technical": None, "fundamental": None, "news": None, "portfolio": None}
    if not use_llm or not cards:
        return {}, None
    stocks = [c for c in cards.values() if c["kind"] == "stock"]
    sysm = lambda role: prompts.system(as_of, role)
    jobs = {"technical": ("analyze_technical", OPUS, sysm(TECH_ROLE), TECH_SCHEMA,
                          {"as_of": as_of, "items": [_tech_in(c) for c in cards.values()]}, ()),
            "portfolio": ("analyze_portfolio", OPUS, sysm(PORT_ROLE), PORT_SCHEMA,
                          {"as_of": as_of, **_port_in(cards, sentiment)}, ())}
    if stocks:
        jobs["fundamental"] = ("analyze_fundamental", OPUS, sysm(FUND_ROLE), FUND_SCHEMA,
                               {"as_of": as_of, "items": [_fund_in(c) for c in stocks]}, ())
    for mk in ("KR", "US"):  # 시장별로 나눠 종목당 검색 여유 확보 (2단계에서 확인)
        its = [_news_in(c) for c in cards.values() if c["market"] == mk]
        if its:
            jobs[f"news_{mk}"] = (f"analyze_news_{mk}", SONNET, sysm(NEWS_ROLE), NEWS_SCHEMA,
                                  {"as_of": as_of, "items": its}, NEWS_TOOLS)
    with ThreadPoolExecutor(len(jobs)) as ex:
        fut = {k: ex.submit(llm.call, a, m, s, sc, p, log, tools=t, as_of=as_of)
               for k, (a, m, s, sc, p, t) in jobs.items()}
        res = {k: f.result() for k, f in fut.items()}
    meta = {k: m for k, (_, m) in res.items()}

    def items(key, field="items"):
        out = res.get(key, (None, None))[0]
        return {x["id"]: x for x in (out or {}).get(field, []) if x.get("id") in cards}

    for i, x in items("technical").items():
        cards[i]["analysis"]["technical"] = {**_adjusted(cards[i]["base"]["technical"], x, "technical", log),
                                             "scenario": x["scenario"], "invalidation": x["invalidation"]}
    for i, x in items("fundamental").items():
        if cards[i]["kind"] == "stock":
            cards[i]["analysis"]["fundamental"] = {
                **_adjusted(cards[i]["base"]["fundamental"], x, "fundamental", log),
                "valuation": x["valuation"], "strengths": x["strengths"][:3], "weaknesses": x["weaknesses"][:3]}
    for mk in ("KR", "US"):
        for i, x in items(f"news_{mk}").items():
            cards[i]["analysis"]["news"] = _news_clean(x, as_of, log)
    for i, x in items("portfolio", "stocks").items():
        if cards[i]["kind"] == "stock":
            cards[i]["analysis"]["portfolio"] = {"verdict": cards[i]["base"]["portfolio"],
                                                 "diversification": x["diversification"],
                                                 "overlap_note": x["overlap_note"], "reasons": x["reasons"][:3]}
    for i, x in items("portfolio", "etfs").items():
        if cards[i]["kind"] == "etf":
            cards[i]["analysis"]["portfolio"] = {"stance": x["stance"], "reasons": x["reasons"][:3]}
    port = res.get("portfolio", (None, None))[0]
    miss = [f"{i}:{k}" for i, c in cards.items() for k, v in c["analysis"].items()
            if v is None and not (k == "fundamental" and c["kind"] == "etf")]
    if miss:
        log.append(f"분석 결과 누락(N/A): {len(miss)}건 " + ", ".join(miss[:12]) + (" ..." if len(miss) > 12 else ""))
    return meta, (port or {}).get("summary")


def _items_from_select(as_of):
    p = os.path.join(DATA, "select", f"{as_of}.json")
    if not os.path.exists(p):
        from . import select
        p, _ = select.select(as_of)
    with open(p, encoding="utf-8") as f:
        sel = json.load(f)
    tnote = {t["theme_id"]: t for t in sel["themes"]}
    items = []
    for c in sel["candidates"]:
        note = []
        for tid in c.get("themes", []):
            l = (tnote.get(tid) or {}).get("llm") or {}
            if l.get("driver") and not l.get("unverified"):
                note.append(f"테마 '{tnote[tid]['name']}': {l['driver']}")
        v = c.get("volume_llm") or {}
        if v.get("surge_reason") and not v.get("unverified"):
            note.append(f"거래대금 증가 이유: {v['surge_reason']}")
        items.append({"sym": c["sym"], "name": c["name"], "kind": "stock", "origin": c["origin"],
                      "themes": [tnote[t]["name"] for t in c.get("themes", []) if t in tnote],
                      "volume_rank": c.get("volume_rank"), "select_note": " / ".join(note) or None})
    return items, sel


def latest_collect(as_of):
    """as_of 당일 수집본, 없으면 그 이전 가장 최근 수집본 (/stock을 수집 전에 실행할 때)."""
    d = os.path.join(DATA, "collect")
    try:
        names = sorted(f for f in os.listdir(d) if f.endswith(".json") and f <= f"{as_of}.json")
    except OSError:
        return None
    if not names:
        return None
    with open(os.path.join(d, names[-1]), encoding="utf-8") as f:
        return json.load(f)


def analyze(as_of=None, syms=None, use_llm=True, items=None):
    """items: [{sym, name, kind}]를 직접 넘기면 그 종목만 분석한다 (/stock)."""
    as_of = as_of or dt.date.today().isoformat()
    log, t0 = [], time.time()
    if items:
        syms = [i["sym"] for i in items]
        items = [{"origin": ["manual"], **i} for i in items]
    elif syms:
        items = [{"sym": s, "name": FIXED.get(s), "kind": "etf" if s in FIXED else "stock", "origin": ["manual"]}
                 for s in syms]
    else:
        items, _ = _items_from_select(as_of)
        items += [{"sym": s, "name": n, "kind": "etf", "origin": ["fixed"]} for n, s in FIXED_ETFS]
    cards = build_cards(items, as_of, log)
    t_code = time.time() - t0
    sentiment = (latest_collect(as_of) or {}).get("sentiment")
    meta, port_summary = run_agents(cards, as_of, sentiment, log, use_llm)
    out = {"as_of": as_of, "generated": dt.datetime.now().isoformat(timespec="seconds"),
           "cards": list(cards.values()), "portfolio_summary": port_summary, "llm": meta, "errors": log,
           "elapsed_s": {"code": round(t_code, 1), "total": round(time.time() - t0, 1)}}
    d = os.path.join(DATA, "analyze", *(["stock"] if syms else []))
    os.makedirs(d, exist_ok=True)
    name = f"{as_of}.json" if not syms else f"{'_'.join(s.replace('.', '-') for s in syms)}_{as_of}.json"
    p = os.path.join(d, name)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, default=str)
    os.replace(p + ".tmp", p)
    return p, out


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    p, out = analyze(syms=args or None, use_llm="--no-llm" not in sys.argv)
    print(p)
    for c in out["cards"]:
        a, b = c["analysis"], c["base"]
        f = lambda k: (a.get(k) or {}).get("verdict", "-") if a.get(k) else "N/A"
        print(f"{c['id']:10s} {c['name'][:14]:14s} {c['kind']:5s} {c['trend']['state'][:10]:10s} "
              f"base T:{b['technical'][:3]} F:{b.get('fundamental', '-')[:3]} P:{b.get('portfolio', '-')[:3]} "
              f"| LLM T:{f('technical')[:3]} F:{f('fundamental')[:3]} N:{f('news')[:3]} flags {b['flags']}")
    print(f"elapsed {out['elapsed_s']}, errors {len(out['errors'])}")
    for e in out["errors"]:
        print(" -", e)
