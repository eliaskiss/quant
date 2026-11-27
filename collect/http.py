"""HTTP 공통: 브라우저 UA, 호스트별 요청 간격, 429·5xx 재시도."""
import json, threading, time, urllib.error, urllib.parse, urllib.request

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"

# 호스트별 최소 요청 간격(초). 요청 제한에 걸린 적 있는 곳은 넉넉하게 둔다.
MIN_GAP = {
    "query1.finance.yahoo.com": 0.4, "query2.finance.yahoo.com": 0.4,
    "stockanalysis.com": 0.5, "api.nasdaq.com": 0.5,
    "fchart.stock.naver.com": 0.1, "m.stock.naver.com": 0.1,
}
_last, _lock = {}, threading.Lock()


def _wait(host):
    gap = MIN_GAP.get(host, 0)
    while True:
        with _lock:
            now = time.monotonic()
            t = _last.get(host, 0) + gap
            if now >= t:
                _last[host] = now
                return
        time.sleep(t - now)


def get(url, headers=None, timeout=30, retries=3):
    host = urllib.parse.urlsplit(url).hostname
    # Yahoo는 브라우저 UA 전체 문자열에 429를 돌려주고, 짧은 UA는 받아준다 (2026-11-27 확인)
    ua = "Mozilla/5.0" if host.endswith("yahoo.com") else UA
    h = {"User-Agent": ua, "Accept": "*/*", **(headers or {})}
    for k in range(retries + 1):
        _wait(host)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if k == retries or (e.code != 429 and e.code < 500):
                raise
        except (urllib.error.URLError, TimeoutError):
            if k == retries:
                raise
        time.sleep(2 * (k + 1))


def get_json(url, **kw):
    return json.loads(get(url, **kw))


def get_text(url, encoding="utf-8", **kw):
    return get(url, **kw).decode(encoding, "ignore")
