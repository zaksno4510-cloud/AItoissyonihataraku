"""同梱の請求照合ルールが配布時の内容と一致するかを確認する。

請求照合パック単体で動く。配布外のカタログには依存しない。
終了コード: 0=一致 / 2=欠落・改変・入力不備
"""
import json
import sys

import fixed_checks


def main():
    try:
        rules, digest = fixed_checks.load_rules()
        plan = fixed_checks.prepare("invoice-check")["plan"]
    except (ValueError, OSError) as error:
        sys.stdout.buffer.write((json.dumps(
            {"status": "invalid_input", "detail": str(error)},
            ensure_ascii=False) + "\n").encode("utf-8"))
        return 2
    result = {
        "status": "invoice_rules_match",
        "pack": rules["pack"],
        "rules_sha256": digest,
        "fixed_check_count": len(plan["checks"]),
        "fixed_checks": plan["checks"],
    }
    sys.stdout.buffer.write(
        (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
