"""공포지수: 미국 CNN Fear & Greed + VIX, 코인(alternative.me), 한국 합성 지수.

판정 규칙에는 쓰지 않고 표시와 agent 참고용으로만 쓴다 (설계 9장).
"""
import csv, datetime as dt, math, os
from statistics import mean, pstdev

from . import http, prices
from .config import BASE

SPARK = 23  # 약 1개월


def rating_ko(score):
    if score is None:
        return None
    return ("극단적 공포" if score < 25 else "공포" if score < 45 else "중립" if score <= 55
            else "탐욕" if score <= 75 else "극단적 탐욕")


def cnn():
    d = http.get_json("https://production.dataviz.cnn.io/index/fearandgreed/graphdata",
                      headers={"Referer": "https://edition.cnn.com/", "Origin": "https://edition.cnn.com",
                               "Accept": "application/json"})
    fg = d["fear_and_greed"]
    by_day = {}
    for p in d["fear_and_greed_historical"]["data"]:
        by_day[dt.datetime.fromtimestamp(p["x"] / 1000, dt.timezone.utc).date().isoformat()] = round(p["y"], 1)
    hist = sorted(by_day.items())[-SPARK:]
    return {"score": round(fg["score"], 1), "rating": rating_ko(fg["score"]), "rating_src": fg["rating"],
            "prev_week": round(fg["previous_1_week"], 1), "prev_month": round(fg["previous_1_month"], 1),
            "as_of": fg["timestamp"], "history": hist, "source": "CNN Fear & Greed (비공식 API)"}


def vix():
    rows, _ = prices.history("^VIX", 60)
    return {"value": round(rows[-1][1], 2), "chg_1d": prices.metrics(rows)["chg_1d"], "as_of": rows[-1][0].isoformat(),
            "history": [(d.isoformat(), round(c, 2)) for d, c, _ in rows[-SPARK:]], "source": "Yahoo ^VIX"}


def crypto():
    d = http.get_json(f"https://api.alternative.me/fng/?limit={SPARK}")["data"]
    hist = sorted((dt.datetime.fromtimestamp(int(x["timestamp"]), dt.timezone.utc).date().isoformat(), int(x["value"]))
                  for x in d)
    return {"score": hist[-1][1], "rating": rating_ko(hist[-1][1]), "rating_src": d[0]["value_classification"],
            "as_of": hist[-1][0], "history": hist, "source": "alternative.me Crypto Fear & Greed"}


# ---- 한국 합성 지수 ----

def _k200_symbols():
    p = os.path.join(BASE, "holdings", "k200_full.csv")
    with open(p, encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))[1:]
    return [r[0].strip().zfill(6) + ".KS" for r in rows if r and r[0].strip().isdigit()]


def _ffill(rows, dates):
    m = {d: c for d, c, _ in rows}
    out, last = [], None
    for d in dates:
        last = m.get(d, last)
        out.append(last)
    return out


def _pct_rank(series, t, win=252, min_n=120):
    """series[t]가 직전 win일(자신 포함) 안에서 차지하는 백분위(0~100)."""
    w = [x for x in series[max(0, t - win + 1):t + 1] if x is not None]
    if series[t] is None or len(w) < min_n:
        return None
    return 100 * sum(x <= series[t] for x in w) / len(w)


def kr_synthetic(log=None):
    """KOSPI 200 기반 합성 공포·탐욕 지수 (VKOSPI 소스가 없어 대체, 설계 9장).

    구성 요소별로 최근 1년 안의 백분위를 구해 평균한다 (높을수록 탐욕).
      momentum  KOSPI 200 / 125일선 - 1
      volatility 20일 실현 변동성 (높을수록 공포라 부호 반전)
      breadth   구성종목 중 50일선 위 비율
      strength  (52주 신고가 종목 수 - 신저가 종목 수) / 종목 수
      fx        원/달러 20일 변화율 (원화 약세일수록 공포라 부호 반전)
    """
    idx, _ = prices.history("KPI200")
    dates = [d for d, _, _ in idx]
    ic = [c for _, c, _ in idx]
    n = len(dates)
    need = SPARK + 251  # 마지막 SPARK일의 백분위 계산에 필요한 구성요소 길이
    lo = max(0, n - need)

    fxr, _ = prices.history("KRW=X")
    fx = _ffill(fxr, dates)

    syms = _k200_symbols()
    res = prices.many(syms)
    fails = [s for s, r in res.items() if isinstance(r, Exception)]
    cons = [_ffill(r[0], dates) for r in res.values() if not isinstance(r, Exception)]
    if log is not None and fails:
        log.append(f"합성 공포지수: 구성종목 {len(fails)}개 조회 실패")

    comp = {k: [None] * n for k in ("momentum", "volatility", "breadth", "strength", "fx")}
    lr = [None] + [math.log(ic[i] / ic[i - 1]) for i in range(1, n)]
    for t in range(lo, n):
        if t >= 124:
            comp["momentum"][t] = ic[t] / mean(ic[t - 124:t + 1]) - 1
        if t >= 20:
            comp["volatility"][t] = -pstdev(lr[t - 19:t + 1]) * math.sqrt(252)
        if t >= 20 and fx[t] and fx[t - 20]:
            comp["fx"][t] = -(fx[t] / fx[t - 20] - 1)
        above = valid = hi = low = valid52 = 0
        for s in cons:
            if s[t] is None:
                continue
            w50 = s[t - 49:t + 1] if t >= 49 else []
            if w50 and None not in w50:
                valid += 1
                above += s[t] > sum(w50) / 50
            if t >= 251:
                w = [x for x in s[t - 251:t + 1] if x is not None]
                if len(w) >= 200:
                    valid52 += 1
                    hi += s[t] >= max(w)
                    low += s[t] <= min(w)
        comp["breadth"][t] = above / valid if valid >= 50 else None
        comp["strength"][t] = (hi - low) / valid52 if valid52 >= 50 else None

    def score_at(t):
        ps = {k: _pct_rank(v, t) for k, v in comp.items()}
        ok = [p for p in ps.values() if p is not None]
        return (round(mean(ok), 1) if len(ok) >= 3 else None), ps

    hist = [(dates[t].isoformat(), score_at(t)[0]) for t in range(max(0, n - SPARK), n)]
    score, ps = score_at(n - 1)
    return {"score": score, "rating": rating_ko(score), "as_of": dates[-1].isoformat(),
            "components": {k: {"value": None if comp[k][-1] is None else round(comp[k][-1], 4),
                               "pct": None if ps[k] is None else round(ps[k], 1)} for k in comp},
            "constituents": len(cons), "history": hist,
            "source": "자체 합성 지수 (KOSPI 200·구성종목·원/달러, 1년 백분위 평균)"}


def all_indices(log):
    out = {}
    for k, f in (("us_cnn", cnn), ("us_vix", vix), ("crypto", crypto), ("kr", lambda: kr_synthetic(log))):
        try:
            out[k] = f()
        except Exception as e:
            out[k] = None
            log.append(f"공포지수 {k} 조회 실패 ({e})")
    return out
