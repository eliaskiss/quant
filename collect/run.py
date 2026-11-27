"""1단계 데이터 수집 실행: python3 -m collect.run

결과: daily_report/data/collect/YYYY-MM-DD.json (2단계 선정 agent의 입력).
섹션마다 실패해도 나머지는 계속 수집하고, 실패 내용은 errors에 남긴다.
"""
import datetime as dt, json, os, sys, time

from . import kr_market, prices, sentiment, us_market
from .config import DATA, FIXED_ETFS, US_THEME_ETFS


def _with_metrics(items, log, label):
    res = prices.many([x["sym"] for x in items])
    out = []
    for x in items:
        r = res[x["sym"]]
        if isinstance(r, Exception):
            log.append(f"{label} {x['sym']} 가격 조회 실패 ({r})")
            out.append({**x, "metrics": None})
        else:
            out.append({**x, "exch": r[1].get("exch"), "metrics": prices.metrics(r[0])})
    return out


def _trend(rows):
    c = [r[1] for r in rows]
    if len(c) < 61:
        return None
    ma50, ma50_prev = sum(c[-50:]) / 50, sum(c[-60:-10]) / 50
    return {"above_ma50": c[-1] > ma50, "ma50_up": ma50 > ma50_prev}


def collect():
    log, t0 = [], time.time()
    out = {"as_of": dt.date.today().isoformat(), "generated": dt.datetime.now().isoformat(timespec="seconds")}

    def step(name, f):
        t = time.time()
        try:
            out[name] = f()
        except Exception as e:
            out[name] = None
            log.append(f"{name} 수집 실패 ({type(e).__name__}: {e})")
        print(f"  {name}: {time.time() - t:.1f}s", file=sys.stderr)

    step("fixed_etfs", lambda: _with_metrics([{"name": n, "sym": s} for n, s in FIXED_ETFS], log, "고정 ETF"))

    def kr_themes():
        rows = kr_market.themes()
        kr_market.save_theme_snapshot(rows)
        return rows
    step("kr_themes", kr_themes)
    step("kr_universe", lambda: _with_metrics(kr_market.value_universe(), log, "한국 거래대금"))

    def us_theme_etfs():
        res = prices.many(list(US_THEME_ETFS.values()))
        rows = []
        for theme, etf in US_THEME_ETFS.items():
            r = res[etf]
            if isinstance(r, Exception):
                log.append(f"테마 ETF {etf} 가격 조회 실패 ({r})")
                rows.append({"theme": theme, "etf": etf, "metrics": None, "trend": None})
            else:
                rows.append({"theme": theme, "etf": etf, "metrics": prices.metrics(r[0]), "trend": _trend(r[0])})
        return rows
    step("us_theme_etfs", us_theme_etfs)

    def holdings():
        h = {}
        for etf in US_THEME_ETFS.values():
            try:
                h[etf] = us_market.etf_holdings(etf)
            except Exception as e:
                h[etf] = None
                log.append(f"{etf} 구성종목 조회 실패 ({e})")
        return h
    step("us_theme_holdings", holdings)

    def us_universe():
        return _with_metrics(us_market.value_universe(), log, "미국 거래대금")
    step("us_universe", us_universe)
    step("sentiment", lambda: sentiment.all_indices(log))

    out["errors"] = log
    out["elapsed_s"] = round(time.time() - t0, 1)
    d = os.path.join(DATA, "collect")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, f"{out['as_of']}.json")
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    os.replace(p + ".tmp", p)
    return p, out


if __name__ == "__main__":
    p, out = collect()
    print(p)
    print(f"elapsed {out['elapsed_s']}s, errors {len(out['errors'])}")
    for e in out["errors"]:
        print(" -", e)
