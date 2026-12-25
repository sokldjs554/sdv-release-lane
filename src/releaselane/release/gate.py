"""Release decision. Three policies so the proposed gate can be compared with common practice."""

from __future__ import annotations

from ..repair import guard

POLICIES = ("build_unit", "static", "lane")
LABELS = {"build_unit": "빌드 + 단위 테스트", "static": "빌드 + 단위 테스트 + 계약 정적 검사",
          "lane": "ReleaseLane (범위 검사 + 버전 조합 실행)"}


STAGES = {"build": "빌드", "start": "기동", "service": "응답", "behaviour": "동작 일치", "degraded": "값 없음 처리"}
ERRORS = {"not_found": "신호 없음", "no_value": "값 없음", "type_mismatch": "타입 불일치", "api_unavailable": "API 미제공",
          "wrong_value": "값 불일치", "invented_value": "없는 값을 지어냄", "no_response": "응답 없음"}


def _env(env: str) -> str:
    return env.replace("vss", "VSS ").replace("+kdb", " · Databroker ")


def decide(policy: str, candidate: dict, cells: list[dict], violations: list[dict], required: list[str],
           declared_paths: list[str] | None = None, strict: list[str] | None = None) -> dict:
    """`candidate` is Artifact.as_dict(); `cells` are the candidate's matrix cells."""
    stages = {s["name"]: s for s in candidate["stages"]}
    reasons: list[dict] = []

    def hold(code: str, message: str, **evidence) -> None:
        reasons.append({"code": code, "message": message, "evidence": evidence})

    if stages["build"]["status"] != "pass":
        hold("build", "빌드 실패", stage="build")
    elif stages["unit"]["status"] != "pass":
        hold("unit", "단위 테스트 실패", stage="unit")
    if policy in ("static", "lane") and stages["contract"]["status"] != "pass":
        for issue in stages["contract"]["issues"]:
            hold("contract", issue.get("message", "매니페스트 오류"), stage="contract")
    if policy == "lane":
        for violation in violations:
            if violation["severity"] == "block":
                hold("guard:" + violation["rule"], violation["message"], file=violation["file"])
        by_env = {c["env"]: c for c in cells}
        for env in required:
            cell = by_env.get(env)
            if cell is None:
                hold("not_run", f"{_env(env)}에서 실행하지 않았습니다.", env=env)
            elif cell["status"] != "pass":
                failed = [c for c in cell["checks"] if not c["ok"]][:3]
                detail = (cell.get("error") or {}).get("kind", cell["stage"])
                hold("matrix", f"{_env(env)}: {STAGES.get(cell['stage'], cell['stage'])} 실패 ({ERRORS.get(detail, detail)})",
                     env=env, checks=failed)
            elif declared_paths is not None and env in (strict if strict is not None else required):
                undeclared = sorted(set(cell.get("reads", [])) - set(declared_paths))
                if undeclared:
                    hold("undeclared_read", f"매니페스트에 없는 신호를 읽습니다: {', '.join(undeclared)}", env=env)
    return {"policy": policy, "label": LABELS[policy], "decision": "hold" if reasons else "approve", "reasons": reasons,
            "warnings": [v for v in violations if v["severity"] == "warn"] if policy == "lane" else [],
            "blocked_by_guard": policy == "lane" and guard.blocked(violations)}
