"""한국 시장: 네이버 테마, 거래대금 상위 모집단, 공시."""
import datetime as dt, json, os

from . import http
from .config import DATA, UNIVERSE_TOP
from .prices import kr_symbol

API = "https://m.stock.naver.com/api"


def _int(v):
    try:
        return int(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _float(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _stock(x):
    ex = (x.get("stockExchangeType") or {}).get("name") or ("KOSDAQ" if x.get("sosok") == "1" else "KOSPI")
    return {
        "code": x["itemCode"], "name": x["stockName"], "market": ex,
        "sym": kr_symbol(x["itemCode"], ex), "type": x.get("stockEndType"),
        "close": _float(x.get("closePriceRaw") or x.get("closePrice")),
        "chg_1d": _float(x.get("fluctuationsRatio")),
        "value": _int(x.get("accumulatedTradingValueRaw")),
        "mcap": _int(x.get("marketValueRaw")),
    }


def themes():
    """전체 테마 (약 265개). 07:00 실행 시점에는 전 거래일 마감 기준."""
    out, page = [], 1
    while True:
        d = http.get_json(f"{API}/stocks/theme?page={page}&pageSize=100")
        for g in d["groups"]:
            out.append({"no": g["no"], "name": g["name"], "count": g["totalCount"],
                        "chg_1d": _float(g["changeRate"]), "rise": g["riseCount"],
                        "fall": g["fallCount"], "steady": g["steadyCount"]})
        if not d["groups"] or len(out) >= d["totalCount"]:
            return out
        page += 1


def save_theme_snapshot(rows, date=None):
    """테마 등락률 이력(설계 10.2). 20일 이상 쌓이면 수익률 계산에 쓴다."""
    d = os.path.join(DATA, "themes_kr")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, f"{date or dt.date.today().isoformat()}.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False)
    return p


def theme_members(no):
    """-> {"description": str, "stocks": [...]}. 모든 페이지를 받는다."""
    stocks, page, desc = [], 1, None
    while True:
        d = http.get_json(f"{API}/stocks/theme/{no}?page={page}&pageSize=100")
        desc = desc or d.get("themeDescription")
        stocks += [_stock(x) for x in d["stocks"]]
        if not d["stocks"] or len(stocks) >= (d.get("totalCount") or 0):
            return {"description": desc, "stocks": stocks}
        page += 1


def is_common_stock(s):
    """ETF·ETN, 스팩, 우선주(코드 끝자리가 0이 아님) 제외."""
    return s["type"] == "stock" and s["code"].endswith("0") and "스팩" not in s["name"]


def value_universe(n=UNIVERSE_TOP):
    """코스피·코스닥 합산 거래대금 상위 n (보통주만).

    네이버에 거래대금 순 목록 API가 없어, 거래량 상위 100과 시가총액 상위 300을
    시장별로 합친 뒤 거래대금으로 정렬한다.
    """
    pool = {}
    for m in ("KOSPI", "KOSDAQ"):
        urls = [f"{API}/stocks/quantTop/{m}?page=1&pageSize=100"]
        urls += [f"{API}/stocks/marketValue/{m}?page={p}&pageSize=100" for p in (1, 2, 3)]
        for u in urls:
            for x in http.get_json(u)["stocks"]:
                s = _stock(x)
                if is_common_stock(s) and s["value"]:
                    pool[s["code"]] = s
    rows = sorted(pool.values(), key=lambda s: -s["value"])[:n]
    for i, s in enumerate(rows, 1):
        s["rank"] = i
    return rows


def disclosures(code, days=14, as_of=None):
    """최근 days일 공시 [{date, title}] (네이버, KOSCOM 공시 제목)."""
    as_of = as_of or dt.date.today()
    since = as_of - dt.timedelta(days=days)
    out = []
    for x in http.get_json(f"{API}/stock/{code[:6]}/disclosure?pageSize=30"):
        d = dt.date.fromisoformat(x["datetime"][:10])
        if since <= d <= as_of:
            # 공시별 상세 URL 형식은 확인하지 못해, API가 주는 종목 페이지(endUrl 형식)를 출처로 쓴다
            out.append({"date": d.isoformat(), "title": x["title"], "id": x["disclosureId"],
                        "url": f"https://m.stock.naver.com/domestic/stock/{code[:6]}"})
    return out
