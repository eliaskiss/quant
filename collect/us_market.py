"""미국 시장: 테마 ETF 구성종목, 거래대금 상위 모집단."""
import datetime as dt, json, os, re

import turn

from . import http
from .config import CACHE, ETF_HOLDINGS_TTL_DAYS, UNIVERSE_TOP

_DIR = os.path.join(CACHE, "etf_holdings")


def etf_holdings(etf, url=None):
    """stockanalysis 상위 25개 [(ticker, name, weight%)]. 7일 캐시, 실패 시 오래된 캐시.

    url: 미국 ETF가 아닌 경우(예: 한국 ETF /quote/krx/229200/holdings/) 직접 지정.
    """
    p = os.path.join(_DIR, f"{etf}.json")
    old = None
    try:
        with open(p, encoding="utf-8") as f:
            old = json.load(f)
        if (dt.date.today() - dt.date.fromisoformat(old["fetched"])).days < ETF_HOLDINGS_TTL_DAYS:
            return old["rows"]
    except (OSError, ValueError, KeyError):
        pass
    try:
        html = http.get_text(url or f"https://stockanalysis.com/etf/{etf.lower()}/holdings/")
        os.makedirs(_DIR, exist_ok=True)
        tmp = p + ".html.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(html)
        try:
            rows = turn.parse_sa(tmp, 25)
        finally:
            os.remove(tmp)
        if not rows:
            raise ValueError("no holdings rows")
    except Exception:
        if old:
            return old["rows"]
        raise
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"fetched": dt.date.today().isoformat(), "rows": rows}, f, ensure_ascii=False)
    return rows


# 보통주가 아닌 것: 워런트, 유닛, 권리, 우선주, 스팩
_NOT_COMMON = re.compile(r"\b(Warrants?|Units?|Rights?|Preferred|Depositary Shares? Representing|Acquisition Corp)\b", re.I)


def value_universe(n=UNIVERSE_TOP):
    """Nasdaq 스크리너(미국 상장 전 종목, ETF 제외) 기준 거래대금(종가×거래량) 상위 n.

    07:00 KST 실행 시점에는 직전 미국 정규장 기준이다.
    """
    d = http.get_json("https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=10000&download=true",
                      headers={"Accept": "application/json"}, timeout=60)["data"]
    rows = []
    for x in d["rows"]:
        sym = x["symbol"].strip()
        if not re.fullmatch(r"[A-Z]{1,5}(/[A-Z])?", sym) or _NOT_COMMON.search(x["name"]):
            continue
        try:
            px = float(x["lastsale"].replace("$", "").replace(",", ""))
            vol = float(x["volume"] or 0)
        except ValueError:
            continue
        rows.append({"sym": sym.replace("/", "-"), "name": x["name"], "close": px,
                     "chg_1d": float(x["pctchange"].rstrip("%")) if x["pctchange"] not in ("", "--") else None,
                     "value": px * vol, "mcap": float(x["marketCap"] or 0),
                     "sector": x.get("sector") or None, "industry": x.get("industry") or None})
    rows.sort(key=lambda r: -r["value"])
    rows = rows[:n]
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows
