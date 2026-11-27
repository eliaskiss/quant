"""4단계: 리스크·검증 agent, 판정 규칙, 조정자. 실행: python3 -m agents.decide [--no-llm] [SYM ...]

설계 6.3·7·8장.
  리스크: R1·R2는 코드가 판정, R3·R4는 LLM(opus)이 판정하되 코드가 전제 조건을 확인
  판정: 코드 규칙 (종목: 매수/관망/제외, ETF: 확대/유지/축소)
  조정자(opus): 판정을 바꾸지 않고 서술만. decision_echo가 규칙 판정과 다르면 서술 폐기
입력: daily_report/data/analyze/YYYY-MM-DD.json (+ select 결과의 테마 성격)
출력: daily_report/data/decide/YYYY-MM-DD.json (심볼 지정 시 decide/stock/)
"""
import datetime as dt, json, os, sys, time

from collect.config import DATA

from . import analyze as an, llm, prompts

OPUS = "opus"
R2_MARGIN = 0.02  # 종가가 손절가 +2% 이내면 무효화 임박


# ---------- 리스크 (코드: R1·R2) ----------

def _stop(c):
    """기술 agent가 고른 시나리오의 손절가. 대기(wait)면 돌파 시나리오 손절가."""
    sc = ((c["analysis"].get("technical") or {}).get("scenario")) or "breakout"
    lv = c["levels"].get("pullback" if sc == "pullback" else "breakout") or {}
    return lv.get("stop"), sc


def code_risk(c, theme_nature):
    # R1의 과열은 코드 정의(RSI 75 초과, base flags)만, 고평가는 재무 agent 판단만 쓴다.
    # 다른 agent가 서술 중에 붙인 플래그(예: 뉴스의 overheated)는 R1에 섞지 않는다.
    fund = c["analysis"].get("fundamental") or {}
    high_val = "high_valuation" in (fund.get("flags") or []) or fund.get("valuation") == "고평가"
    natures = [theme_nature.get(t) for t in c.get("themes", [])]
    r1 = "이벤트성" in natures and "overheated" in c["base"]["flags"] and high_val
    stop, sc = _stop(c)
    close = c["price"]["close"]
    r2 = bool(stop) and stop < close <= stop * (1 + R2_MARGIN)
    return {"R1": r1, "R2": r2, "stop": stop, "scenario": sc}


def r3_prereq(c):
    """R3 전제: 뉴스에 미해소 이벤트 위험(event_risk)이 있고 7일 이내 실적 발표."""
    n = c["analysis"].get("news") or {}
    d = (c.get("events") or {}).get("earnings_in_days")
    return "event_risk" in (n.get("flags") or []) and d is not None and 0 <= d <= 7


# ---------- 판정 규칙 (설계 7장) ----------

def _v(c, k):
    a = c["analysis"].get(k)
    return a.get("verdict") if a else None


def decide_one(c, risk_neg):
    """-> (판정, 근거 목록). 근거는 어떤 규칙이 적용됐는지."""
    tech, news = _v(c, "technical"), _v(c, "news")
    if c["kind"] == "etf":
        if tech == "negative" or risk_neg:
            return "축소", [x for x, ok in (("기술 negative", tech == "negative"), ("리스크 negative", risk_neg)) if ok]
        if tech == "positive" and news != "negative":
            return "확대", ["기술 positive", "뉴스 negative 아님", "리스크 negative 아님"]
        return "유지", ["확대·축소 조건에 해당하지 않음" + (" (기술 N/A)" if tech is None else "")]

    grade = (c.get("fund") or {}).get("grade")
    fund = _v(c, "fundamental")
    why = [x for x, ok in (("재무 D등급", grade == "D"), ("기술 negative", tech == "negative"),
                           ("리스크 negative", risk_neg)) if ok]
    if why:
        return "제외", why
    if tech is None or fund is None:  # 설계 8장: 기술·재무 중 하나라도 N/A면 관망
        return "관망", ["기술 또는 재무 분석 N/A"]
    if tech == "positive" and fund == "positive" and news != "negative":
        return "매수", ["기술 positive", f"재무 positive({grade})", "뉴스 negative 아님", "리스크 negative 아님"]
    miss = [x for x, ok in (("기술 positive 아님", tech != "positive"), ("재무 positive 아님", fund != "positive"),
                            ("뉴스 negative", news == "negative")) if ok]
    return "관망", miss


# ---------- LLM 역할·스키마 ----------

RISK_ROLE = """리스크·검증 agent. 다른 agent(기술·재무·뉴스·포트폴리오)의 결론에 반론을 제기하고 무효화 조건을 제시한다. 도구는 쓰지 않는다.
반론은 모든 항목에 대해 쓰되, 입력에 근거한 것만 쓴다. "시장 변동성" 같은 막연한 반론은 쓰지 않는다.
R1(이벤트성 테마 + 과열 + 고평가)과 R2(종가가 손절가 +2% 이내)는 코드가 이미 판정해 code_risk에 넣었다.
당신은 다음 두 가지만 판단한다.
  R3: 아직 해소되지 않은 이벤트 위험(event_risk)이 있고 7일 이내 실적 발표가 겹친다. r3_prereq가 false면 r3는 반드시 false.
  R4: 다른 agent들의 결론이 서로 모순되는데 입력 데이터로 설명되지 않는다 (예: 기술 positive인데 뉴스에 출처 있는 중대 악재).
r3 또는 r4가 true이면 r34_reason에 입력 근거를 쓴다. 둘 다 false면 빈 문자열.
- counterpoints: 최대 3개, 각 80자 이내
- invalidation: 이 종목 판단이 틀렸음을 알려줄 조건 1개 (입력 필드 이름 사용, 예: "종가 < levels.breakout.stop")
- worst_case: 가장 나쁜 시나리오 1문장
- 새 숫자를 만들지 않는다."""

RISK_SCHEMA = an._list_schema("items", {
    "type": "object",
    "properties": {
        "id": {"type": "string"},
        "counterpoints": {"type": "array", "items": {"type": "string"}},
        "invalidation": {"type": "string"}, "worst_case": {"type": "string"},
        "r3": {"type": "boolean"}, "r4": {"type": "boolean"}, "r34_reason": {"type": "string"},
        "confidence": {"type": "string", "enum": ["high", "mid", "low"]},
    },
    "required": ["id", "counterpoints", "invalidation", "worst_case", "r3", "r4", "r34_reason", "confidence"],
    "additionalProperties": False})

COORD_ROLE = """조정자. 코드 규칙이 정한 최종 판정(decision)을 받아 근거와 확인할 점을 서술한다. 도구는 쓰지 않는다.
- 판정을 바꾸거나 반박하지 않는다. decision_echo에는 입력의 decision을 그대로 쓴다.
- summary: 3문장 이내. 판정 근거(rule_reasons와 각 agent 결론), 진입·손절 시나리오(levels의 값만 인용)를 담는다.
  판정이 매수가 아니면 무엇이 바뀌어야 판정이 달라지는지 쓴다.
- checkpoints: 앞으로 확인할 점 최대 3개 (일정, 무효화 조건, 지표 수준)
- 입력에 없는 숫자를 쓰지 않는다. 매수·매도를 권유하는 표현을 쓰지 않는다.
- market_summary: 전체 판정 결과와 시장 상황(고정 ETF 판정, 공포지수)을 2문장 이내로 정리한다."""

COORD_SCHEMA = an._list_schema("items", {
    "type": "object",
    "properties": {
        "id": {"type": "string"}, "decision_echo": {"type": "string"},
        "summary": {"type": "string"}, "checkpoints": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["id", "decision_echo", "summary", "checkpoints"], "additionalProperties": False},
    {"market_summary": {"type": "string"}})


def _brief(a, keys):
    return None if not a else {k: a.get(k) for k in keys if a.get(k) not in (None, [], "")}


def _risk_in(c, cr):
    an_ = c["analysis"]
    return {"id": c["id"], "name": c["name"], "kind": c["kind"], "themes": c.get("themes"),
            "price": c["price"], "trend": {k: c["trend"][k] for k in ("state", "rsi", "gap_from_conf",
                                                                       "above_ma50_pct", "dist_52w_high")},
            "levels": c["levels"], "fund_grade": (c.get("fund") or {}).get("grade"),
            "events": {k: v for k, v in (c.get("events") or {}).items() if k != "disclosures"},
            "technical": _brief(an_["technical"], ("verdict", "scenario", "reasons", "flags", "invalidation")),
            "fundamental": _brief(an_["fundamental"], ("verdict", "valuation", "reasons", "flags")),
            "news": _brief(an_["news"], ("verdict", "reasons", "flags", "key_risk", "events")),
            "portfolio": _brief(an_["portfolio"], ("verdict", "stance", "diversification", "overlap_note")),
            "code_risk": {"R1": cr["R1"], "R2": cr["R2"], "stop": cr["stop"], "scenario": cr["scenario"]},
            "r3_prereq": r3_prereq(c)}


def _coord_in(c, d):
    an_ = c["analysis"]
    return {"id": c["id"], "name": c["name"], "kind": c["kind"], "decision": d["decision"],
            "rule_reasons": d["rule_reasons"], "price": c["price"], "levels": c["levels"],
            "technical": _brief(an_["technical"], ("verdict", "scenario", "reasons", "invalidation")),
            "fundamental": _brief(an_["fundamental"], ("verdict", "valuation", "reasons")),
            "news": _brief(an_["news"], ("verdict", "reasons", "key_risk")),
            "portfolio": _brief(an_["portfolio"], ("verdict", "stance", "overlap_note", "reasons")),
            "risk": _brief(d["risk"], ("verdict", "triggers", "counterpoints", "invalidation"))}


# ---------- 실행 ----------

def _paths(as_of, syms):
    if syms:
        name = f"{'_'.join(s.replace('.', '-') for s in syms)}_{as_of}.json"
        return os.path.join(DATA, "analyze", "stock", name), os.path.join(DATA, "decide", "stock", name)
    return os.path.join(DATA, "analyze", f"{as_of}.json"), os.path.join(DATA, "decide", f"{as_of}.json")


def _theme_nature(as_of):
    p = os.path.join(DATA, "select", f"{as_of}.json")
    try:
        with open(p, encoding="utf-8") as f:
            sel = json.load(f)
    except OSError:
        return {}
    return {t["name"]: (t.get("llm") or {}).get("nature") for t in sel.get("themes", [])}


def decide(as_of=None, syms=None, use_llm=True):
    as_of = as_of or dt.date.today().isoformat()
    log, t0 = [], time.time()
    src, dst = _paths(as_of, syms)
    if not os.path.exists(src):
        an.analyze(as_of, syms, use_llm)
    with open(src, encoding="utf-8") as f:
        A = json.load(f)
    cards = {c["id"]: c for c in A["cards"]}
    nature = _theme_nature(as_of)
    sysm = lambda role: prompts.system(as_of, role)

    # 1) 리스크: 코드 R1·R2 + LLM R3·R4
    crisk = {i: code_risk(c, nature) for i, c in cards.items()}
    rout, rmeta = (llm.call("decide_risk", OPUS, sysm(RISK_ROLE), RISK_SCHEMA,
                            {"as_of": as_of, "items": [_risk_in(c, crisk[i]) for i, c in cards.items()]},
                            log, as_of=as_of) if use_llm and cards else (None, {}))
    rl = {x["id"]: x for x in (rout or {}).get("items", []) if x["id"] in cards}
    decisions = {}
    for i, c in cards.items():
        x, cr = rl.get(i), crisk[i]
        r3 = bool(x and x["r3"] and r3_prereq(c))
        if x and x["r3"] and not r3:
            log.append(f"risk {i}: R3 전제 조건(event_risk + 7일 내 실적) 불충족 → R3 무시")
        r4 = bool(x and x["r4"] and x["r34_reason"].strip())
        trig = [k for k, ok in (("R1", cr["R1"]), ("R2", cr["R2"]), ("R3", r3), ("R4", r4)) if ok]
        risk = {"verdict": "negative" if trig else "neutral", "triggers": trig, "stop": cr["stop"],
                "scenario": cr["scenario"], "llm": x is not None}
        if x:
            risk.update(counterpoints=x["counterpoints"][:3], invalidation=x["invalidation"],
                        worst_case=x["worst_case"], r34_reason=x["r34_reason"], confidence=x["confidence"])
        dec, why = decide_one(c, bool(trig))
        decisions[i] = {"id": i, "name": c["name"], "kind": c["kind"], "market": c["market"],
                        "decision": dec, "rule_reasons": why, "risk": risk}

    # 2) 조정자: 서술만
    market = {"fixed_etfs": {i: d["decision"] for i, d in decisions.items() if d["kind"] == "etf"}}
    cp = os.path.join(DATA, "collect", f"{as_of}.json")
    if os.path.exists(cp):
        with open(cp, encoding="utf-8") as f:
            s = json.load(f).get("sentiment") or {}
        market["sentiment"] = {k: v and {"score": v.get("score", v.get("value")), "rating": v.get("rating")}
                               for k, v in s.items()}
    cout, cmeta = (llm.call("decide_coordinator", OPUS, sysm(COORD_ROLE), COORD_SCHEMA,
                            {"as_of": as_of, "market": market,
                             "items": [_coord_in(cards[i], d) for i, d in decisions.items()]},
                            log, as_of=as_of) if use_llm and cards else (None, {}))
    for x in (cout or {}).get("items", []):
        d = decisions.get(x["id"])
        if not d:
            continue
        if x["decision_echo"].strip() != d["decision"]:
            log.append(f"coordinator {x['id']}: decision_echo '{x['decision_echo']}' ≠ 규칙 판정 '{d['decision']}' → 서술 폐기")
            continue
        d["coordinator"] = {"summary": x["summary"], "checkpoints": x["checkpoints"][:3]}

    counts = {}
    for d in decisions.values():
        counts[d["decision"]] = counts.get(d["decision"], 0) + 1
    out = {"as_of": as_of, "generated": dt.datetime.now().isoformat(timespec="seconds"), "counts": counts,
           "decisions": list(decisions.values()), "market_summary": (cout or {}).get("market_summary"),
           "llm": {"risk": rmeta, "coordinator": cmeta}, "errors": log,
           "elapsed_s": round(time.time() - t0, 1)}
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst + ".tmp", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, default=str)
    os.replace(dst + ".tmp", dst)
    return dst, out


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    p, out = decide(syms=args or None, use_llm="--no-llm" not in sys.argv)
    print(p)
    print("counts", out["counts"])
    for d in out["decisions"]:
        r = d["risk"]
        print(f"{d['id']:10s} {d['name'][:14]:14s} {d['decision']:3s} {d['rule_reasons']} risk {r['verdict']} {r['triggers']}"
              + (f"\n    └ {d['coordinator']['summary'][:150]}" if d.get("coordinator") else ""))
    print("market:", out["market_summary"])
    print(f"elapsed {out['elapsed_s']}s, errors {len(out['errors'])}")
    for e in out["errors"]:
        print(" -", e)
