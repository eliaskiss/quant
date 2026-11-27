"""6단계: 단일 종목 분석 (/stock). 실행: python3 -m agents.stock <종목명|코드> [--no-llm]

1) 종목 검색: 고정 ETF 이름 → 네이버 자동완성(한국·미국 종목, 한글·영문명·티커) 순
2) 3단계 분석(analyze) → 4단계 판정(decide)을 그 종목 하나로 실행 (LLM 6회: opus 5, sonnet 1)
3) daily_report/stock/{심볼}_{날짜}.html 저장 (뷰어 '종목 리포트' 목록에 표시)
같은 날 같은 종목을 다시 실행하면 입력이 같은 LLM 호출은 저장된 결과를 재사용한다.
"""
import datetime as dt, json, os, re, sys, time, urllib.parse

from collect import http, prices
from collect.config import BASE, FIXED_ETFS

from . import analyze, decide, report

OUT = os.path.join(BASE, "daily_report", "stock")
US_EXCH = {"NASDAQ", "NYSE", "AMEX", "NYSE ARCA", "NYSEARCA", "BATS", "NYSEAMERICAN"}


class NotFound(LookupError):
    pass


def _naver_kind(code):
    try:
        d = http.get_json(f"https://m.stock.naver.com/api/stock/{code}/basic")
        return "etf" if d.get("stockEndType") in ("etf", "etn") else "stock"
    except Exception:
        return "stock"


def resolve(query):
    """-> {"sym", "name", "kind", "market"}. 못 찾으면 NotFound(후보 포함)."""
    q = query.strip()
    if not q:
        raise NotFound("종목명이나 코드를 입력하세요.")
    for name, sym in FIXED_ETFS:
        if q.replace(" ", "").upper() in (name.replace(" ", "").upper(), sym.upper(), sym[:6]):
            return {"sym": sym, "name": name, "kind": "etf", "market": analyze._market(sym)}
    items = http.get_json("https://ac.stock.naver.com/ac?q=" + urllib.parse.quote(q)
                          + "&target=stock").get("items", [])
    items = [x for x in items if x.get("nationCode") in ("KOR", "USA")]
    if not items:
        raise NotFound(f"'{q}'에 해당하는 한국·미국 종목을 찾지 못했습니다.")
    qn = q.upper().replace(" ", "")
    exact = [x for x in items if qn in (str(x.get("code", "")).upper(), str(x.get("name", "")).upper().replace(" ", ""))]
    x = (exact or items)[0]
    if not exact and len(items) > 1:
        # 정확히 일치하는 종목이 없으면 첫 후보를 쓰되, 다른 후보도 알려준다
        others = ", ".join(f"{i['name']}({i['code']})" for i in items[1:4])
    else:
        others = ""
    if x["nationCode"] == "KOR":
        sym = prices.kr_symbol(x["code"], x.get("typeCode"))
        out = {"sym": sym, "name": x["name"], "kind": _naver_kind(x["code"]), "market": "KR"}
    else:
        sym = x["code"].replace(".", "-")
        rows, meta = prices.history(sym)  # 미국 상장 확인 + ETF 여부
        out = {"sym": sym, "name": x["name"], "kind": "etf" if meta.get("type") == "ETF" else "stock", "market": "US"}
    if others:
        out["others"] = others
    return out


def page_name(sym, as_of):
    return f"{re.sub(r'[^A-Za-z0-9-]', '-', sym)}_{as_of}"


def run(query, as_of=None, use_llm=True):
    as_of = as_of or dt.date.today().isoformat()
    t0 = time.time()
    it = resolve(query)
    log = [f"검색: '{query}' → {it['name']} ({it['sym']}, {it['kind']})"
           + (f" · 다른 후보: {it['others']}" if it.get("others") else "")]
    ap, A = analyze.analyze(as_of, items=[{k: it[k] for k in ("sym", "name", "kind")}], use_llm=use_llm)
    if not A["cards"]:
        raise RuntimeError("분석에 필요한 가격 데이터를 받지 못했습니다: " + "; ".join(A["errors"][:3]))
    dp, D = decide.decide(as_of, [it["sym"]], use_llm)
    log += A["errors"] + D["errors"]
    import daily_report as dr  # 리포트 공용 스타일·헬퍼
    html_ = report.stock_page(as_of, A, D, log, dr)
    os.makedirs(OUT, exist_ok=True)
    name = page_name(it["sym"], as_of)
    path = os.path.join(OUT, name + ".html")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(html_)
    os.replace(path + ".tmp", path)
    d = D["decisions"][0]
    c = A["cards"][0]
    summary = {"sym": it["sym"], "name": it["name"], "kind": it["kind"], "decision": d["decision"],
               "rule_reasons": d["rule_reasons"], "state": c["trend"]["state"], "close": c["price"]["close"],
               "price_date": c["price"]["date"],
               "verdicts": {k: (v or {}).get("verdict") for k, v in c["analysis"].items()},
               "risk": d["risk"]["verdict"], "risk_triggers": d["risk"]["triggers"],
               "coordinator": (d.get("coordinator") or {}).get("summary"),
               "checkpoints": (d.get("coordinator") or {}).get("checkpoints"),
               "others": it.get("others"), "page": path, "viewer": f"/?s={name}",
               "elapsed_s": round(time.time() - t0, 1)}
    return summary


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    try:
        s = run(" ".join(args), use_llm="--no-llm" not in sys.argv)
    except NotFound as e:
        print(f"NOT_FOUND: {e}")
        sys.exit(2)
    print(json.dumps(s, ensure_ascii=False, indent=1))
