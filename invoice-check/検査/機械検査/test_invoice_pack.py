"""請求照合パックの受入試験（架空データのみ）。

実行: python3 -m unittest test_invoice_pack -v   （このフォルダで）
正例の合格、異常例の不合格・停止、空フォルダへ展開した単体での
正式提出検査、結論中の未登録数値の検出を確かめる。
"""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
PACK = HERE.parents[1]          # invoice-check/
SAMPLES = PACK / "検査" / "サンプル"


def run(script, *args, cwd=None):
    proc = subprocess.run([sys.executable, str(script), *map(str, args)],
                          capture_output=True, text=True, cwd=cwd)
    try:
        result = json.loads(proc.stdout)
    except ValueError:
        result = {"raw_stdout": proc.stdout, "raw_stderr": proc.stderr}
    return proc.returncode, result


def codes(result, key="issues"):
    return [row.get("code") for row in result.get(key, [])]


class CheckInvoiceSamples(unittest.TestCase):
    def check_sample(self, name):
        return run(HERE / "check_invoice.py", SAMPLES / name)

    def test_ok_passes(self):
        code, result = self.check_sample("invoice_ok.json")
        self.assertEqual(code, 0, result)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["summary"]["computed_total_incl_tax"], "21800")
        self.assertFalse(result["payment_executed"])

    def test_abnormal_samples_stop(self):
        cases = {
            "invoice_quantity_diff.json": "quantity_difference",
            "invoice_unit_price_diff.json": "unit_price_difference",
            "invoice_tax_rounding_diff.json": "tax_amount_difference",
            "invoice_not_accepted.json": "not_accepted",
            "invoice_duplicate.json": "duplicate_invoice",
            "invoice_account_change.json": "bank_account_change_unconfirmed",
            "invoice_tax_rule_missing.json": "tax_rule_unspecified",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                code, result = self.check_sample(name)
                self.assertEqual(code, 1, result)
                self.assertEqual(result["status"], "fail")
                self.assertIn(expected, codes(result))
                self.assertTrue(result["questions"])

    def variant(self, mutate):
        data = json.loads((SAMPLES / "invoice_ok.json").read_text(encoding="utf-8"))
        mutate(data)
        with tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False, encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
            path = handle.name
        self.addCleanup(Path(path).unlink, missing_ok=True)
        return run(HERE / "check_invoice.py", path)

    def test_deadline_overdue_is_warning_only(self):
        code, result = self.variant(
            lambda d: d["invoice"].update(payment_due_date="2026-12-01"))
        self.assertEqual(code, 0, result)
        self.assertIn("payment_deadline_overdue", codes(result, "warnings"))

    def test_unapproved_tolerance_not_applied(self):
        def mutate(d):
            d["invoice"]["lines"][0]["unit_price"] = "1001"
            d["tolerances"] = [{"field": "unit_price", "max_abs_diff": "5"}]
        code, result = self.variant(mutate)
        self.assertEqual(code, 1, result)
        self.assertIn("tolerance_unapproved", codes(result))
        self.assertIn("unit_price_difference", codes(result))

    def test_approved_tolerance_is_warning(self):
        def mutate(d):
            # 単価差1円だけを許容し、金額・税・合計の記載は再計算値に合わせる。
            d["invoice"]["lines"][0].update(unit_price="1001", amount="10010")
            d["invoice"].update(stated_subtotal_excl_tax="20010",
                                stated_total_incl_tax="21811")
            d["invoice"]["stated_tax_by_category"][0].update(
                taxable_amount="10010", tax_amount="1001")
            d["tolerances"] = [{"field": "unit_price", "max_abs_diff": "5",
                                "approved_by": "経理担当者", "reason": "端数調整の合意",
                                "approval_ref": "sample-approval-1"}]
        code, result = self.variant(mutate)
        self.assertEqual(code, 0, result)
        self.assertIn("tolerance_applied", codes(result, "warnings"))

    def test_account_change_with_confirmation_is_warning(self):
        def mutate(d):
            d["bank_account"]["change_confirmation"] = {
                "confirmed_by": "経理担当者", "method": "登録済み連絡先への折り返し確認",
                "reference": "sample-confirm-1",
                "confirmed_hash": d["invoice"]["bank_account_hash"]}
            d["bank_account"]["registered_hash"] = (
                "sha256:590bd096c0706a533dd5e0880c5c8168513f3dea790c88cf5ddcee55b01831d5")
        code, result = self.variant(mutate)
        self.assertEqual(code, 0, result)
        self.assertIn("bank_account_changed_confirmed", codes(result, "warnings"))

    def test_raw_account_number_is_invalid_input(self):
        code, result = self.variant(
            lambda d: d["invoice"].update(bank_account_hash="1234567"))
        self.assertEqual(code, 2, result)
        self.assertEqual(result["status"], "invalid_input")
        self.assertNotIn("1234567", json.dumps(result))

    def test_malformed_json_is_invalid_input(self):
        with tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False, encoding="utf-8") as handle:
            handle.write("{not json")
            path = handle.name
        self.addCleanup(Path(path).unlink, missing_ok=True)
        code, result = run(HERE / "check_invoice.py", path)
        self.assertEqual(code, 2, result)


class SubmissionStandalone(unittest.TestCase):
    def test_submission_ok_in_empty_folder_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "invoice-check"
            shutil.copytree(PACK, dest)
            mech = dest / "検査" / "機械検査"
            samples = dest / "検査" / "サンプル"
            code, result = run(mech / "check_invoice.py", samples / "invoice_ok.json",
                               cwd=tmp)
            self.assertEqual(code, 0, result)
            code, result = run(mech / "check_report.py", samples / "control_ok.json",
                               samples / "report_ok.md", "--submission",
                               samples / "request_ok.json", cwd=tmp)
            self.assertEqual(code, 0, result)
            self.assertTrue(result["submission_checks_passed"])
            self.assertTrue(result["formal_submission_check"])
            self.assertFalse(result["approval_identity_verified"])
            self.assertFalse(result["external_operation_authorized"])
            code, result = run(mech / "verify_catalog.py", cwd=tmp)
            self.assertEqual(code, 0, result)

    def test_unregistered_number_in_conclusion_fails(self):
        report = (SAMPLES / "report_ok.md").read_text(encoding="utf-8")
        bypass = report.replace("請求合計は21,800円です",
                                "売上は999億円です。請求合計は21,800円です")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.md"
            path.write_text(bypass, encoding="utf-8")
            for extra in (["--submission", SAMPLES / "request_ok.json"],
                          ["--work-report"]):
                code, result = run(HERE / "check_report.py",
                                   SAMPLES / "control_ok.json", path, *extra)
                self.assertEqual(code, 1, result)
                self.assertIn("unregistered_number_in_conclusion", codes(result))
                self.assertFalse(result["submission_checks_passed"])

    def test_work_report_alone_is_not_formal(self):
        code, result = run(HERE / "check_report.py", SAMPLES / "control_ok.json",
                           SAMPLES / "report_ok.md", "--work-report")
        self.assertEqual(code, 0, result)
        self.assertFalse(result["formal_submission_check"])
        self.assertFalse(result["submission_checks_passed"])
        self.assertEqual(result["check_scope"], "work_report_only_not_formal")
        self.assertIn("正式な提出検査ではありません", result["notice"])

    def test_tampered_rules_are_invalid_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "invoice-check"
            shutil.copytree(PACK, dest)
            rules = dest / "検査" / "機械検査" / "invoice_rules.json"
            rules.write_text(rules.read_text(encoding="utf-8") + "\n",
                             encoding="utf-8")
            code, result = run(dest / "検査" / "機械検査" / "check_report.py",
                               dest / "検査" / "サンプル" / "control_ok.json",
                               dest / "検査" / "サンプル" / "report_ok.md",
                               "--submission",
                               dest / "検査" / "サンプル" / "request_ok.json")
            self.assertEqual(code, 2, result)
            self.assertEqual(result["status"], "invalid_input")

    def test_market_card_is_out_of_scope(self):
        control = json.loads((SAMPLES / "control_ok.json").read_text(encoding="utf-8"))
        control = copy.deepcopy(control)
        control["card_id"] = "MR-01"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "control.json"
            path.write_text(json.dumps(control, ensure_ascii=False), encoding="utf-8")
            code, result = run(HERE / "check_report.py", path,
                               SAMPLES / "report_ok.md", "--submission",
                               SAMPLES / "request_ok.json")
            self.assertEqual(code, 2, result)


if __name__ == "__main__":
    unittest.main()
