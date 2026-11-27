"""종목 일정: 실적 발표일·배당락일(stockanalysis statistics), 한국 공시(네이버).

Yahoo quoteSummary calendarEvents는 crumb 인증이 필요하고 요청 제한(429)이 잦아
stockanalysis로 대체했다. 표시되는 실적일은 '다음 예정일'이 아직 없으면 직전 발표일이다.
"""
import datetime as dt, json, os, re

import fundamentals

from . import kr_market
from .config import CACHE, EARNINGS_TTL_DAYS

_PATH = os.path.join(CACHE, "events.json")


def _date(s):
    try:
        return dt.datetime.strptime(s.strip(), "%b %d, %Y").date().isoformat()
    except ValueError:
        return None


def _fetch(sym):
    t = fundamentals._text(fundamentals._url(sym) + "statistics/")
    get = lambda label: (m := re.search(re.escape(label) + r"\|([^|]{1,30})\|", t)) and _date(m.group(1))
    return {"earnings": get("Earnings Date"), "ex_dividend": get("Ex-Dividend Date")}


def _load():
    try:
        with open(_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def schedule(syms, log=None):
    """{sym: {"earnings": "YYYY-MM-DD"|None, "ex_dividend": ...} | None}. 3일 캐시."""
    cache, today, changed, fails = _load(), dt.date.today(), False, []
    out = {}
    for s in syms:
        c = cache.get(s)
        if not c or (today - dt.date.fromisoformat(c["fetched"])).days >= EARNINGS_TTL_DAYS:
            try:
                cache[s] = {"fetched": today.isoformat(), **_fetch(s)}
                changed = True
            except Exception as e:
                fails.append(f"{s}({e})")
        c = cache.get(s)
        out[s] = {"earnings": c["earnings"], "ex_dividend": c["ex_dividend"]} if c else None
    if changed:
        os.makedirs(CACHE, exist_ok=True)
        with open(_PATH, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=1)
    if log is not None and fails:
        log.append("일정 조회 실패: " + ", ".join(fails))
    return out


def days_until(date_iso, as_of=None):
    if not date_iso:
        return None
    return (dt.date.fromisoformat(date_iso) - (as_of or dt.date.today())).days


def for_symbol(sym, as_of=None, log=None):
    """뉴스 agent 입력용 사실 데이터: 일정 + (한국 종목이면) 최근 14일 공시."""
    out = {"schedule": schedule([sym], log)[sym]}
    if out["schedule"]:
        out["earnings_in_days"] = days_until(out["schedule"]["earnings"], as_of)
    if sym.endswith((".KS", ".KQ")):
        try:
            out["disclosures"] = kr_market.disclosures(sym, as_of=as_of)
        except Exception as e:
            out["disclosures"] = None
            if log is not None:
                log.append(f"{sym} 공시 조회 실패 ({e})")
    return out
