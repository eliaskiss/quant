"""일봉 시계열과 가격 지표.

- 한국 종목(.KS/.KQ)과 네이버 지수(KPI200 등)는 네이버 fchart, 나머지는 Yahoo(query1 실패 시 query2).
- 하루 단위 디스크 캐시(cache/prices/). 같은 날 다시 부르면 네트워크를 쓰지 않는다.
- 장중에 부르면 마지막 행은 당일 진행 중인 값이다.
"""
import datetime as dt, json, os, re
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor

from . import http
from .config import CACHE, HISTORY_DAYS

NAVER_INDEX = {"KPI200", "KOSPI", "KOSDAQ"}
_DIR = os.path.join(CACHE, "prices")


def is_kr(sym):
    return sym.endswith((".KS", ".KQ")) or sym in NAVER_INDEX


def kr_symbol(code, market):
    """6자리 코드 + 시장(KOSPI/KOSDAQ 또는 KS/KQ) -> Yahoo 형식 심볼."""
    return f"{code}.{'KQ' if market in ('KOSDAQ', 'KQ', '1') else 'KS'}"


def _naver(sym, days):
    code = sym if sym in NAVER_INDEX else sym[:6]
    s = http.get_text(f"https://fchart.stock.naver.com/sise.nhn?symbol={code}&timeframe=day"
                      f"&count={days}&requestType=0", encoding="euc-kr")
    rows = []
    for d, _o, _h, _l, c, v in re.findall(r'data="(\d{8})\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|([^"]*)"', s):
        if c and float(c) > 0:
            rows.append([f"{d[:4]}-{d[4:6]}-{d[6:]}", float(c), float(v or 0)])
    if not rows:
        raise ValueError("naver: no rows")
    return rows, {"exch": "KRX"}


def _yahoo(sym, days):
    p1 = int((dt.datetime.now() - dt.timedelta(days=int(days * 1.5) + 10)).timestamp())
    p2 = int((dt.datetime.now() + dt.timedelta(days=1)).timestamp())
    q = f"/v8/finance/chart/{sym}?period1={p1}&period2={p2}&interval=1d"
    err = None
    for host in ("query1", "query2"):
        try:
            r = http.get_json(f"https://{host}.finance.yahoo.com{q}", retries=1)["chart"]["result"][0]
            break
        except Exception as e:
            err = e
    else:
        raise err
    qt = r["indicators"]["quote"][0]
    rows = [[dt.date.fromtimestamp(t).isoformat(), float(c), float(v or 0)]
            for t, c, v in zip(r["timestamp"], qt["close"], qt["volume"]) if c]
    if not rows:
        raise ValueError("yahoo: no rows")
    m = r["meta"]
    return rows, {"exch": m.get("exchangeName"), "currency": m.get("currency"), "type": m.get("instrumentType"),
                  "name": m.get("longName") or m.get("shortName")}


def _path(sym):
    return os.path.join(_DIR, re.sub(r"[^A-Za-z0-9._-]", "_", sym) + ".json")


def _session_open(sym):
    """지금 그 시장 정규장이 진행 중이면 (당일 날짜) 반환. 아니면 None."""
    if is_kr(sym):
        now = dt.datetime.now(ZoneInfo("Asia/Seoul"))
        start, end = dt.time(9, 0), dt.time(15, 40)  # 마감 후 종가 확정까지 여유
    elif sym.endswith("=X") or sym.startswith("^"):
        return None  # 환율·지수는 정규장 개념 없이 그대로 쓴다
    else:
        now = dt.datetime.now(ZoneInfo("America/New_York"))
        start, end = dt.time(9, 30), dt.time(16, 10)
    return now.date() if now.weekday() < 5 and start <= now.time() < end else None


def _rows(raw, sym, days, live):
    rows = [(dt.date.fromisoformat(d), x, v) for d, x, v in raw]
    if not live and rows and rows[-1][0] == _session_open(sym):
        rows = rows[:-1]  # 진행 중인 당일 봉 제외
    return rows[-days:]


def history(sym, days=HISTORY_DAYS, live=False):
    """-> (rows, meta). rows = [(date, close, volume), ...] 오래된 순.

    live=False(기본)면 장중에 부를 때 진행 중인 당일 봉을 빼고 확정된 봉만 돌려준다.
    """
    today = dt.date.today().isoformat()
    p = _path(sym)
    try:
        with open(p, encoding="utf-8") as f:
            c = json.load(f)
        # 장중에 받은 캐시는 당일 봉이 미완성이다. 장이 끝났거나 live 요청이면 다시 받는다
        fresh = not c.get("in_session") or (not live and _session_open(sym) is not None)
        if c["fetched"] == today and c["days"] >= days and fresh:
            return _rows(c["rows"], sym, days, live), c["meta"]
    except (OSError, ValueError, KeyError):
        pass
    rows, meta = (_naver if is_kr(sym) else _yahoo)(sym, days)
    os.makedirs(_DIR, exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"fetched": today, "days": days, "in_session": _session_open(sym) is not None,
                   "meta": meta, "rows": rows}, f)
    os.replace(tmp, p)
    return _rows(rows, sym, days, live), meta


def _pct(a, b):
    return round((a / b - 1) * 100, 2) if b else None


def metrics(rows):
    """가격·거래대금 지표. 거래대금은 종가 × 거래량 근사값."""
    c = [r[1] for r in rows]
    val = [r[1] * r[2] for r in rows]
    n = len(c)
    prev20 = val[-21:-1]
    avg20 = sum(prev20) / len(prev20) if prev20 else None
    return {
        "date": rows[-1][0].isoformat(),
        "close": c[-1],
        "chg_1d": _pct(c[-1], c[-2]) if n > 1 else None,
        "chg_5d": _pct(c[-1], c[-6]) if n > 5 else None,
        "chg_20d": _pct(c[-1], c[-21]) if n > 20 else None,
        "value": val[-1],
        "value_avg20": avg20,
        "value_ratio_20d": round(val[-1] / avg20, 2) if avg20 else None,
        "days": n,
    }


def many(syms, workers=6, days=HISTORY_DAYS):
    """{sym: (rows, meta) | Exception}. 호스트별 간격은 http 계층이 지킨다."""
    def one(s):
        try:
            return s, history(s, days)
        except Exception as e:
            return s, e
    with ThreadPoolExecutor(workers) as ex:
        return dict(ex.map(one, syms))
