"""매일 리포트용 멀티 agent 파이프라인: 수집 → 선정 → 분석 → 판정.

daily_report.main()이 호출한다. 단계가 실패해도 예외를 밖으로 내지 않고 log에 남긴다
(리포트는 나머지 섹션만으로 생성된다). 끄기: QUANT_AGENTS=0
"""
import os, time, traceback


def run(as_of, log, use_llm=True):
    """-> {"collect": path|None, "select": ..., "analyze": ..., "decide": ...}"""
    out = {k: None for k in ("collect", "select", "analyze", "decide")}
    if os.environ.get("QUANT_AGENTS", "1") == "0":
        log.append("멀티 agent: 비활성화(QUANT_AGENTS=0)")
        return out
    from collect import run as collect_run
    from . import analyze, decide, select

    steps = [("collect", lambda: collect_run.collect()),
             ("select", lambda: select.select(as_of, use_llm)),
             ("analyze", lambda: analyze.analyze(as_of, None, use_llm)),
             ("decide", lambda: decide.decide(as_of, None, use_llm))]
    for name, f in steps:
        t = time.time()
        try:
            p, res = f()
            out[name] = p
            errs = res.get("errors") or []
            log.append(f"agent {name}: {time.time() - t:.0f}s" + (f", 경고 {len(errs)}건" if errs else ""))
            log.extend(f"  {name}: {e}" for e in errs if "토큰" not in e)  # 호출 통계는 로그에서 생략
        except Exception as e:
            log.append(f"agent {name}: 실패 ({type(e).__name__}: {e}) — 이후 단계 건너뜀")
            print(traceback.format_exc())
            break
    return out
