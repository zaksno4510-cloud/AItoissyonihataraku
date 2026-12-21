"""Acceptance test for the standalone research pack.

Copies only this research pack into an empty temporary folder and runs
the checks there, so a missing bundled dependency fails the test.
Prints one JSON line per case with the exit code; exits 0 only when
every case behaves as expected.
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PACK = Path(__file__).resolve().parents[1]  # research/


def run(cwd, *args):
    proc = subprocess.run([sys.executable, *args], cwd=cwd,
                          capture_output=True, text=True, encoding="utf-8")
    try:
        payload = json.loads(proc.stdout)
    except (ValueError, TypeError):
        payload = {"status": "unparseable_output", "stdout": proc.stdout[:200],
                   "stderr": proc.stderr[:200]}
    return proc.returncode, payload


def main():
    cases = []

    def case(name, code, payload, ok):
        cases.append({"case": name, "exit_code": code,
                      "status": payload.get("status"), "expected": bool(ok)})
        return ok

    with tempfile.TemporaryDirectory(prefix="research-pack-acceptance-") as tmp:
        dest = Path(tmp) / "research"
        shutil.copytree(PACK, dest, ignore=shutil.ignore_patterns("__pycache__"))
        mech = dest / "検査" / "機械検査"
        sample = dest / "検査" / "サンプル"
        good = sample / "正例"
        bad = sample / "異常例_未登録数値"

        code, out = run(mech, "check_report.py", str(good / "control.json"),
                        str(good / "report.md"), "--submission", str(good / "request.json"),
                        "--evidence-review", str(good / "review.json"))
        case("正例 --submission 合格", code, out,
             code == 0 and out.get("submission_checks_passed") is True)

        code, out = run(mech, "check_report.py", str(bad / "control.json"),
                        str(bad / "report.md"), "--submission", str(bad / "request.json"),
                        "--evidence-review", str(bad / "review.json"))
        codes = {i.get("code") for i in out.get("issues", [])}
        case("異常例 未登録999億円 不合格", code, out,
             code != 0 and "unregistered_number" in codes
             and out.get("submission_checks_passed") is False)

        code, out = run(mech, "check_report.py", str(good / "control.json"),
                        str(good / "report.md"), "--work-report",
                        "--evidence-review", str(good / "review.json"))
        case("--work-report単独は正式検査ではない", code, out,
             out.get("status") == "structural_only_not_submission"
             and out.get("formal_submission_check") is False
             and out.get("submission_checks_passed") is False)

        code, out = run(mech, "verify_catalog.py")
        case("verify_catalog 同梱ルール照合", code, out,
             code == 0 and out.get("status") == "rules_manifest_matches")

        for card in ("MR-01", "RESEARCH"):
            code, out = run(mech, "fixed_checks.py", card)
            case(f"fixed_checks {card}", code, out,
                 code == 0 and out.get("plan", {}).get("card_id") == card)

        code, out = run(mech, "company_consistency.py")
        case("company_consistency 対象外明示", code, out,
             code != 0 and out.get("status") == "not_in_scope_standalone"
             and out.get("usable") is False)

        # Purpose confirmation omitted -> must not pass.
        request = json.loads((good / "request.json").read_text(encoding="utf-8"))
        request["requirements_review"].pop("purpose_required", None)
        request["requirements_review"].pop("purpose_review", None)
        omitted = Path(tmp) / "request_no_purpose.json"
        omitted.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
        code, out = run(mech, "check_report.py", str(good / "control.json"),
                        str(good / "report.md"), "--submission", str(omitted),
                        "--evidence-review", str(good / "review.json"))
        codes = {i.get("code") for i in out.get("issues", [])}
        case("目的確認省略 不合格", code, out,
             code != 0 and "purpose_confirmation_required" in codes)

        # Tampered bundled rules -> hash mismatch, never a pass.
        rules_path = mech / "rules" / "research_rules.json"
        original = rules_path.read_bytes()
        rules_path.write_bytes(original.replace(b"research-standalone-1", b"tampered-1"))
        code, out = run(mech, "verify_catalog.py")
        case("同梱ルール改変検出", code, out, code != 0)
        code, out = run(mech, "check_report.py", str(good / "control.json"),
                        str(good / "report.md"), "--submission", str(good / "request.json"),
                        "--evidence-review", str(good / "review.json"))
        case("同梱ルール改変時は提出検査も不合格", code, out,
             code != 0 and out.get("submission_checks_passed") is not True)
        rules_path.write_bytes(original)

    for entry in cases:
        print(json.dumps(entry, ensure_ascii=False))
    failed = [c["case"] for c in cases if not c["expected"]]
    print(json.dumps({"status": "acceptance_passed" if not failed else "acceptance_failed",
                      "failed": failed}, ensure_ascii=False))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
