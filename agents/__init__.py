"""멀티 agent 파이프라인 (설계: docs/agents_design.md).

agent는 헤드리스 Claude Code CLI(`claude -p`, 구독 인증)로 호출한다.
숫자 계산과 후보 확정은 코드가 하고, LLM은 해석과 이유 설명만 한다.
"""
