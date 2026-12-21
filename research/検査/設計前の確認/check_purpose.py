"""Purpose-confirmation record check for the research pack.

The SHA-256 digest only detects that the recorded purpose changed after
the approval record was written.  It does NOT prove that the named
approver is a real person, that they actually answered, or that the
locator points at a real message: the same AI could fabricate an
approver, a locator and a fresh digest.  Identity and authority must be
confirmed by the execution environment / a human, outside this check.
Every result therefore carries approval_identity_verified=False.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

NOTICE = ("ハッシュ照合は、承認記録を書いた後に目的の内容が変わっていないかを見る"
          "変更検出です。承認者本人が実際に承認したことは保証しません。")


def check(data, scope=None):
    def txt(x):
        return isinstance(x, str) and bool(x.strip())

    def need(ok):
        if not ok:
            raise ValueError("Invalid purpose record")

    need(isinstance(data, dict))
    for k in ("case_id", "version", "revision"):
        need(txt(data.get(k)))
    need(scope is None or scope == (data["case_id"], data["version"]))
    need(type(data.get("required")) is bool)
    if not data["required"]:
        return {"status": "not_required", "approval_identity_verified": False,
                "notice": NOTICE}
    origins = {"user", "interpretation", "proposal", "unknown"}

    def rows(key):
        items = data.get(key)
        need(isinstance(items, list) and bool(items))
        ids = set()
        for r in items:
            need(isinstance(r, dict) and txt(r.get("id")) and txt(r.get("label"))
                 and r.get("origin") in origins and r["id"] not in ids)
            ids.add(r["id"])
            details = r.get("details")
            need(isinstance(details, list) and bool(details))
            for x in details:
                need(isinstance(x, dict) and txt(x.get("label")) and txt(x.get("value"))
                     and x.get("origin") in origins)
        return ids

    ids = rows("objectives")
    rows("perspectives")
    for r in data["perspectives"]:
        refs = r.get("objective_ids")
        need(isinstance(refs, list) and bool(refs)
             and all(txt(x) and x in ids for x in refs) and txt(r.get("reason")))
    basis = {k: v for k, v in data.items() if k != "approval"}
    digest = hashlib.sha256(json.dumps(
        basis, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    a = data.get("approval")
    ok = (isinstance(a, dict)
          and all(a.get(k) == data[k] for k in ("case_id", "version", "revision"))
          and a.get("digest") == digest and a.get("kind") == "user_answer"
          and txt(a.get("by")) and txt(a.get("locator")))
    return {
        "status": "approval_record_digest_matches" if ok else "purpose_pending",
        "digest": digest,
        "approval_identity_verified": False,
        "notice": NOTICE,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="目的確認の記録とハッシュを照合します。" + NOTICE)
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    try:
        result = check(json.loads(args.input.read_text(encoding="utf-8-sig")))
    except (ValueError, TypeError, KeyError, OSError) as e:
        print(json.dumps({"status": "invalid_input", "reason": str(e),
                          "approval_identity_verified": False, "notice": NOTICE},
                         ensure_ascii=False))
        sys.exit(2)
    print(json.dumps(result, ensure_ascii=False))
    # 0 only when the digest matches; a pending purpose is not a pass.
    sys.exit(0 if result["status"] == "approval_record_digest_matches" else 1)
