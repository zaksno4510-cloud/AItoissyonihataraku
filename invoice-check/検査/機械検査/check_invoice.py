"""請求照合専用照合器。

請求・発注・納品の構造化入力JSONを突き合わせ、明細差異・税計算・
重複請求・未検収・口座変更・期限超過を検出する。
支払い・銀行登録・外部送信の機能はない。口座はハッシュ比較のみで、
口座番号そのものは受け取らず、出力にも出さない。

終了コード: 0=合格（警告のみ含む） / 1=不一致・停止（要確認） / 2=入力不備
入力形式は 検査/README.md と 検査/サンプル/ の正例を参照。
"""
import argparse
import json
import re
import sys
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from pathlib import Path

HASH_RE = re.compile(r"^(?:sha256:)?[0-9a-fA-F]{64}$")
UNREADABLE = {"", "不明", "未確認", "判読不能", "unreadable", "unknown", "null", "none", "-"}
ROUNDING = {
    "floor": ROUND_FLOOR, "切り捨て": ROUND_FLOOR, "切捨て": ROUND_FLOOR,
    "half_up": ROUND_HALF_UP, "四捨五入": ROUND_HALF_UP,
    "ceil": ROUND_CEILING, "ceiling": ROUND_CEILING, "切り上げ": ROUND_CEILING, "切上げ": ROUND_CEILING,
}
ROUNDING_UNIT = {
    "line": "line", "明細単位": "line", "明細": "line",
    "subtotal_by_tax_group": "subtotal_by_tax_group", "合計単位": "subtotal_by_tax_group",
    "税区分別合計単位": "subtotal_by_tax_group", "合計": "subtotal_by_tax_group",
}
PRICE_BASIS = {"tax_exclusive": "tax_exclusive", "税抜": "tax_exclusive",
               "tax_inclusive": "tax_inclusive", "税込": "tax_inclusive"}
TOLERANCE_FIELDS = {"quantity", "unit_price", "amount", "tax", "total"}


class InputDefect(Exception):
    """入力不備（終了コード2）。実値はメッセージに含めない。"""


class Checker:
    def __init__(self, data):
        if not isinstance(data, dict):
            raise InputDefect("入力はJSONオブジェクトでなければなりません。")
        self.data = data
        self.issues = []      # severity=stop
        self.warnings = []    # severity=warning
        self.tolerances = {}  # field -> Decimal（承認済みのみ）

    # ---------- 出力 ----------
    def stop(self, code, message, *, line_id=None, field=None, expected=None, actual=None):
        row = {"code": code, "severity": "stop", "message": message}
        if line_id is not None:
            row["line_id"] = line_id
        if field is not None:
            row["field"] = field
        if expected is not None:
            row["expected"] = str(expected)
        if actual is not None:
            row["actual"] = str(actual)
        self.issues.append(row)

    def warn(self, code, message, *, line_id=None, field=None):
        row = {"code": code, "severity": "warning", "message": message}
        if line_id is not None:
            row["line_id"] = line_id
        if field is not None:
            row["field"] = field
        self.warnings.append(row)

    # ---------- 基本検証 ----------
    @staticmethod
    def text(value):
        return value.strip() if isinstance(value, str) and value.strip() else None

    def required_text(self, container, key, label, *, line_id=None):
        """欠落・判読不能は停止（終了コード1）。型違いは入力不備（2）。"""
        value = container.get(key) if isinstance(container, dict) else None
        if value is not None and not isinstance(value, str):
            raise InputDefect(f"{label} は文字列でなければなりません。")
        if value is None or value.strip().lower() in UNREADABLE or value.strip() in UNREADABLE:
            self.stop("missing_or_unreadable",
                      f"{label} が欠落しているか読み取れません。原資料を確認して入力してください。",
                      line_id=line_id, field=key)
            return None
        return value.strip()

    def required_number(self, container, key, label, *, line_id=None):
        value = container.get(key) if isinstance(container, dict) else None
        if value is None or (isinstance(value, str) and
                              (value.strip().lower() in UNREADABLE or value.strip() in UNREADABLE)):
            self.stop("missing_or_unreadable",
                      f"{label} が欠落しているか読み取れません。原資料を確認して入力してください。",
                      line_id=line_id, field=key)
            return None
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise InputDefect(f"{label} は数値または数値文字列でなければなりません。")
        try:
            number = Decimal(str(value).replace(",", ""))
        except InvalidOperation:
            raise InputDefect(f"{label} の数値形式が不正です。")
        if not number.is_finite():
            raise InputDefect(f"{label} の数値形式が不正です。")
        return number

    def optional_number(self, container, key, label, *, line_id=None):
        if not isinstance(container, dict) or container.get(key) is None:
            return None
        return self.required_number(container, key, label, line_id=line_id)

    @staticmethod
    def parse_date(value, label):
        if not isinstance(value, str):
            raise InputDefect(f"{label} は YYYY-MM-DD 形式の文字列でなければなりません。")
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise InputDefect(f"{label} の日付形式が不正です（YYYY-MM-DD）。")

    def section(self, key, label):
        value = self.data.get(key)
        if value is None:
            self.stop("missing_or_unreadable",
                      f"{label} が入力されていません。原資料を確認して入力してください。", field=key)
            return {}
        if not isinstance(value, dict):
            raise InputDefect(f"{label} はオブジェクトでなければなりません。")
        return value

    def lines_of(self, section, label):
        rows = section.get("lines")
        if rows is None:
            self.stop("missing_or_unreadable",
                      f"{label}の明細が入力されていません。原資料を確認して入力してください。",
                      field="lines")
            return {}
        if not isinstance(rows, list) or not rows:
            raise InputDefect(f"{label}の明細は1件以上の配列でなければなりません。")
        result = {}
        for row in rows:
            if not isinstance(row, dict):
                raise InputDefect(f"{label}の明細はオブジェクトでなければなりません。")
            line_id = self.required_text(row, "line_id", f"{label}の明細ID")
            if line_id is None:
                continue
            if line_id in result:
                self.stop("duplicate_line_id",
                          f"{label}に同じ明細IDが複数あります。原資料を確認してください。",
                          line_id=line_id, field="line_id")
                continue
            result[line_id] = row
        return result

    # ---------- 許容差 ----------
    def load_tolerances(self):
        rows = self.data.get("tolerances", [])
        if rows is None:
            rows = []
        if not isinstance(rows, list):
            raise InputDefect("tolerances は配列でなければなりません。")
        for row in rows:
            if not isinstance(row, dict):
                raise InputDefect("tolerances の要素はオブジェクトでなければなりません。")
            field = row.get("field")
            if field not in TOLERANCE_FIELDS:
                raise InputDefect("tolerances.field が不正です。")
            amount = self.required_number(row, "max_abs_diff", "許容差の上限", )
            approved_by = self.text(row.get("approved_by"))
            reason = self.text(row.get("reason"))
            approval_ref = self.text(row.get("approval_ref"))
            if amount is None:
                continue
            if amount < 0:
                raise InputDefect("許容差の上限は0以上でなければなりません。")
            if not (approved_by and reason and approval_ref):
                # 人間承認済みで理由のある記録がない許容差は有効にしない。
                self.stop("tolerance_unapproved",
                          "許容差に人間承認者・理由・承認記録の参照がそろっていないため、"
                          "許容差は適用しません。承認記録を示してください。",
                          field=field)
                continue
            if field in self.tolerances:
                raise InputDefect("同じ項目の許容差が複数あります。")
            self.tolerances[field] = amount

    def within_tolerance(self, field, diff, line_id):
        limit = self.tolerances.get(field)
        if limit is not None and abs(diff) <= limit and diff != 0:
            self.warn("tolerance_applied",
                      "差異が人間承認済みの許容差の範囲内のため、警告として記録します。",
                      line_id=line_id, field=field)
            return True
        return diff == 0

    def compare_number(self, field, label, expected, actual, line_id, code):
        if expected is None or actual is None:
            return False
        diff = actual - expected
        if diff == 0:
            return True
        if self.within_tolerance(field, diff, line_id):
            return True
        self.stop(code, f"{label}が一致しません。原資料を確認してください。",
                  line_id=line_id, field=field, expected=expected, actual=actual)
        return False

    # ---------- 税ルール ----------
    def tax_rule(self):
        rule = self.data.get("tax_rule")
        if rule is not None and not isinstance(rule, dict):
            raise InputDefect("tax_rule はオブジェクトでなければなりません。")
        rule = rule or {}
        rounding_raw = self.text(rule.get("rounding"))
        unit_raw = self.text(rule.get("unit"))
        basis_raw = self.text(rule.get("price_basis"))
        rounding = ROUNDING.get(rounding_raw) if rounding_raw else None
        unit = ROUNDING_UNIT.get(unit_raw) if unit_raw else None
        basis = PRICE_BASIS.get(basis_raw) if basis_raw else None
        if rounding_raw and rounding is None:
            raise InputDefect("tax_rule.rounding は 切り捨て／四捨五入／切り上げ のいずれかです。")
        if unit_raw and unit is None:
            raise InputDefect("tax_rule.unit は 明細単位／税区分別合計単位 のいずれかです。")
        if basis_raw and basis is None:
            raise InputDefect("tax_rule.price_basis は 税抜／税込 のいずれかです。")
        if rounding is None or unit is None or basis is None:
            # 未指定は推測せず停止して質問する。
            self.stop("tax_rule_unspecified",
                      "税の丸め方式（切り捨て／四捨五入／切り上げ）、丸め単位"
                      "（明細単位／税区分別合計単位）、単価が税抜か税込かが明示されていません。"
                      "会社の決まりを教えてください。未指定のまま税額は確定しません。",
                      field="tax_rule")
            return None
        return {"rounding": rounding, "unit": unit, "price_basis": basis}

    @staticmethod
    def round_money(value, rounding):
        return value.quantize(Decimal("1"), rounding=rounding)

    # ---------- 本体 ----------
    def run(self):
        data = self.data
        if data.get("schema_version") != 1:
            raise InputDefect("schema_version は 1 でなければなりません。")
        self.required_text(data, "case_id", "案件ID")
        as_of_raw = data.get("as_of_date")
        if as_of_raw is None:
            self.stop("missing_or_unreadable",
                      "照合基準日（as_of_date）が入力されていません。支払期限の判定に必要です。",
                      field="as_of_date")
            as_of = None
        else:
            as_of = self.parse_date(as_of_raw, "照合基準日")

        unreadable = data.get("unreadable_fields", [])
        if unreadable is None:
            unreadable = []
        if not isinstance(unreadable, list) or not all(isinstance(x, str) for x in unreadable):
            raise InputDefect("unreadable_fields は文字列の配列でなければなりません。")
        for name in unreadable:
            self.stop("missing_or_unreadable",
                      f"読み取れない項目があります（{name}）。原資料を確認してください。",
                      field=name)

        self.load_tolerances()
        rule = self.tax_rule()

        invoice = self.section("invoice", "請求書")
        order = self.section("purchase_order", "発注")
        delivery = self.section("delivery", "納品・受領記録")
        bank = self.section("bank_account", "振込先口座の確認記録")

        inv_source = self.required_text(invoice, "source_id", "請求書の原資料ID")
        self.required_text(order, "source_id", "発注の原資料ID")
        self.required_text(delivery, "source_id", "納品・受領記録の原資料ID")
        vendor_id = self.required_text(invoice, "vendor_id", "取引先ID")
        invoice_number = self.required_text(invoice, "invoice_number", "請求番号")
        currency = self.required_text(invoice, "currency", "請求通貨")
        for label, section in (("発注", order), ("納品・受領記録", delivery)):
            other_vendor = self.required_text(section, "vendor_id", f"{label}の取引先ID")
            if vendor_id and other_vendor and other_vendor != vendor_id:
                self.stop("vendor_mismatch", f"{label}の取引先IDが請求書と一致しません。",
                          field="vendor_id")
        order_currency = self.text(order.get("currency"))
        if currency and order_currency and order_currency != currency:
            self.stop("currency_mismatch", "発注の通貨が請求通貨と一致しません。", field="currency")

        due_raw = invoice.get("payment_due_date")
        if due_raw is None:
            self.stop("missing_or_unreadable",
                      "支払期限が入力されていません。請求書を確認してください。",
                      field="payment_due_date")
        else:
            due = self.parse_date(due_raw, "支払期限")
            if as_of is not None and due < as_of:
                self.warn("payment_deadline_overdue",
                          "支払期限を過ぎています。人間が支払い可否と遅延の扱いを判断してください。",
                          field="payment_due_date")

        inv_lines = self.lines_of(invoice, "請求書")
        order_lines = self.lines_of(order, "発注")
        delivery_lines = self.lines_of(delivery, "納品・受領記録")

        # 明細突合と税集計の材料
        tax_groups = {}   # (tax_category, tax_rate) -> {taxable, line_taxes[]}
        computed_subtotal = Decimal("0")
        computed_amount_total = Decimal("0")
        billed_order_lines = set()
        billed_delivery_lines = set()
        for line_id, row in inv_lines.items():
            qty = self.required_number(row, "quantity", "請求数量", line_id=line_id)
            price = self.required_number(row, "unit_price", "請求単価", line_id=line_id)
            line_currency = self.text(row.get("currency")) or currency
            if currency and line_currency and line_currency != currency:
                self.stop("currency_mismatch", "明細の通貨が請求通貨と一致しません。",
                          line_id=line_id, field="currency")
            tax_category = self.required_text(row, "tax_category", "税区分", line_id=line_id)
            tax_rate = self.required_number(row, "tax_rate", "税率", line_id=line_id)
            if tax_rate is not None and not (Decimal("0") <= tax_rate < Decimal("1")):
                raise InputDefect("税率は0以上1未満の割合（例: 0.10）でなければなりません。")
            if qty is not None and qty < 0:
                self.stop("negative_quantity", "請求数量が負です。返品・訂正の扱いを確認してください。",
                          line_id=line_id, field="quantity")
            if price is not None and price < 0:
                self.stop("negative_unit_price", "請求単価が負です。原資料を確認してください。",
                          line_id=line_id, field="unit_price")

            order_line_id = self.required_text(row, "order_line_id", "対応する発注明細ID",
                                               line_id=line_id)
            delivery_line_id = self.required_text(row, "delivery_line_id",
                                                  "対応する納品明細ID", line_id=line_id)
            order_row = order_lines.get(order_line_id) if order_line_id else None
            delivery_row = delivery_lines.get(delivery_line_id) if delivery_line_id else None
            if order_line_id and order_row is None:
                self.stop("unmatched_invoice_line",
                          "発注にない明細が請求されています（過剰請求の疑い）。発注を確認してください。",
                          line_id=line_id, field="order_line_id")
            if delivery_line_id and delivery_row is None:
                self.stop("unmatched_invoice_line",
                          "納品・受領記録にない明細が請求されています。受領記録を確認してください。",
                          line_id=line_id, field="delivery_line_id")
            if order_line_id:
                billed_order_lines.add(order_line_id)
            if delivery_line_id:
                billed_delivery_lines.add(delivery_line_id)

            if order_row is not None:
                o_qty = self.required_number(order_row, "quantity", "発注数量",
                                             line_id=order_line_id)
                o_price = self.required_number(order_row, "unit_price", "発注単価",
                                               line_id=order_line_id)
                o_currency = self.text(order_row.get("currency")) or order_currency
                if line_currency and o_currency and o_currency != line_currency:
                    self.stop("currency_mismatch", "発注明細の通貨が請求明細と一致しません。",
                              line_id=line_id, field="currency")
                o_category = self.required_text(order_row, "tax_category", "発注の税区分",
                                                line_id=order_line_id)
                o_rate = self.required_number(order_row, "tax_rate", "発注の税率",
                                              line_id=order_line_id)
                if tax_category and o_category and o_category != tax_category:
                    self.stop("tax_category_mismatch", "税区分が発注と一致しません。",
                              line_id=line_id, field="tax_category")
                if tax_rate is not None and o_rate is not None and o_rate != tax_rate:
                    self.stop("tax_rate_mismatch", "税率が発注と一致しません。",
                              line_id=line_id, field="tax_rate",
                              expected=o_rate, actual=tax_rate)
                self.compare_number("unit_price", "単価", o_price, price, line_id,
                                    "unit_price_difference")
                if qty is not None and o_qty is not None and qty > o_qty:
                    if not self.within_tolerance("quantity", qty - o_qty, line_id):
                        self.stop("quantity_exceeds_order",
                                  "請求数量が発注数量を超えています（過剰請求の疑い）。",
                                  line_id=line_id, field="quantity",
                                  expected=o_qty, actual=qty)

            if delivery_row is not None:
                receipt = self.required_text(delivery_row, "receipt_status", "受領状態",
                                             line_id=delivery_line_id)
                acceptance = self.required_text(delivery_row, "acceptance_status", "検収状態",
                                                line_id=delivery_line_id)
                received = self.required_number(delivery_row, "received_quantity", "受領数量",
                                                line_id=delivery_line_id)
                accepted = self.required_number(delivery_row, "accepted_quantity", "検収済み数量",
                                                line_id=delivery_line_id)
                if receipt is not None and receipt not in ("received", "partial", "not_received"):
                    raise InputDefect("受領状態は received／partial／not_received のいずれかです。")
                if acceptance is not None and acceptance not in (
                        "accepted", "partially_accepted", "pending", "not_accepted", "rejected"):
                    raise InputDefect("検収状態の値が不正です。")
                if receipt == "not_received" or acceptance in ("pending", "not_accepted", "rejected"):
                    self.stop("not_accepted",
                              "未受領または未検収の明細が請求されています。検収が済むまで止めてください。",
                              line_id=line_id, field="acceptance_status")
                if qty is not None and accepted is not None:
                    self.compare_number("quantity", "請求数量と検収済み数量", accepted, qty,
                                        line_id, "quantity_difference")
                if accepted is not None and received is not None and accepted > received:
                    self.stop("accepted_exceeds_received",
                              "検収済み数量が受領数量を超えています。受領記録を確認してください。",
                              line_id=line_id, field="accepted_quantity",
                              expected=received, actual=accepted)

            # 明細金額と税集計
            if qty is None or price is None or tax_category is None or tax_rate is None:
                continue
            amount = qty * price
            stated_amount = self.optional_number(row, "amount", "明細金額（記載値）",
                                                 line_id=line_id)
            if stated_amount is not None:
                self.compare_number("amount", "明細金額", amount, stated_amount, line_id,
                                    "line_amount_difference")
            if rule is None:
                continue
            if rule["price_basis"] == "tax_inclusive":
                taxable = amount / (Decimal("1") + tax_rate)
                line_tax_raw = amount - taxable
            else:
                taxable = amount
                line_tax_raw = taxable * tax_rate
            computed_subtotal += taxable
            computed_amount_total += amount
            group = tax_groups.setdefault((tax_category, tax_rate),
                                          {"taxable": Decimal("0"), "line_taxes": []})
            group["taxable"] += taxable
            group["line_taxes"].append(line_tax_raw)

        # 未請求（検収済みだが請求されていない発注明細）は警告
        for order_line_id in order_lines:
            if order_line_id not in billed_order_lines:
                self.warn("unbilled_order_line",
                          "請求されていない発注明細があります。未請求か、今回の請求範囲外か確認してください。",
                          line_id=order_line_id, field="order_line_id")

        summary = self.check_tax_and_totals(invoice, rule, tax_groups, computed_subtotal, currency, computed_amount_total)
        self.check_duplicates(vendor_id, invoice_number, inv_lines)
        self.check_bank_account(invoice, bank)
        return summary

    def check_tax_and_totals(self, invoice, rule, tax_groups, computed_subtotal, currency, computed_amount_total):
        stated_subtotal = self.optional_number(invoice, "stated_subtotal_excl_tax",
                                               "小計（税抜・記載値）")
        stated_total = self.optional_number(invoice, "stated_total_incl_tax",
                                            "合計（税込・記載値）")
        if stated_total is None:
            self.stop("missing_or_unreadable",
                      "請求合計（税込・記載値）が入力されていません。請求書を確認してください。",
                      field="stated_total_incl_tax")
        if rule is None:
            return {"currency": currency, "computed": None,
                    "note": "税ルール未指定のため税額・合計は確定していません。"}
        computed_tax = {}
        total_tax = Decimal("0")
        for (category, rate), group in sorted(tax_groups.items(),
                                              key=lambda item: (item[0][0], item[0][1])):
            if rule["unit"] == "line":
                tax = sum((self.round_money(t, rule["rounding"]) for t in group["line_taxes"]),
                          Decimal("0"))
            else:
                tax = self.round_money(group["taxable"] * rate, rule["rounding"])
            computed_tax[(category, rate)] = {"taxable_amount": group["taxable"],
                                              "tax_amount": tax}
            total_tax += tax
        if rule["price_basis"] == "tax_inclusive":
            # 税込単価では合計は明細金額の合計、小計（税抜）は合計から税額を引いた値。
            computed_total = computed_amount_total
            computed_subtotal = computed_total - total_tax
        else:
            computed_total = computed_subtotal + total_tax
        if stated_subtotal is not None:
            self.compare_number("amount", "小計（税抜）",
computed_subtotal,
                                stated_subtotal, None, "subtotal_difference")
        # 記載された税区分別税額との照合
        stated_groups = invoice.get("stated_tax_by_category")
        if stated_groups is None:
            self.stop("missing_or_unreadable",
                      "税区分別の税額（記載値）が入力されていません。請求書を確認してください。",
                      field="stated_tax_by_category")
            stated_groups = []
        if not isinstance(stated_groups, list):
            raise InputDefect("stated_tax_by_category は配列でなければなりません。")
        seen = set()
        for row in stated_groups:
            if not isinstance(row, dict):
                raise InputDefect("stated_tax_by_category の要素はオブジェクトでなければなりません。")
            category = self.required_text(row, "tax_category", "税区分（記載値）")
            rate = self.required_number(row, "tax_rate", "税率（記載値）")
            taxable = self.optional_number(row, "taxable_amount", "課税対象額（記載値）")
            tax = self.required_number(row, "tax_amount", "税額（記載値）")
            if category is None or rate is None:
                continue
            key = (category, rate)
            if key in seen:
                self.stop("duplicate_tax_group", "同じ税区分・税率の記載が複数あります。",
                          field="stated_tax_by_category")
                continue
            seen.add(key)
            computed = computed_tax.get(key)
            if computed is None:
                self.stop("tax_group_unmatched",
                          "明細にない税区分・税率の税額が記載されています。",
                          field="stated_tax_by_category")
                continue
            if taxable is not None:
                self.compare_number("amount", "課税対象額", computed["taxable_amount"],
                                    taxable, None, "taxable_amount_difference")
            self.compare_number("tax", "税額", computed["tax_amount"], tax, None,
                                "tax_amount_difference")
        for key in computed_tax:
            if key not in seen:
                self.stop("tax_group_missing",
                          "明細にある税区分・税率の税額が記載されていません。",
                          field="stated_tax_by_category")
        if stated_total is not None:
            self.compare_number("total", "請求合計（税込）", computed_total, stated_total,
                                None, "total_difference")
        return {
            "currency": currency,
            "computed_subtotal_excl_tax": str(computed_subtotal),
            "computed_tax_by_category": [
                {"tax_category": category, "tax_rate": str(rate),
                 "taxable_amount": str(values["taxable_amount"]),
                 "tax_amount": str(values["tax_amount"])}
                for (category, rate), values in computed_tax.items()],
            "computed_total_incl_tax": str(computed_total),
        }

    def check_duplicates(self, vendor_id, invoice_number, inv_lines):
        past_keys = self.data.get("past_invoice_keys", [])
        if past_keys is None:
            past_keys = []
        if not isinstance(past_keys, list) or not all(isinstance(x, str) for x in past_keys):
            raise InputDefect("past_invoice_keys は文字列の配列でなければなりません。")
        past = self.data.get("past_invoices", [])
        if past is None:
            past = []
        if not isinstance(past, list):
            raise InputDefect("past_invoices は配列でなければなりません。")
        keys = set(past_keys)
        for row in past:
            if not isinstance(row, dict):
                raise InputDefect("past_invoices の要素はオブジェクトでなければなりません。")
            p_vendor = self.text(row.get("vendor_id"))
            p_number = self.text(row.get("invoice_number"))
            if not p_vendor or not p_number:
                raise InputDefect("past_invoices には vendor_id と invoice_number が必要です。")
            keys.add(f"{p_vendor}|{p_number}")
            line_keys = row.get("line_keys", [])
            if not isinstance(line_keys, list) or not all(
                    isinstance(x, str) for x in line_keys):
                raise InputDefect("past_invoices.line_keys は文字列の配列でなければなりません。")
            keys.update(line_keys)
            for line_id in row.get("line_ids", []) or []:
                if not isinstance(line_id, str):
                    raise InputDefect("past_invoices.line_ids は文字列の配列でなければなりません。")
                keys.add(f"{p_vendor}|{p_number}|{line_id}")
        if "past_invoice_keys" not in self.data and "past_invoices" not in self.data:
            self.stop("missing_or_unreadable",
                      "過去請求キーの一覧が入力されていません。二重請求を照合できません。"
                      "該当がなければ空配列を明示してください。",
                      field="past_invoice_keys")
            return
        if vendor_id and invoice_number:
            if f"{vendor_id}|{invoice_number}" in keys:
                self.stop("duplicate_invoice",
                          "同じ取引先・同じ請求番号が過去請求にあります（二重請求の疑い）。"
                          "支払い履歴を確認してください。",
                          field="invoice_number")
            for line_id in inv_lines:
                if f"{vendor_id}|{invoice_number}|{line_id}" in keys:
                    self.stop("duplicate_invoice_line",
                              "同じ明細キーが過去請求にあります（二重請求の疑い）。",
                              line_id=line_id, field="line_id")

    @staticmethod
    def account_hash(value, label):
        if value is None:
            return None
        if not isinstance(value, str) or not HASH_RE.match(value.strip()):
            # 口座番号そのものらしき値は受け取らない。実値は出さない。
            raise InputDefect(
                f"{label} は SHA-256 ハッシュ（64桁の16進数）でなければなりません。"
                "口座番号そのものは入力しないでください。")
        return value.strip().lower().removeprefix("sha256:")

    def check_bank_account(self, invoice, bank):
        invoice_hash = self.account_hash(invoice.get("bank_account_hash"),
                                         "請求書の振込先口座ハッシュ")
        if invoice_hash is None:
            self.stop("missing_or_unreadable",
                      "請求書の振込先口座ハッシュが入力されていません。口座番号ではなく"
                      "ハッシュで入力してください。",
                      field="bank_account_hash")
            return
        registered = self.account_hash(bank.get("registered_hash"), "登録済み口座ハッシュ")
        if registered is not None and registered == invoice_hash:
            return
        # 変更または新規口座: 別経路で確認済みの記録がなければ停止。
        confirmation = bank.get("change_confirmation")
        confirmed = False
        if isinstance(confirmation, dict):
            confirmed_hash = self.account_hash(confirmation.get("confirmed_hash"),
                                               "確認済み口座ハッシュ")
            confirmed = (
                confirmed_hash == invoice_hash
                and bool(self.text(confirmation.get("confirmed_by")))
                and bool(self.text(confirmation.get("method")))
                and bool(self.text(confirmation.get("reference"))))
        elif confirmation is not None:
            raise InputDefect("change_confirmation はオブジェクトまたは null でなければなりません。")
        if confirmed:
            self.warn("bank_account_changed_confirmed",
                      "振込先口座が登録済みと異なりますが、別経路での確認済み記録があります。"
                      "人間が最終確認をしてください。",
                      field="bank_account_hash")
        else:
            kind = "変更されています" if registered is not None else "新規で、登録済み記録がありません"
            self.stop("bank_account_change_unconfirmed",
                      f"振込先口座が{kind}。登録済みの連絡先など別の経路で本人確認し、"
                      "確認済み記録（確認者・方法・参照・確認した口座のハッシュ）を"
                      "入力するまで止めてください。",
                      field="bank_account_hash")


def check(data):
    checker = Checker(data)
    summary = checker.run()
    status = "fail" if checker.issues else "pass"
    return {
        "status": status,
        "exit_code": 1 if checker.issues else 0,
        "issues": checker.issues,
        "warnings": checker.warnings,
        "questions": [row["message"] for row in checker.issues],
        "summary": summary,
        "payment_executed": False,
        "note": "照合結果です。支払いの承認・実行は人間が行います。",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="請求・発注・納品の構造化入力JSONを照合します。"
                    "終了コード 0=合格 / 1=不一致・停止 / 2=入力不備。"
                    "支払い・銀行登録・外部送信は行いません。")
    parser.add_argument("input", type=Path, help="照合入力JSON")
    args = parser.parse_args(argv)
    try:
        data = json.loads(args.input.read_text(encoding="utf-8-sig"))
        result = check(data)
    except InputDefect as error:
        result = {"status": "invalid_input", "exit_code": 2, "detail": str(error),
                  "payment_executed": False}
    except (OSError, ValueError) as error:
        # JSONの構文エラー・ファイル不在。入力内容そのものは出さない。
        result = {"status": "invalid_input", "exit_code": 2,
                  "detail": f"入力を読み取れませんでした（{type(error).__name__}）。",
                  "payment_executed": False}
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
