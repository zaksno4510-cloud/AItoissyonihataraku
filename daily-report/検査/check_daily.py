"""日報の出力検査（提出前チェック）。

書式定義は同じフォルダの format.json が単一の定義で、このプログラムは
それを読んで検査する。承認はしない。指摘を出すだけ。最後の判断と
確認は人間が行う。

使い方:
  python check_daily.py 日報.md
  python check_daily.py 日報.md --shokan-original 所感原文.txt
  python check_daily.py 日報.md --dict 名前辞書.json   # 端末ローカル実行のみ

見るもの:
- 見出し（## 項目）の不足・重複・順序・未知の見出し、各欄の空欄
- 未確認項目ごとの確認先の対応（項目ごとに「確認先：…」が必要）
- 伏せ字漏れの疑い（URL・メール・電話・郵便・通貨記号/金額・
  7桁口座番号形・長い数字列・辞書登録語・辞書未登録らしき固有名詞）
- 所感が原文と一致するか（--shokan-original 指定時）

検出メッセージには実値を出さない。種別と行番号だけを出す。
終了コード: 0=合格（指摘なし。承認ではない）, 1=不合格（指摘あり）,
2=入力不備（ファイル・書式定義・辞書が読めない等）。
検出は目安であり、漏れが無いことの保証にはならない。
"""
import argparse
import json
import re
import sys
from pathlib import Path

_TRANS = str.maketrans("０１２３４５６７８９－＠．／：￥＄",
                       "0123456789-@./:¥$")

LEAK_PATTERNS = [
    ("URL", re.compile(r"https?://[^\s)）\]」』>]+|www\.[^\s)）\]」』>]+")),
    ("メールアドレス",
     re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("郵便番号", re.compile(r"〒\s?\d{3}-\d{4}")),
    ("電話番号",
     re.compile(r"(?<!\d)0\d{1,4}-\d{1,4}-\d{3,4}(?!\d)"
                r"|(?<!\d)0\d{9,10}(?!\d)")),
    ("長い数字列",
     re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)|(?<!\d)\d{10,}(?!\d)")),
    ("通貨記号・金額",
     re.compile(r"[¥$€]\s?\d[\d,]*(?:\.\d+)?"
                r"|\d[\d,]*(?:\.\d+)?\s?(?:億円|万円|円|ドル|ユーロ)")),
    ("口座番号形（7桁）", re.compile(r"(?<![\d-])\d{7}(?![\d-])")),
]

# 辞書未登録らしき固有名詞の目安検出。
# 仮名（A社・担当者B・［…］）や一般語は対象にしない。
_COMPANY_OK = {"会社", "自社", "他社", "弊社", "当社", "本社", "支社",
               "各社", "同社", "両社", "全社"}
_PERSON_OK = {"お客", "皆", "担当者", "関係者", "参加者", "利用者", "責任者"}
PROPER_PATTERNS = [
    ("会社名らしき語",
     re.compile(r"(?:株式会社|有限会社|合同会社)[一-龥ァ-ヶーA-Za-z0-9]{2,}"
                r"|[一-龥ァ-ヶー]{2,}(?:株式会社|有限会社|合同会社)")),
    ("会社名らしき語", re.compile(r"([一-龥ァ-ヶー]{2,})社(?![一-龥])")),
    ("人名らしき語",
     re.compile(r"([一-龥]{2,4})(?:さん|氏|様|部長|課長|主任|先生|社長)")),
]

_PLACEHOLDER = re.compile(r"^[（(].*[）)]$|^(?:未記入|TODO|TBD|要記入)$")


def load_format():
    path = Path(__file__).resolve().parent / "format.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    sections = data["sections"]
    if not sections or any("name" not in s for s in sections):
        raise ValueError("bad format")
    return data


def load_dictionary(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("置換"), dict):
        data = data["置換"]
    if not isinstance(data, dict):
        raise ValueError("bad dictionary")
    return [k for k in data if isinstance(k, str) and k.strip()]


def parse_sections(lines, fmt):
    known = [s["name"] for s in fmt["sections"]]
    order, bodies, findings = [], {}, []
    current = None
    for lineno, line in enumerate(lines, 1):
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            name = m.group(1)
            if name not in known:
                findings.append(f"未知の見出し（{lineno}行目）: "
                                "書式定義に無い項目です")
                current = None
                continue
            if name in bodies:
                findings.append(f"見出しの重複: {name}（{lineno}行目）")
                current = name
                continue
            order.append(name)
            bodies[name] = []
            current = name
            continue
        if current is not None:
            bodies[current].append((lineno, line))
    for name in known:
        if name not in bodies:
            findings.append(f"欄が不足: {name}")
    expected = [n for n in known if n in bodies]
    if order != expected:
        findings.append("見出しの順序が書式定義と違います"
                        f"（正しい順: {' → '.join(known)}）")
    return bodies, findings


def body_text(entries):
    return "\n".join(line for _, line in entries).strip()


def check_empty(bodies, fmt, findings):
    none_text = fmt.get("none_text", "なし")
    for sec in fmt["sections"]:
        name = sec["name"]
        if name not in bodies:
            continue
        text = body_text(bodies[name])
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        substantive = [ln for ln in lines
                       if not _PLACEHOLDER.match(ln.lstrip("-・ "))]
        if not substantive:
            findings.append(f"欄が空欄: {name}")
        elif text == none_text and not sec.get("allow_none"):
            findings.append(f"欄が「{none_text}」のみ: {name}"
                            "（この欄は内容が必要です）")


def check_unconfirmed(bodies, fmt, findings):
    name = fmt["unconfirmed_section"]
    if name not in bodies:
        return
    text = body_text(bodies[name])
    if not text or text == fmt.get("none_text", "なし"):
        return
    label = fmt.get("confirmation_label", "確認先")
    undecided = fmt.get("confirmation_undecided", ["未定"])
    for lineno, line in bodies[name]:
        s = line.strip()
        if not s:
            continue
        if not re.match(r"^[-・*]\s*", s):
            findings.append(f"未確認項目の形式不正（{lineno}行目）: "
                            "1項目1行の箇条書きで書いてください")
            continue
        m = re.search(rf"{label}\s*[:：]\s*([^／/）)]+)", s)
        if not m or not m.group(1).strip():
            findings.append(f"未確認項目に確認先がありません（{lineno}行目）")
        elif m.group(1).strip() in undecided:
            findings.append(f"未確認項目の確認先が未定です（{lineno}行目）: "
                            "確認先を決めるまでは下書きとして扱ってください")


def check_leaks(lines, dictionary, findings):
    for lineno, raw in enumerate(lines, 1):
        line = raw.translate(_TRANS)
        for label, pat in LEAK_PATTERNS:
            if pat.search(line):
                findings.append(f"伏せ字漏れの疑い: {label}（{lineno}行目）")
        for term in dictionary:
            if term in raw:
                findings.append("伏せ字漏れの疑い: 辞書登録語"
                                f"（{lineno}行目）")
                break
        seen_labels = set()
        for label, pat in PROPER_PATTERNS:
            if label in seen_labels:
                continue
            hit = False
            for m in pat.finditer(line):
                stem = m.group(1) if m.groups() else None
                if stem and (stem in _COMPANY_OK or stem in _PERSON_OK
                             or stem.endswith("担当者")):
                    continue
                hit = True
                break
            if hit:
                seen_labels.add(label)
                findings.append(f"辞書未登録らしき固有名詞: {label}"
                                f"（{lineno}行目）"
                                "（仮名にするか、辞書登録を検討）")


def check_shokan(bodies, fmt, original, findings):
    name = fmt["shokan_section"]
    if name not in bodies:
        return
    if body_text(bodies[name]) != original.strip():
        findings.append("所感が原文と一致しません"
                        "（言い換え・要約をしていないか確認）")


def check(text, fmt, dictionary=(), shokan_original=None):
    lines = text.splitlines()
    bodies, findings = parse_sections(lines, fmt)
    check_empty(bodies, fmt, findings)
    check_unconfirmed(bodies, fmt, findings)
    check_leaks(lines, dictionary, findings)
    if shokan_original is not None:
        check_shokan(bodies, fmt, shokan_original, findings)
    return findings


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="日報の出力検査（承認はしません。指摘のみ）")
    parser.add_argument("report", help="日報ファイル（Markdown）")
    parser.add_argument("--shokan-original", default=None,
                        help="所感の原文ファイル（一致検査）")
    parser.add_argument("--dict", dest="dict_path", default=None,
                        help="端末ローカルの名前辞書JSON（登録語の残存検査）")
    args = parser.parse_args(argv)

    try:
        fmt = load_format()
    except (OSError, ValueError, KeyError):
        print("エラー: 書式定義（format.json）が読めません")
        return 2
    try:
        text = Path(args.report).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        print("エラー: 日報ファイルが読めません")
        return 2
    if not text.strip():
        print("エラー: 日報ファイルが空です")
        return 2
    dictionary = []
    if args.dict_path:
        try:
            dictionary = load_dictionary(args.dict_path)
        except (OSError, ValueError):
            print("エラー: 辞書ファイルが読めません")
            return 2
    shokan_original = None
    if args.shokan_original:
        try:
            shokan_original = Path(
                args.shokan_original).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            print("エラー: 所感原文ファイルが読めません")
            return 2

    findings = check(text, fmt, dictionary, shokan_original)
    if not findings:
        print("検査結果: 合格（指摘なし。承認ではありません。"
              "最後の確認は人間が行ってください）")
        return 0
    print("検査結果: 不合格（確認が必要な項目があります）")
    for f in findings:
        print(f"- {f}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
