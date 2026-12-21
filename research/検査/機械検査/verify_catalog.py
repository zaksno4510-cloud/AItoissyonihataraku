"""Verify the bundled research rules against their manifest.

Standalone scope: this checks only the research rules shipped in
rules/ (hash, version, card/check consistency).  It does not verify any
other business catalog, and company-manual consistency is out of scope
for this pack; asking for it fails explicitly instead of passing.
The hash detects change; it does not prove authorship or approval.
"""
import argparse
import json
from pathlib import Path
import sys

import fixed_checks


def check_rules(rules=None):
    rules = rules or fixed_checks.load_rules()
    return {
        "status": "rules_manifest_matches",
        "scope": "research_only",
        "version": rules["version"],
        "cards": sorted(rules["cards"]),
        "check_count": len(rules["checks"]),
        "rules_sha256": rules["_sha256"],
        "company_manual": "not_in_scope_standalone",
        "notice": "同梱した調べもの用ルールとマニフェストの照合です。"
                  "ハッシュ照合は変更検出であり、作成者・承認者の本人性を保証しません。",
    }


def main():
    parser = argparse.ArgumentParser(
        description="同梱した調べもの用ルールとマニフェストを照合します。")
    parser.add_argument("--card", help="確認したいカード（MR-01 / RESEARCH）")
    parser.add_argument("--company-dir", type=Path,
                        help="会社専用手順書の照合は単体パックの対象外です。指定すると不合格になります。")
    args = parser.parse_args()
    if args.company_dir is not None:
        sys.stdout.buffer.write((json.dumps(
            {"status": "not_in_scope_standalone",
             "reason": "会社専用手順書の照合はこの単体パックの対象外です。照合済みとして扱いません。"},
            ensure_ascii=False) + "\n").encode())
        sys.exit(1)
    try:
        rules = fixed_checks.load_rules()
        if args.card:
            fixed_checks.prepare(args.card, rules)
        result = check_rules(rules)
        if args.card:
            result["card"] = args.card
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as error:
        sys.stdout.buffer.write((json.dumps(
            {"status": "needs_review", "reason": str(error)}, ensure_ascii=False) + "\n").encode())
        sys.exit(1)
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode())


if __name__ == "__main__":
    main()
