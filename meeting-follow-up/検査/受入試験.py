#!/usr/bin/env python3
"""受入試験：空フォルダ相当の一時フォルダで、正例・異常例・終了コードを確認する。

合格0／不合格1／入力不備2。実会議の文字起こしでの通し試験は含まない。
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OPS = HERE / "meeting_ops.py"
SAMPLE = HERE / "サンプル"
failed = []


def run(args, cwd):
    return subprocess.run([sys.executable, str(OPS)] + args,
                          capture_output=True, text=True, cwd=cwd)


def expect(name, result, code):
    ok = result.returncode == code
    print(f"{'OK' if ok else 'NG'}: {name} 終了コード{result.returncode}（期待{code}）")
    if not ok:
        failed.append(name)
        print("  stdout:", result.stdout.strip()[:200])
        print("  stderr:", result.stderr.strip()[:200])


with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    ledger = td / "ledger.json"
    proposal = SAMPLE / "提案_正例.json"
    approval = SAMPLE / "承認_正例.json"
    partial = SAMPLE / "承認_部分承認例.json"

    expect("init", run(["init", str(ledger)], td), 0)
    expect("init上書き拒否", run(["init", str(ledger)], td), 1)
    expect("check正例", run(["check", str(proposal)], td), 0)
    for name in ("提案_異常例_item_id重複.json", "提案_異常例_型不正.json",
                 "提案_異常例_根拠なし.json"):
        expect("check" + name, run(["check", str(SAMPLE / name)], td), 1)
    summary_bad = SAMPLE / "提案_異常例_要約由来の決定.json"
    expect("check要約由来（構造は可）", run(["check", str(summary_bad)], td), 0)
    expect("preview要約由来の決定は不合格",
           run(["preview", str(ledger), str(summary_bad), str(td / "p1.json")], td), 1)

    expect("preview正例", run(["preview", str(ledger), str(proposal),
                              str(td / "preview.json")], td), 0)
    expect("preview出力先の上書き拒否",
           run(["preview", str(ledger), str(proposal), str(td / "preview.json")], td), 1)
    expect("preview出力先=台帳の拒否",
           run(["preview", str(ledger), str(proposal), str(ledger)], td), 1)
    expect("入力不備（存在しない提案）",
           run(["check", str(td / "ない.json")], td), 2)

    ledger2 = td / "ledger2.json"
    expect("apply部分承認",
           run(["apply", str(ledger), str(proposal), str(partial), str(ledger2),
                "--actor", "確認者"], td), 0)
    expect("apply出力先=元台帳の拒否",
           run(["apply", str(ledger), str(proposal), str(approval), str(ledger),
                "--actor", "確認者"], td), 1)
    expect("処理済み提案の再preview拒否",
           run(["preview", str(ledger2), str(proposal), str(td / "p2.json")], td), 1)
    carried = td / "carried.json"
    expect("carryover未承認分",
           run(["carryover", str(ledger2), str(proposal), str(carried),
                "--new-proposal-id", "demo-meeting-20261221-v2"], td), 0)
    data = json.loads(carried.read_text(encoding="utf-8"))
    assert [c["change_id"] for c in data["changes"]] == ["c2"], data
    print("OK: carryoverの中身は未承認のc2だけ")
    approval2 = td / "approval2.json"
    approval2.write_text(json.dumps(
        {"proposal_id": "demo-meeting-20261221-v2", "ledger_revision": 1,
         "approved_change_ids": ["c2"]}), encoding="utf-8")
    ledger3 = td / "ledger3.json"
    expect("carryover分のapply",
           run(["apply", str(ledger2), str(carried), str(approval2), str(ledger3),
                "--actor", "確認者"], td), 0)

    jump = td / "jump.json"
    jump.write_text(json.dumps({
        "proposal_id": "jump-1",
        "meeting": {"id": "m2", "source_id": "transcript-demo-001",
                    "source_type": "transcript"},
        "changes": [{"change_id": "j1", "operation": "update", "item_id": "TASK-001",
                     "expected_revision": 1, "reason": "完了にしたい",
                     "evidence": [{"source_id": "transcript-demo-001",
                                   "locator": "00:05:00", "quote": "終わりました"}],
                     "values": {"status": "done"}}]}, ensure_ascii=False),
        encoding="utf-8")
    expect("draft→done直行はpreview不合格",
           run(["preview", str(ledger3), str(jump), str(td / "p3.json")], td), 1)

    expect("report", run(["report", str(ledger3), str(td / "summary.md")], td), 0)
    expect("report出力先=台帳の拒否",
           run(["report", str(ledger3), str(ledger3)], td), 1)
    summary = (td / "summary.md").read_text(encoding="utf-8")
    assert "未完了: 2" in summary and "QUESTION-001" in summary, summary
    print("OK: reportに未完了2件と未確認の質問が出る")

print("受入試験:", "合格" if not failed else f"不合格 {len(failed)}件: {failed}")
raise SystemExit(1 if failed else 0)
