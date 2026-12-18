"""Daily report check: required sections, unconfirmed leftovers, masking leaks.

Usage: python check_daily.py 日報.md
Exit 0 = no findings, 1 = findings (needs human review), 2 = bad input.
This check never approves a report. It only lists what a human should look at.
"""
import re
import sys
from pathlib import Path

REQUIRED = ["結論", "判断とその根拠", "使った資料・確認したこと",
            "未確認・明日に残ること", "所感", "確認のお願い"]
LEAK_PATTERNS = [
    ("電話番号らしき数字", re.compile(r"0\d{1,4}-\d{1,4}-\d{3,4}")),
    ("メールアドレス", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")),
    ("郵便番号", re.compile(r"〒\d{3}-\d{4}")),
    ("金額らしき表記", re.compile(r"\d[\d,]*\s*(円|万円|億円)")),
    ("長い数字列", re.compile(r"\d{10,}")),
]


def check(text):
    findings = []
    for name in REQUIRED:
        if name not in text:
            findings.append(f"欄が不足: {name}")
    if "翌日への引き継ぎ" not in text:
        findings.append("欄が不足: 翌日への引き継ぎ")
    if "未確認" in text and "確認先" not in text:
        findings.append("未確認があるが確認先が書かれていない")
    for label, pat in LEAK_PATTERNS:
        for m in pat.finditer(text):
            findings.append(f"伏せ字漏れの疑い: {label} ({m.group(0)[:20]})")
    return findings


def main(argv):
    if len(argv) != 2:
        print("使い方: python check_daily.py 日報.md")
        return 2
    path = Path(argv[1])
    if not path.is_file():
        print(f"ファイルが見つかりません: {path}")
        return 2
    findings = check(path.read_text(encoding="utf-8"))
    if not findings:
        print("検査結果: 指摘なし（承認ではありません。最後の確認は人間が行ってください）")
        return 0
    print("検査結果: 確認が必要な項目があります")
    for f in findings:
        print(f"- {f}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
