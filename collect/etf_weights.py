"""고정 ETF 5종의 구성종목 비중 (포트폴리오 agent의 겹침 계산용).

키는 한국 종목이면 6자리 코드, 미국 종목이면 티커(점은 하이픈)다.
  069500 KODEX 200      holdings/k200_full.csv (삼성자산운용 전체 구성종목, daily_report.py가 매일 갱신)
  229200 KODEX 코스닥150 stockanalysis 상위 25
  SPY                   holdings/spy.xlsx (State Street 전체)
  QQQ                   holdings/qqq_full.csv (전체, 일부는 추정 비중)
  SCHD                  stockanalysis 상위 25
상위 25만 있는 ETF는 그 밖의 종목 비중을 0으로 본다. 겹침 기준(5%)을 판단하기에는 충분하다.
"""
import csv, os

from . import us_market
from .config import BASE

HOLD = os.path.join(BASE, "holdings")


def key_of(sym):
    return sym[:6] if sym.endswith((".KS", ".KQ")) else sym.replace(".", "-").upper()


def _csv(name, kr):
    out = {}
    with open(os.path.join(HOLD, name), encoding="utf-8-sig") as f:
        for r in list(csv.reader(f))[1:]:
            if len(r) >= 3 and r[2].strip():
                k = r[0].strip().zfill(6) if kr else r[0].strip().replace(".", "-")
                out[k] = out.get(k, 0) + float(r[2].strip().rstrip("%"))
    return out


def _spy():
    import openpyxl
    ws = openpyxl.load_workbook(os.path.join(HOLD, "spy.xlsx"), read_only=True).active
    out = {}
    for row in list(ws.iter_rows(values_only=True))[5:]:
        if row[1] and isinstance(row[4], (int, float)):
            k = str(row[1]).replace(".", "-")
            out[k] = out.get(k, 0) + row[4]
    return out


def _sa(etf, url=None, kr=False):
    rows = us_market.etf_holdings(etf, url)
    # 한국 종목 티커는 'KOSDAQ:196170' 같은 거래소 접두어가 붙어 온다
    return {(t.split(":")[-1][:6] if kr else t): w for t, _n, w in rows}


def weights(log=None):
    """{ETF 심볼: {키: 비중%}}. 실패한 ETF는 빈 dict."""
    srcs = {
        "069500.KS": lambda: _csv("k200_full.csv", True),
        "229200.KS": lambda: _sa("229200", "https://stockanalysis.com/quote/krx/229200/holdings/", kr=True),
        "SPY": _spy,
        "QQQ": lambda: _csv("qqq_full.csv", False),
        "SCHD": lambda: _sa("SCHD"),
    }
    out = {}
    for etf, f in srcs.items():
        try:
            out[etf] = f()
        except Exception as e:
            out[etf] = {}
            if log is not None:
                log.append(f"{etf} 구성종목 비중 조회 실패 ({e})")
    return out
