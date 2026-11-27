"""데이터 계층 공통 설정."""
import os

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(BASE, "cache")
DATA = os.path.join(BASE, "daily_report", "data")

# 리포트에 항상 포함하는 고정 분석 ETF: (표시명, Yahoo 심볼)
FIXED_ETFS = [
    ("KODEX 200", "069500.KS"),
    ("KODEX 코스닥150", "229200.KS"),
    ("SPY", "SPY"),
    ("QQQ", "QQQ"),
    ("SCHD", "SCHD"),
]

# 미국 테마 ETF (설계 10.1). 테마명: ETF
US_THEME_ETFS = {
    "반도체": "SMH", "소프트웨어": "IGV", "사이버보안": "CIBR", "클라우드": "SKYY",
    "로봇·AI": "BOTZ", "양자컴퓨팅": "QTUM", "바이오": "XBI", "의료기기": "IHI",
    "방산·항공우주": "ITA", "우주": "ARKX", "우라늄·원전": "URA", "태양광": "TAN",
    "클린에너지": "ICLN", "배터리·리튬": "LIT", "에너지(석유·가스)": "XLE", "금광": "GDX",
    "구리": "COPX", "인프라": "PAVE", "지역은행": "KRE", "주택건설": "XHB",
}

UNIVERSE_TOP = 100        # 거래대금 상위 모집단 크기 (시장별)
HISTORY_DAYS = 600        # 일봉 조회 길이 (합성 공포지수 52주 + 1년 백분위에 필요)
ETF_HOLDINGS_TTL_DAYS = 7
EARNINGS_TTL_DAYS = 3
