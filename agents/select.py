"""2단계: 종목 선정 agent a(테마)·b(거래대금). 실행: python3 -m agents.select [--no-llm]

설계 10.2·10.3. 후보는 코드 점수로 확정하고, LLM(sonnet + WebSearch)은 이유만 설명한다.
입력: daily_report/data/collect/YYYY-MM-DD.json (없으면 먼저 수집)
출력: daily_report/data/select/YYYY-MM-DD.json
"""
import datetime as dt, json, os, sys, time
from concurrent.futures import ThreadPoolExecutor
from statistics import mean

import turn
from collect import kr_market, prices, us_market
from collect.config import DATA

from . import llm, prompts

THEME_STATES = ("상승전환 확인", "상승추세 유지", "전환 진행")   # 테마 안 종목 (전환 진행은 골든크로스 대기)
VOLUME_STATES = ("상승전환 확인", "상승추세 유지")
MIN_VALUE_AVG20 = {"KR": 100e8, "US": 50e6}                  # 20일 평균 거래대금 하한 (원, 달러)
KR_PRE_THEMES = 30          # 1차 필터 테마 수
KR_MIN_MEMBERS = 5          # 소속 종목이 이보다 적은 테마는 제외
KR_MAX_MEMBERS = 30         # 테마 수익률 계산에 쓰는 종목 수 (시가총액 상위)
TOP_THEMES, PER_THEME, VOLUME_PICKS = 3, 2, 4
MAX_CHG_1D = 25             # 거래대금 agent: 당일 급등 제외 기준(%)
RSI_PENALTY = (75, 20)      # RSI가 75 초과면 20점 감점
US_EXCH = {"NMS", "NGM", "NCM", "NYQ", "ASE", "PCX", "BTS", "NAS", "NYS"}
MODEL = "sonnet"
TOOLS = ["WebSearch", "WebFetch"]  # 검색 결과 페이지를 열어 날짜·내용을 확인


def pct_rank(xs):
    """값 목록 -> 0~100 백분위 (동점은 평균 순위)."""
    n = len(xs)
    if n == 1:
        return [100.0]
    order = sorted(range(n), key=lambda i: xs[i])
    r = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = 100 * ((i + j) / 2) / (n - 1)
        i = j + 1
    return r


def _trend(a):
    keys = ("state", "score", "rsi", "conf", "conf_gap", "last_low", "ma50", "ma200", "dd", "brk", "hl", "macd")
    return {k: a.get(k) for k in keys}


def _state_ok(state, allowed):
    return any(state.startswith(s) for s in allowed)


def _analyze(sym, res):
    """prices.many 결과에서 (rows, meta, metrics, turn 판정). 실패 시 None."""
    r = res.get(sym)
    if r is None or isinstance(r, Exception) or len(r[0]) < 60:
        return None
    try:
        return r[0], r[1], prices.metrics(r[0]), turn.analyze(sym, r[0])
    except Exception:
        return None


def _card(sym, name, market, info, origin, **extra):
    rows, meta, m, a = info
    return {"id": sym, "sym": sym, "name": name, "market": market, "exch": meta.get("exch"),
            "origin": [origin], "metrics": m, "trend": _trend(a), **extra}


def _pick(members, market, res, allowed, n):
    """테마 안 종목 선정: 유동성·추세 조건 통과 종목을 20일 수익률·거래대금 배율 순위로 n개."""
    ok = []
    for sym, name in members:
        info = _analyze(sym, res)
        if not info:
            continue
        m, a = info[2], info[3]
        if (m["value_avg20"] or 0) < MIN_VALUE_AVG20[market] or not _state_ok(a["state"], allowed):
            continue
        if m["chg_20d"] is None or m["value_ratio_20d"] is None:
            continue
        ok.append((sym, name, info))
    if not ok:
        return []
    p1 = pct_rank([x[2][2]["chg_20d"] for x in ok])
    p2 = pct_rank([x[2][2]["value_ratio_20d"] for x in ok])
    scored = sorted(((0.5 * a + 0.5 * b, x) for a, b, x in zip(p1, p2, ok)), key=lambda t: -t[0])
    return [(round(s, 1), x) for s, x in scored[:n]]


# ---------- a. 테마 ----------

def kr_themes(col, log):
    th = [dict(t) for t in (col.get("kr_themes") or []) if t["count"] >= KR_MIN_MEMBERS and t["chg_1d"] is not None]
    if not th:
        log.append("한국 테마: 수집 데이터 없음")
        return [], lambda syms: {}
    for t in th:
        t["rise_ratio"] = t["rise"] / t["count"]
    p1, p2 = pct_rank([t["chg_1d"] for t in th]), pct_rank([t["rise_ratio"] for t in th])
    pre = sorted(zip(p1, p2, th), key=lambda x: -(0.5 * x[0] + 0.5 * x[1]))[:KR_PRE_THEMES]
    pre = [t for _, _, t in pre]

    members = {}
    for t in pre:
        try:
            d = kr_market.theme_members(t["no"])
        except Exception as e:
            log.append(f"한국 테마 {t['name']} 종목 조회 실패 ({e})")
            continue
        st = sorted((s for s in d["stocks"] if kr_market.is_common_stock(s)), key=lambda s: -(s["mcap"] or 0))
        t["description"] = (d["description"] or "")[:300]
        members[t["no"]] = [(s["sym"], s["name"]) for s in st[:KR_MAX_MEMBERS]]
    res = prices.many(sorted({s for L in members.values() for s, _ in L}))

    rows = []
    for t in pre:
        ms = [prices.metrics(res[s][0]) for s, _ in members.get(t["no"], [])
              if not isinstance(res.get(s), Exception) and res.get(s) and len(res[s][0]) > 21]
        if len(ms) < 3:
            continue
        rows.append({**t, "ret_5d": round(mean(m["chg_5d"] for m in ms), 2),
                     "ret_20d": round(mean(m["chg_20d"] for m in ms), 2),
                     "value_ratio": round(mean(m["value_ratio_20d"] or 0 for m in ms), 2), "n_priced": len(ms)})
    if not rows:
        return [], lambda syms: res
    q5, q20 = pct_rank([r["ret_5d"] for r in rows]), pct_rank([r["ret_20d"] for r in rows])
    qr, qv = pct_rank([r["rise_ratio"] for r in rows]), pct_rank([r["value_ratio"] for r in rows])
    for r, a, b, c, d in zip(rows, q5, q20, qr, qv):
        r["score"] = round(0.4 * a + 0.3 * b + 0.2 * c + 0.1 * d, 1)
    top = [r for r in sorted(rows, key=lambda r: -r["score"]) if r["ret_20d"] > 0]
    out = []
    for r in top:
        out.append({"theme_id": f"KR:{r['no']}", "market": "KR", "name": r["name"], "score": r["score"],
                    "description": r.get("description"), "members": members[r["no"]],
                    "facts": {k: r[k] for k in ("chg_1d", "ret_5d", "ret_20d", "rise_ratio", "value_ratio",
                                                "count", "n_priced")}})
    return out, lambda syms: res


def us_themes(col, log):
    etfs = [e for e in (col.get("us_theme_etfs") or []) if e.get("metrics") and e.get("trend")]
    if not etfs:
        log.append("미국 테마: 수집 데이터 없음")
        return [], _us_prices
    q5 = pct_rank([e["metrics"]["chg_5d"] for e in etfs])
    q20 = pct_rank([e["metrics"]["chg_20d"] for e in etfs])
    for e, a, b in zip(etfs, q5, q20):
        ts = 50 * e["trend"]["above_ma50"] + 50 * e["trend"]["ma50_up"]
        e["score"] = round(0.4 * a + 0.4 * b + 0.2 * ts, 1)
    top = [e for e in sorted(etfs, key=lambda e: -e["score"]) if e["metrics"]["chg_20d"] > 0]
    hold = col.get("us_theme_holdings") or {}
    out = []
    for e in top:
        mem = [(t, n) for t, n, _w in (hold.get(e["etf"]) or [])]
        out.append({"theme_id": f"US:{e['etf']}", "market": "US", "name": e["theme"], "etf": e["etf"],
                    "score": e["score"], "members": mem,
                    "facts": {"etf_chg_5d": e["metrics"]["chg_5d"], "etf_chg_20d": e["metrics"]["chg_20d"],
                              **e["trend"]}})
    return out, _us_prices


def _us_prices(syms):
    res = prices.many(sorted(syms))
    # 해외 상장 종목이 같은 티커의 다른 회사로 잡히지 않게 미국 거래소·달러 표시만 남긴다
    for s, r in list(res.items()):
        if not isinstance(r, Exception) and (r[1].get("exch") not in US_EXCH or r[1].get("currency") != "USD"):
            res[s] = ValueError(f"미국 상장 아님 ({r[1].get('exch')}, {r[1].get('currency')})")
    return res


def pick_theme_stocks(ranked, fetch, chosen, log):
    """점수 순 테마에서 종목을 고른다. 조건을 통과한 종목이 없는 테마는 건너뛰고 다음 순위로 채운다."""
    themes, skipped = [], []
    for th in ranked:
        if len(themes) >= TOP_THEMES:
            break
        res = fetch({s for s, _ in th["members"]})
        th["stocks"] = []
        for s, (sym, name, info) in _pick(th["members"], th["market"], res, THEME_STATES, PER_THEME + 3):
            if len(th["stocks"]) >= PER_THEME:
                break
            if sym in chosen:  # 다른 테마에서 이미 선정: 테마만 덧붙이고 다음 종목
                chosen[sym]["themes"].append(th["theme_id"])
                continue
            chosen[sym] = _card(sym, name, th["market"], info, f"theme:{th['name']}",
                                themes=[th["theme_id"]], select_score=s)
            th["stocks"].append(sym)
        del th["members"]
        (themes if th["stocks"] else skipped).append(th)
    if skipped:
        log.append("조건 충족 종목이 없어 건너뛴 테마: " + ", ".join(f"{t['name']}({t['score']})" for t in skipped))
    return themes


# ---------- b. 거래대금 ----------

def pick_volume(rows, market, chosen, log):
    res = {}
    for x in rows or []:
        try:
            res[x["sym"]] = prices.history(x["sym"])
        except Exception as e:
            res[x["sym"]] = e
    ok = []
    for x in rows or []:
        info = _analyze(x["sym"], res)
        if not info:
            continue
        m, a = info[2], info[3]
        if m["chg_1d"] is None or m["chg_1d"] > MAX_CHG_1D or not _state_ok(a["state"], VOLUME_STATES):
            continue
        if m["chg_20d"] is None or m["value_ratio_20d"] is None:
            continue
        ok.append((x, info))
    if not ok:
        log.append(f"거래대금 {market}: 조건 충족 종목 없음")
        return []
    p1 = pct_rank([i[2]["value_ratio_20d"] for _, i in ok])
    p2 = pct_rank([i[2]["chg_20d"] for _, i in ok])
    scored = []
    for (x, info), a, b in zip(ok, p1, p2):
        s = 0.5 * a + 0.5 * b - (RSI_PENALTY[1] if info[3]["rsi"] > RSI_PENALTY[0] else 0)
        scored.append((round(s, 1), x, info))
    scored.sort(key=lambda t: -t[0])
    picked = []
    for s, x, info in scored:
        if len(picked) >= VOLUME_PICKS:
            break
        if x["sym"] in chosen:  # 테마 agent와 겹침: origin에 표시하고 다음 순위로 채움
            if "volume" not in chosen[x["sym"]]["origin"]:
                chosen[x["sym"]]["origin"].append("volume")
                chosen[x["sym"]]["volume_rank"] = x["rank"]
            continue
        chosen[x["sym"]] = _card(x["sym"], x["name"], market, info, "volume", themes=[],
                                 select_score=s, volume_rank=x["rank"],
                                 sector=x.get("sector") or x.get("market"))
        picked.append(x["sym"])
    return picked


# ---------- LLM 설명 ----------

THEME_ROLE = """선정 agent a(테마). 입력의 테마는 코드가 수익률·상승 종목 비율·거래대금 점수로 이미 선정했다.
각 테마가 최근 오르는 이유를 WebSearch로 찾고, 필요하면 WebFetch로 기사를 열어 날짜와 내용을 확인한 뒤 성격을 분류한다. 기준일 전 2주 이내 뉴스를 위주로 본다.
테마마다 WebSearch를 1회 이상 실행한다. 한국 테마는 한국어 테마명과 대표 종목명으로 검색한다.
입력 수치는 price_date 종가 기준이다(기준일 당일 장은 반영되지 않음). 30일보다 오래된 기사는 출처로 쓰지 않는다.
- driver: 상승 이유 1~2문장. 출처로 확인한 내용만 쓴다.
- nature: 구조적(실적·수주·정책처럼 수개월 이상 이어질 수 있는 재료) / 이벤트성(단일 뉴스·루머·일회성 행사) / 불명(확인 못함)
- durability: 높음 / 중간 / 낮음. 재료가 이어질 가능성에 대한 판단이다.
- catalysts: 앞으로 확인할 일정이나 재료 0~3개. 출처가 있는 것만 쓴다.
- summary: 선정된 테마 전체의 흐름 2문장 이내.
- 테마 순위를 바꾸거나 종목을 추가·삭제하지 않는다. 입력의 모든 theme_id에 대해 정확히 하나씩 만든다."""

THEME_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "themes": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "theme_id": {"type": "string"},
                "driver": {"type": "string"},
                "nature": {"type": "string", "enum": ["구조적", "이벤트성", "불명"]},
                "durability": {"type": "string", "enum": ["높음", "중간", "낮음"]},
                "catalysts": {"type": "array", "items": {"type": "string"}},
                "sources": prompts.SOURCES,
            },
            "required": ["theme_id", "driver", "nature", "durability", "catalysts", "sources"],
            "additionalProperties": False}},
    },
    "required": ["summary", "themes"],
    "additionalProperties": False,
}

VOLUME_ROLE = """선정 agent b(거래대금). 입력 종목은 거래대금 상위이면서 상승추세인 종목으로, 코드가 이미 선정했다.
종목마다 거래대금이 늘어난 이유를 WebSearch로 찾고, 필요하면 WebFetch로 기사를 열어 날짜와 내용을 확인한다. 기준일 전 2주 이내 뉴스·공시를 위주로 본다.
입력 수치(value_ratio_20d, chg_1d 등)는 price_date 종가 기준이다(기준일 당일 장은 반영되지 않음). 30일보다 오래된 기사는 출처로 쓰지 않는다.
- 종목마다 WebSearch를 1회 이상 실행한다. 한국 종목은 한국어 종목명과 '주가' 또는 '특징주'로, 미국 종목은 영문 종목명이나 티커와 'stock'으로 검색한다.
- surge_reason: 거래대금 증가 이유 1문장. 출처로 확인한 내용만 쓴다. 확인하지 못하면 "확인된 재료 없음"이라고 쓴다.
- category: 실적 / 공시 / 테마 / 수급 / 불명. 출처 없이 '수급 유입' 같은 추측을 쓰지 않는다. 이유를 모르면 불명.
- 종목을 추가·삭제하지 않는다. 입력의 모든 id에 대해 정확히 하나씩 만든다."""

VOLUME_SCHEMA = {
    "type": "object",
    "properties": {
        "stocks": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "surge_reason": {"type": "string"},
                "category": {"type": "string", "enum": ["실적", "공시", "테마", "수급", "불명"]},
                "sources": prompts.SOURCES,
            },
            "required": ["id", "surge_reason", "category", "sources"],
            "additionalProperties": False}},
    },
    "required": ["stocks"],
    "additionalProperties": False,
}


def _price_date(chosen):
    """입력 수치의 기준이 되는 가장 최근 종가 날짜."""
    return max((c["metrics"]["date"] for c in chosen.values()), default=None)


def _theme_payload(as_of, themes, chosen):
    out = []
    for t in themes:
        out.append({"theme_id": t["theme_id"], "market": t["market"], "name": t["name"], "etf": t.get("etf"),
                    "description": t.get("description"), "facts": t["facts"],
                    "stocks": [{"id": s, "name": chosen[s]["name"], "chg_20d": chosen[s]["metrics"]["chg_20d"]}
                               for s in t["stocks"]]})
    return {"as_of": as_of, "price_date": _price_date(chosen), "themes": out}


def _volume_payload(as_of, ids, chosen):
    out = []
    for s in ids:
        c = chosen[s]
        out.append({"id": s, "name": c["name"], "market": c["market"], "sector": c.get("sector"),
                    "volume_rank": c.get("volume_rank"), "value_ratio_20d": c["metrics"]["value_ratio_20d"],
                    "chg_1d": c["metrics"]["chg_1d"], "chg_20d": c["metrics"]["chg_20d"],
                    "trend_state": c["trend"]["state"]})
    return {"as_of": as_of, "price_date": _price_date(chosen), "stocks": out}


def explain(as_of, themes, volume_ids, chosen, log):
    jobs = {}
    # 시장별로 나눠 호출해 항목당 검색 여유를 늘린다 (sonnet 최대 4회, 모두 병렬)
    for mk in ("KR", "US"):
        th = [t for t in themes if t["market"] == mk]
        ids = [s for s in volume_ids if chosen[s]["market"] == mk]
        if th:
            jobs[f"theme_{mk}"] = (f"select_theme_{mk}", prompts.system(as_of, THEME_ROLE), THEME_SCHEMA,
                                   _theme_payload(as_of, th, chosen))
        if ids:
            jobs[f"volume_{mk}"] = (f"select_volume_{mk}", prompts.system(as_of, VOLUME_ROLE), VOLUME_SCHEMA,
                                    _volume_payload(as_of, ids, chosen))
    with ThreadPoolExecutor(max(1, len(jobs))) as ex:
        fut = {k: ex.submit(llm.call, a, MODEL, s, sc, p, log, tools=TOOLS, as_of=as_of)
               for k, (a, s, sc, p) in jobs.items()}
        res = {k: f.result() for k, f in fut.items()}
    meta = {k: m for k, (_, m) in res.items()}

    summary = {}
    theme_by = {t["theme_id"]: t for t in themes}
    for k, (out, _) in res.items():
        if not out:
            continue
        if k.startswith("theme_"):
            summary[k[6:]] = out.get("summary")
            for x in out.get("themes", []):
                t = theme_by.get(x["theme_id"])
                if not t:
                    continue
                x = {a: b for a, b in x.items() if a != "theme_id"}
                x["sources"] = prompts.clean_sources(x["sources"], as_of)
                if not x["sources"]:  # 출처 없는 설명은 확인되지 않은 것으로 처리
                    x.update(nature="불명", unverified=True)
                t["llm"] = x
        else:
            for x in out.get("stocks", []):
                if x["id"] not in volume_ids:
                    continue
                y = {a: b for a, b in x.items() if a != "id"}
                y["sources"] = prompts.clean_sources(y["sources"], as_of)
                if not y["sources"]:
                    y.update(category="불명", surge_reason="확인된 재료 없음", unverified=True)
                chosen[x["id"]]["volume_llm"] = y
    for t in themes:
        t.setdefault("llm", None)
    return summary, meta


# ---------- 실행 ----------

def load_collect(as_of):
    p = os.path.join(DATA, "collect", f"{as_of}.json")
    if not os.path.exists(p):
        from collect import run
        p, _ = run.collect()
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def select(as_of=None, use_llm=True):
    as_of = as_of or dt.date.today().isoformat()
    log, t0 = [], time.time()
    col = load_collect(as_of)
    chosen = {}

    kr, kr_fetch = kr_themes(col, log)
    us, us_fetch = us_themes(col, log)
    themes = pick_theme_stocks(kr, kr_fetch, chosen, log) + pick_theme_stocks(us, us_fetch, chosen, log)
    vol = {"KR": pick_volume(col.get("kr_universe"), "KR", chosen, log),
           "US": pick_volume(col.get("us_universe"), "US", chosen, log)}
    t_code = time.time() - t0

    summary, meta = (explain(as_of, themes, vol["KR"] + vol["US"], chosen, log) if use_llm else (None, {}))
    out = {"as_of": as_of, "generated": dt.datetime.now().isoformat(timespec="seconds"),
           "themes": themes, "theme_summary": summary, "volume": vol,
           "candidates": list(chosen.values()), "llm": meta, "errors": log,
           "elapsed_s": {"code": round(t_code, 1), "total": round(time.time() - t0, 1)}}
    d = os.path.join(DATA, "select")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, f"{as_of}.json")
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, default=str)
    os.replace(p + ".tmp", p)
    return p, out


if __name__ == "__main__":
    p, out = select(use_llm="--no-llm" not in sys.argv)
    print(p)
    for t in out["themes"]:
        l = t.get("llm") or {}
        print(f"[{t['theme_id']}] {t['name']} score {t['score']} {t['facts']} -> {t['stocks']}"
              f" | {l.get('nature')}/{l.get('durability')} {l.get('driver', '')[:80]}")
    for m, ids in out["volume"].items():
        print(f"volume {m}: {ids}")
    for c in out["candidates"]:
        v = c.get("volume_llm") or {}
        print(f"  {c['id']:10s} {c['name'][:16]:16s} {c['origin']} {c['trend']['state']} "
              f"RSI {c['trend']['rsi']:.0f} 20d {c['metrics']['chg_20d']} vr {c['metrics']['value_ratio_20d']}"
              + (f" | {v.get('category')}: {v.get('surge_reason', '')[:60]}" if v else ""))
    print(f"elapsed {out['elapsed_s']}, errors {len(out['errors'])}")
    for e in out["errors"]:
        print(" -", e)
