"""Company-manual consistency: explicitly out of scope for this pack.

The standalone research pack does not bundle a company manual, its
baseline cards, or a release record, so it cannot verify them.  This
module never reports a pass: verify() always returns usable=False with
status "not_in_scope_standalone".  Callers that were not asked to check
a company manual must say so in their output instead of treating the
absence as a successful check.
"""
import argparse
import json
import sys

GUIDANCE = ("会社専用手順書の照合はこの単体パックの対象外です。"
            "照合済みとして扱わず、会社ルールを使う場合は元の配布物と確認記録で照合してください。")


def verify(folder=None, card=None, expected=None):
    return {"status": "not_in_scope_standalone", "usable": False,
            "changed_cards": None, "guidance": GUIDANCE}


def main():
    parser = argparse.ArgumentParser(description=GUIDANCE)
    parser.add_argument("--company-dir", help="対象外のため、指定しても照合は行いません")
    parser.add_argument("--card")
    args = parser.parse_args()
    result = verify(args.company_dir, args.card)
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode())
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
