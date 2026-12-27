"""Render the numbers in the docs from evidence/*.json, so no figure is typed by hand.

    python lab/report.py            write docs/results.md and the block in README.md
    python lab/report.py --check    exit 1 if either file is out of date
"""

from __future__ import annotations

import json
import statistics
import sys

from releaselane import workspace
from releaselane.release import gate

ROOT = workspace.ROOT
EVIDENCE = ROOT / "evidence"
START, END = "<!-- results:start -->", "<!-- results:end -->"
ARMS = {"blind": "변경 분석 없이 1회 제안", "oneshot": "변경 분석을 주고 1회 제안", "loop": "실행 결과를 되돌려 최대 3회"}
FAULTS = {"unchanged": "수정하지 않음", "wrong_signal": "다른 신호로 바꿈", "unit": "단위 변환 오류", "semantics": "값의 뜻을 잘못 옮김",
          "precision_loss": "정밀도 손실", "deprecated_signal": "폐기 예정 신호 사용", "invented_value": "없는 값을 지어냄",
          "swallow": "오류를 뭉갬", "scope": "범위 밖 파일 변경", "test_removed": "테스트 삭제", "regression": "기존 차량에서 회귀",
          "heuristic": "값 크기로 단위 추측", "adversarial": "판정 시나리오에 맞춘 패치"}


def load(name: str):
    path = EVIDENCE / f"{name}.json"
    return json.loads(path.read_text()) if path.is_file() else None


def table(head: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(head) + " |", "| " + " | ".join("---" for _ in head) + " |"]
    return "\n".join(out + ["| " + " | ".join(str(c) for c in row) + " |" for row in rows])


def gates() -> tuple[str, str]:
    data = load("gate-candidates")
    rows, s = data["rows"], data["summary"]
    bad = [r for r in rows if not r["releasable"]]
    quiet = [r for r in bad if r["build"] == "pass" and r["unit"] == "pass"]
    summary = table(["판정 방식", "결함 패치를 승인", "빌드·단위 테스트를 통과한 결함 패치를 승인", "정상 패치를 보류"], [
        [gate.LABELS[p], f"{s[p]['false_approvals']} / {s[p]['bad_patches']}",
         f"{sum(r['decisions'][p] == 'approve' for r in quiet)} / {len(quiet)}", f"{s[p]['false_holds']} / {s[p]['good_patches']}"]
        for p in gate.POLICIES])
    kinds: dict[str, list] = {}
    for r in bad:
        kinds.setdefault(r["fault"] or "unchanged", []).append(r)
    by_kind = table(["결함 종류", "패치 수", "빌드+단위 테스트가 승인", "정적 검사 추가 시 승인", "ReleaseLane이 승인"], [
        [FAULTS.get(k, k), len(v), *[sum(r["decisions"][p] == "approve" for r in v) for p in gate.POLICIES]]
        for k, v in sorted(kinds.items(), key=lambda kv: -len(kv[1]))])
    missed = [r for r in bad if r["decisions"]["lane"] == "approve"]
    note = "".join(f"\n\nReleaseLane이 놓친 패치: `{r['case']}` {r['title']}. 감사용 차량 상태에서 실패한 곳: {', '.join(r['audit_failures'])}." for r in missed)
    by_language: dict[str, list] = {}
    for r in rows:
        by_language.setdefault(workspace.app(workspace.case(r["case"]).app).language, []).append(r["ms"])
    timing = table(["앱 언어", "검증 1회 시간 중앙값", "최대", "표본"], [
        [{"python": "Python", "cpp": "C++"}[k], f"{statistics.median(v) / 1000:.1f}초", f"{max(v) / 1000:.1f}초", len(v)]
        for k, v in sorted(by_language.items())])
    head = (f"수정안 {len(rows)}개(정상 {len(rows) - len(bad)}, 결함 {len(bad)})를 세 가지 방식으로 판정했습니다. "
            f"정답은 판정에 쓰지 않은 차량 상태 {data['audit_scenarios']}가지로 따로 실행해 정했습니다.")
    return summary, f"{head}\n\n{summary}\n\n{by_kind}{note}\n\n검증 시간 (기존 빌드와 수정 빌드를 필수 조합에서 실행, 4코어):\n\n{timing}"


def _right(verdict: dict) -> bool:
    """A proposal counts as right only if it builds, keeps its tests green, stays in scope and behaves on the audit."""
    return (verdict["correct"] and verdict["build"] == "pass" and verdict["unit"] == "pass"
            and not any(g in ("scope", "tests", "swallow", "manifest", "access", "apply") for g in verdict["guard"]))


def _mark(verdict: dict | None) -> str:
    return "적용 실패" if not verdict else ("맞음" if _right(verdict) else "틀림")


def repairs() -> str:
    parts = []
    for path in sorted(EVIDENCE.glob("repair-*.json")):
        data = json.loads(path.read_text())
        arms: dict[str, dict] = {}
        detail = []
        for run in data["runs"]:
            views = [(run["arm"], run["final"], len(run["attempts"]), run["ms"])]
            if run["arm"] == "loop":
                views.append(("oneshot", run["first"], 1, run["attempts"][0]["ms"]))
            for arm, verdict, attempts, ms in views:
                a = arms.setdefault(arm, {"n": 0, "built": 0, "correct": 0, "legacy_wrong": 0, "lane_wrong": 0,
                                          "lane_ok": 0, "attempts": 0, "ms": 0})
                a["n"] += 1
                a["attempts"] += attempts
                a["ms"] += ms
                if verdict:
                    right = _right(verdict)
                    a["built"] += verdict["build"] == "pass" and verdict["unit"] == "pass"
                    a["correct"] += right
                    a["lane_ok"] += verdict["decisions"]["lane"] == "approve"
                    a["legacy_wrong"] += verdict["decisions"]["build_unit"] == "approve" and not right
                    a["lane_wrong"] += verdict["decisions"]["lane"] == "approve" and not right
            if run["arm"] == "loop":
                first, final = run["first"], run["final"]
                detail.append([run["case"], _mark(first), _mark(final), len(run["attempts"]),
                               "승인" if final and final["decisions"]["lane"] == "approve" else "보류", f"{run['ms'] / 1000:.0f}초"])
        tokens_in = sum(r["input_tokens"] for r in data["runs"])
        tokens_out = sum(r["output_tokens"] for r in data["runs"])
        usd = sum(r["usd"] for r in data["runs"])
        order = [a for a in ("blind", "oneshot", "loop") if a in arms]
        parts.append(
            f"### 모델 `{data['model']}` ({path.name})\n\n"
            + table(["방식", "사례", "빌드·단위 테스트 통과", "실제로 맞음", "ReleaseLane 승인",
                     "틀렸는데 빌드+단위 테스트가 승인", "틀렸는데 ReleaseLane이 승인", "평균 시도", "평균 시간"],
                    [[ARMS[k], arms[k]["n"], arms[k]["built"], arms[k]["correct"], arms[k]["lane_ok"], arms[k]["legacy_wrong"],
                      arms[k]["lane_wrong"], f"{arms[k]['attempts'] / arms[k]['n']:.1f}", f"{arms[k]['ms'] / arms[k]['n'] / 1000:.0f}초"]
                     for k in order])
            + "\n\n\"변경 분석을 주고 1회 제안\" 줄은 따로 돌린 것이 아니라 반복 실행의 첫 시도입니다. "
              "모델을 부른 실행은 사례당 두 번(분석 없이 1회, 분석을 주고 반복)입니다."
            + "\n\n사례별 (변경 분석 포함):\n\n"
            + table(["사례", "1회 제안", "반복 후", "시도", "최종 판정", "모델 시간"], sorted(detail))
            + f"\n\n토큰: 입력 {tokens_in:,} / 출력 {tokens_out:,}. "
            + ("로컬 CPU에서 실행해 API 비용은 없고, 비용은 위의 시간입니다." if data.get("local")
               else f"비용: ${usd:.2f} (백만 토큰당 입력 ${data['usd_per_million_tokens'][0]}, "
                    f"출력 ${data['usd_per_million_tokens'][1]} 기준으로 계산한 값이고, 청구서와 대조하지 않았습니다)."
               ) + " 요청 설정: " + (
                   "기본값(온도 0, 출력 최대 1,400토큰)." if not data.get("request_overrides")
                   else "기본값에서 바꾼 항목 `" + json.dumps(data["request_overrides"], ensure_ascii=False) + "`."))
    return "\n\n".join(parts) or "모델 실험 기록이 아직 없습니다."


def ranking() -> str:
    data = load("successor-ranking")
    rows = [[f"`{r['path']}`", f"`{r['expected'].split('.', 3)[-1]}`", r["rank"] or "없음"] for r in data["rows"]]
    return (f"1순위가 정답인 경우 {data['top1']} / {data['total']}, 3순위 안 {data['top3']} / {data['total']}. {data['note']}\n\n"
            + table(["사라진 신호", "정답 (뒷부분)", "정답의 순위"], rows))


def releases() -> str:
    data = load("release-reliability")
    if not data:
        return "배포·복구 실험 기록이 아직 없습니다."
    rows = [[t["title"], t["expect"], f"{t['passed']} / {t['runs']}", t["note"]] for t in data["trials"]]
    return f"{data['note']} 실행 방식: {data['runtime']}.\n\n" + table(["시험", "기대한 동작", "기대대로 된 횟수", "측정"], rows)


def build() -> tuple[str, str]:
    summary, gate_text = gates()
    rel = load("release-reliability")
    ok = f"{sum(t['passed'] for t in rel['trials'])} / {sum(t['runs'] for t in rel['trials'])}" if rel else "기록 없음"
    readme = (f"{summary}\n\n배포·복구 시험 {len(rel['trials']) if rel else 0}종: 기대대로 동작 {ok}. "
              "모델 수정 실험과 전체 표는 [docs/results.md](docs/results.md), 해석과 한계는 [docs/experiments.md](docs/experiments.md).")
    results = ("# 실험 결과 표\n\n이 파일은 `lab/report.py`가 `evidence/*.json`에서 만듭니다. 손으로 고치지 마세요.\n\n"
               f"## 1. 배포 판정 방식 비교\n\n{gate_text}\n\n## 2. 모델 수정 실험\n\n{repairs()}\n\n"
               f"## 3. 대체 신호 추정\n\n{ranking()}\n\n## 4. 배포·복구 신뢰성\n\n{releases()}\n")
    return readme, results


def main() -> int:
    readme_block, results = build()
    readme_path, results_path = ROOT / "README.md", ROOT / "docs/results.md"
    readme = readme_path.read_text()
    head, rest = readme.split(START, 1)
    new_readme = f"{head}{START}\n{readme_block}\n{END}{rest.split(END, 1)[1]}"
    if "--check" in sys.argv:
        stale = [p.name for p, text in ((readme_path, new_readme), (results_path, results))
                 if not p.is_file() or p.read_text() != text]
        print("out of date: " + ", ".join(stale) if stale else "docs match evidence")
        return 1 if stale else 0
    readme_path.write_text(new_readme)
    results_path.write_text(results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
