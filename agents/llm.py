"""헤드리스 Claude Code CLI 호출 공통 래퍼.

- 구독 인증을 쓴다. ANTHROPIC_API_KEY가 환경에 있으면 API 과금이 되므로 호출 환경에서 뺀다.
- `--json-schema`로 출력 형식을 고정하고, 실패하면 1회 재시도한다 (설계 8장).
- 같은 날 같은 입력이면 저장된 결과를 재사용한다 (daily_report/data/llm/YYYY-MM-DD/).
- 끄기: 환경변수 QUANT_LLM=0 (모든 agent 호출을 건너뛰고 None 반환)
"""
import datetime as dt, hashlib, json, os, shutil, subprocess, time

from collect.config import DATA

LLM_DIR = os.path.join(DATA, "llm")
TIMEOUT = 900  # 초


class LLMError(RuntimeError):
    pass


def claude_bin():
    """cron은 PATH에 ~/.local/bin이 없으므로 직접 찾는다."""
    return (os.environ.get("CLAUDE_BIN") or shutil.which("claude")
            or next((p for p in (os.path.expanduser("~/.local/bin/claude"), "/usr/local/bin/claude")
                     if os.path.exists(p)), None))


def _run(exe, model, system, schema, prompt, tools, effort, timeout, cwd):
    cmd = [exe, "-p", "--model", model, "--effort", effort, "--output-format", "json",
           "--json-schema", json.dumps(schema, ensure_ascii=False), "--system-prompt", system,
           "--strict-mcp-config", "--no-session-persistence"]
    if tools:
        t = ",".join(tools)
        cmd += ["--tools", t, "--allowedTools", t]
    else:
        cmd += ["--tools", ""]
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    # cwd를 데이터 폴더로: 프로젝트 CLAUDE.md 등 작업 지시가 섞이지 않게
    p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env)
    try:
        d = json.loads(p.stdout)
    except ValueError:
        raise LLMError(f"CLI 출력 해석 실패 (exit {p.returncode}): {(p.stderr or p.stdout).strip()[:200]}")
    if d.get("is_error") or d.get("subtype") != "success" or not isinstance(d.get("structured_output"), dict):
        raise LLMError(f"CLI 오류 ({d.get('subtype')}, {d.get('api_error_status')}): {str(d.get('result'))[:200]}")
    u = d.get("usage") or {}
    return d["structured_output"], {
        "models": list((d.get("modelUsage") or {}).keys()) or [model],
        "input_tokens": u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
        + u.get("cache_creation_input_tokens", 0),
        "output_tokens": u.get("output_tokens", 0),
        "cost_usd": d.get("total_cost_usd"),
    }


def call(agent, model, system, schema, payload, log, tools=(), effort="medium", timeout=TIMEOUT, as_of=None):
    """-> (structured_output, meta) 또는 실패 시 (None, meta). 예외를 밖으로 내지 않는다."""
    as_of = as_of or dt.date.today().isoformat()
    meta = {"agent": agent, "model": model}
    if os.environ.get("QUANT_LLM", "1") == "0":
        log.append(f"{agent}: LLM 비활성화(QUANT_LLM=0)")
        return None, {**meta, "skipped": True}
    body = json.dumps(payload, ensure_ascii=False, indent=1, default=str)
    key = hashlib.sha256(f"{model}\n{system}\n{json.dumps(schema, sort_keys=True)}\n{body}".encode()).hexdigest()[:16]
    d = os.path.join(LLM_DIR, as_of)
    path = os.path.join(d, f"{agent}-{key}.json")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                c = json.load(f)
            log.append(f"{agent}: 오늘 결과 재사용")
            return c["output"], {**c["meta"], "cached": True}
        except (OSError, ValueError, KeyError):
            pass
    exe = claude_bin()
    if not exe:
        log.append(f"{agent}: claude CLI를 찾지 못해 건너뜀 (CLAUDE_BIN으로 경로 지정 가능)")
        return None, {**meta, "error": "no cli"}
    os.makedirs(d, exist_ok=True)
    prompt = "입력 JSON:\n\n" + body
    err = None
    for attempt in (1, 2):
        t0 = time.time()
        try:
            out, m = _run(exe, model, system, schema, prompt, tools, effort, timeout, d)
            m.update(meta, elapsed_s=round(time.time() - t0, 1), attempts=attempt)
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"ts": dt.datetime.now().isoformat(timespec="seconds"), "meta": m,
                           "input": payload, "output": out}, f, ensure_ascii=False, indent=1, default=str)
            log.append(f"{agent}: {', '.join(m['models'])} {m['elapsed_s']}s · 토큰 입력 {m['input_tokens']:,} "
                       f"/ 출력 {m['output_tokens']:,}" + (" (재시도 성공)" if attempt == 2 else ""))
            return out, m
        except (LLMError, subprocess.TimeoutExpired, OSError) as e:
            err = e
            log.append(f"{agent}: 호출 실패 {attempt}회 ({type(e).__name__}: {str(e)[:160]})")
    return None, {**meta, "error": str(err)[:300]}
