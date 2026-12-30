"""보유종목 목록 저장과 종목 검색. 뷰어(server.py)와 리포트(holdings_report.py)가 같이 쓴다.

저장 파일: PORTFOLIO_FILE (기본 <프로젝트>/portfolio/portfolio.json)
  형식: {"items": [{"sym": "005930.KS", "name": "삼성전자", "added": "YYYY-MM-DD"}, ...]}
뷰어 컨테이너에는 collect/ 가 없으므로 표준 라이브러리만 사용한다.
"""
import datetime as dt
import json
import os
import re
import threading
import urllib.parse
import urllib.request
from pathlib import Path

FILE = Path(os.environ.get("PORTFOLIO_FILE")
            or Path(__file__).resolve().parent.parent / "portfolio" / "portfolio.json")
MAX_ITEMS = 40
SYM_RE = re.compile(r"^(?:[0-9][0-9A-Z]{5}\.K[SQ]|[A-Z][A-Z0-9]{0,6}(?:-[A-Z]{1,2})?)$")
_lock = threading.Lock()


class PortfolioError(ValueError):
    """사용자에게 그대로 보여 줄 수 있는 오류."""


def load():
    """보유종목 목록. 파일이 없으면 빈 목록, 내용이 깨졌으면 PortfolioError."""
    try:
        raw = FILE.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError as e:
        raise PortfolioError(f"보유종목 파일을 읽지 못했습니다 ({e.strerror})") from e
    try:
        items = json.loads(raw)["items"]
        return [{"sym": str(x["sym"]), "name": str(x["name"]), "added": str(x.get("added", ""))}
                for x in items if SYM_RE.match(str(x["sym"]))]
    except (ValueError, KeyError, TypeError) as e:
        raise PortfolioError("보유종목 파일 형식이 잘못되었습니다") from e


def _save(items):
    tmp = FILE.with_suffix(".tmp")
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps({"items": items}, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, FILE)
    except OSError as e:
        raise PortfolioError(f"보유종목을 저장하지 못했습니다 ({e.strerror})") from e


def search(query):
    """네이버 자동완성으로 한국·미국 종목 검색 -> [{"sym", "name", "exch"}]."""
    q = query.strip()[:60]
    if not q:
        return []
    url = "https://ac.stock.naver.com/ac?q=" + urllib.parse.quote(q) + "&target=stock"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=10) as r:
            items = json.load(r).get("items", [])
    except (OSError, ValueError) as e:
        raise PortfolioError("종목 검색에 실패했습니다. 잠시 후 다시 시도하세요.") from e
    out = []
    for x in items:
        code, nation, exch = str(x.get("code", "")).upper(), x.get("nationCode"), str(x.get("typeCode", ""))
        if nation == "KOR":
            sym = f"{code}.{'KQ' if exch == 'KOSDAQ' else 'KS'}"
        elif nation == "USA":
            sym = re.sub(r"[ .]", "-", code)  # 'BRK B' -> BRK-B (Yahoo 형식)
        else:
            continue
        if SYM_RE.match(sym):
            out.append({"sym": sym, "name": str(x.get("name") or sym), "exch": exch})
    return out


def add(sym):
    """심볼을 검색으로 다시 확인해 추가한다. -> 추가한 항목"""
    if not SYM_RE.match(sym):
        raise PortfolioError("종목 코드 형식이 올바르지 않습니다.")
    code = sym[:6] if sym.endswith((".KS", ".KQ")) else sym.replace("-", " ")
    hit = next((x for x in search(code) if x["sym"] == sym), None)
    if not hit:
        raise PortfolioError(f"{sym} 종목을 찾지 못했습니다.")
    with _lock:
        items = load()
        if any(x["sym"] == sym for x in items):
            raise PortfolioError(f"{hit['name']}은(는) 이미 보유종목에 있습니다.")
        if len(items) >= MAX_ITEMS:
            raise PortfolioError(f"보유종목은 {MAX_ITEMS}개까지 등록할 수 있습니다.")
        item = {"sym": sym, "name": hit["name"], "added": dt.date.today().isoformat()}
        _save(items + [item])
    return item


def remove(sym):
    """-> 삭제한 항목"""
    with _lock:
        items = load()
        hit = next((x for x in items if x["sym"] == sym), None)
        if not hit:
            raise PortfolioError("보유종목에 없는 종목입니다.")
        _save([x for x in items if x["sym"] != sym])
    return hit
