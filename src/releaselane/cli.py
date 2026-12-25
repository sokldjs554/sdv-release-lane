"""Command line entry: the same operations the workbench offers, for a terminal or CI."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import catalog, pipeline, toolchain, workspace
from .matrix import runner


def _patch(args) -> str:
    if args.patch:
        return Path(args.patch).read_text()
    if args.candidate:
        wanted = args.candidate if "/" in args.candidate else f"{args.case}/{args.candidate}"
        found = catalog.patches(args.case).get(wanted)
        if found is None:
            raise workspace.LaneError(f"{args.case}에 준비된 패치 {args.candidate}가 없습니다.")
        return found["patch"]
    return ""


def cmd_fetch(args) -> int:
    """Download and verify every pinned input, then prepare what the first run would otherwise build."""
    for row in toolchain.fetch_all():
        print(f"{row['kind']:6} {row['version']:6} {row['path']}")
    for version in toolchain.CONTRACTS:
        _, fixed = toolchain.broker_model(version)
        if fixed:
            print(f"vss    {version:6} Databroker가 읽도록 정수 경계값 {len(fixed)}개 보정")
    from .matrix import build

    try:
        print("sdk   ", build.cpp_sdk())
        for version in toolchain.CONTRACTS:
            print(f"header {version:6} {build.model_header(version)}")
    except workspace.LaneError as exc:
        print(f"C++ 런타임은 건너뜀: {exc}")
    return 0


def cmd_lanes(args) -> int:
    for case in workspace.cases().values():
        report = catalog.base(case.id)["analysis"]
        print(f"{case.id}  {case.app:14} VSS {case.from_vss}→{case.to_vss}  kdb {case.from_broker}→{case.to_broker}  "
              f"{report['impact']:6}  {case.title}")
    return 0


def cmd_impact(args) -> int:
    report = catalog.base(args.case)["analysis"]
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 0
    for change in report["changes"]:
        where = ", ".join(f"{r['file']}:{r['line']}" for r in change["references"])
        print(f"[{change['impact']}] {change['kind']:10} {change['path']}  {change['detail']}  ({where})")
    print("바뀌지 않은 신호:", ", ".join(report["unaffected"]) or "없음")
    return 0


def cmd_verify(args) -> int:
    case = workspace.case(args.case)
    environments = [runner.Environment.parse(e) for e in args.env] or None
    run = pipeline.verify(case, _patch(args), list(runner.ALL) if args.all else environments)
    if args.out:
        Path(args.out).write_text(json.dumps(run, ensure_ascii=False, indent=1))
    for label in ("baseline", "candidate"):
        print(label.ljust(10), " ".join(f"{s['name']}={s['status']}" for s in run[label]["stages"]), run[label]["digest"] or "")
    for cell in run["cells"]:
        mark = "필수" if cell["env"] in run["required"] else "    "
        failed = f"{cell['stage']} ({(cell['error'] or {}).get('kind', '')})" if cell["status"] != "pass" else ""
        print(f"  {mark} {cell['env']:18} {cell['artifact']:9} {cell['status']:7} {failed}")
    for policy, decision in run["gates"].items():
        print(f"{policy:11} {decision['decision']:8} " + "; ".join(r["message"] for r in decision["reasons"]))
    print("evidence", run["evidence_sha256"])
    return 0 if run["gate"]["decision"] == "approve" else 2


def cmd_serve(args) -> int:
    import uvicorn

    # Forwarding headers are believed only when the operator says a reverse proxy sits in front.
    behind_proxy = os.environ.get("RELEASELANE_TRUST_PROXY") == "1"
    uvicorn.run("releaselane.service.app:default_app", factory=True, host=args.host, port=args.port, log_level="info",
                proxy_headers=behind_proxy, forwarded_allow_ips="*" if behind_proxy else None)
    return 0


def cmd_snapshot(args) -> int:
    from . import snapshot

    print(json.dumps(snapshot.export(Path(args.out), args.workers), ensure_ascii=False))
    return 0


def cmd_ledger(args) -> int:
    from .release.ledger import Ledger

    intact, count = Ledger(Path(args.state) / "ledger.sqlite3").verify_chain()
    print(f"events={count} intact={intact}")
    return 0 if intact else 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="releaselane", description="차량 신호 계약 변경 검증 레인")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("fetch", help="고정된 VSS와 Databroker를 내려받아 해시를 확인").set_defaults(run=cmd_fetch)
    sub.add_parser("lanes", help="준비된 변경 사례 목록").set_defaults(run=cmd_lanes)
    impact = sub.add_parser("impact", help="한 사례의 계약 변경과 영향 범위")
    impact.add_argument("case")
    impact.add_argument("--json", action="store_true")
    impact.set_defaults(run=cmd_impact)
    verify = sub.add_parser("verify", help="수정안을 버전 조합에서 실행하고 판정. 보류면 종료 코드 2")
    verify.add_argument("case")
    verify.add_argument("--candidate", help="준비된 패치 이름 (예: reference)")
    verify.add_argument("--patch", help="Git diff 파일")
    verify.add_argument("--env", action="append", default=[], help="추가로 실행할 조합 (예: vss6.1+kdb0.7.2)")
    verify.add_argument("--all", action="store_true", help="모든 조합에서 실행")
    verify.add_argument("--out", help="실행 기록을 JSON으로 저장")
    verify.set_defaults(run=cmd_verify)
    serve = sub.add_parser("serve", help="워크벤치 서버 실행")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.set_defaults(run=cmd_serve)
    snap = sub.add_parser("snapshot", help="정적 데모가 재생할 실행 기록 생성")
    snap.add_argument("out")
    snap.add_argument("--workers", type=int, default=3)
    snap.set_defaults(run=cmd_snapshot)
    ledger = sub.add_parser("ledger", help="원장의 해시 사슬 검사")
    ledger.add_argument("--state", default=".state")
    ledger.set_defaults(run=cmd_ledger)
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except (workspace.LaneError, toolchain.ToolchainError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
