"""入力前マスクCLI（端末ローカル実行用）。

AIに渡す前のテキストから、辞書語・メール・電話・URL・口座番号形・
通貨金額などを仮名／伏せ字に置換して標準出力に出す。

使い方:
  python mask_input.py --dict 名前辞書.json 入力.txt > 伏せ済み.txt
  cat 入力.txt | python mask_input.py --dict 名前辞書.json > 伏せ済み.txt
  python mask_input.py 入力.txt > 伏せ済み.txt   # 辞書なし（パターンのみ）

辞書JSONの形（実名→仮名）。次のどちらでもよい:
  {"架空商事": "A社", "架空太郎": "担当者B"}
  {"置換": {"架空商事": "A社"}}

注意:
- 辞書ファイルは端末ローカルにだけ置き、AI・チャット・外部サービスに渡さない。
- 置換件数と種別だけを標準エラーに出す。実値はログ・エラーに出さない。
- これは検出漏れをゼロにする保証ではない。辞書に無い名前・文脈で特定できる
  情報・崩れた形の番号は残り得る。出力は人間が確認してから使う。
- チャットの音声入力など、既に外部へ送信された情報は、このCLIでは
  入力前秘匿化にならない。マスクは「外部へ送る前」にローカルで実行すること。

終了コード: 0=置換完了, 2=入力不備（ファイル・辞書が読めない等）
"""
import argparse
import json
import re
import sys
from pathlib import Path

# 全角数字・記号を半角に寄せてからパターン検出する（検出漏れ防止）。
# 置換対象でない部分の全角表記も半角化される点に注意（台帳用途では許容）。
_TRANS = str.maketrans("０１２３４５６７８９－＠．／：￥＄",
                       "0123456789-@./:¥$")

# (種別, パターン, 置換文字列) — 上から順に適用する。
# URL・メールを先に処理し、内部の数字列を二重に数えない。
PATTERNS = [
    ("URL", re.compile(r"https?://[^\s)）\]」』>]+|www\.[^\s)）\]」』>]+"),
     "［URL］"),
    ("メールアドレス",
     re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
     "［メールアドレス］"),
    ("郵便番号", re.compile(r"〒\s?\d{3}-\d{4}"), "［郵便番号］"),
    # 電話: ハイフン区切り、または 0 で始まる10〜11桁の連続数字
    ("電話番号",
     re.compile(r"(?<!\d)0\d{1,4}-\d{1,4}-\d{3,4}(?!\d)"
                r"|(?<!\d)0\d{9,10}(?!\d)"),
     "［電話番号］"),
    # カード番号形・長い数字列（区切りあり13〜19桁 / 連続10桁以上）
    ("長い数字列",
     re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)|(?<!\d)\d{10,}(?!\d)"),
     "［番号］"),
    # 通貨金額: 記号つき、または 円/万円/億円/ドル/ユーロ つき
    ("金額",
     re.compile(r"[¥$€]\s?\d[\d,]*(?:\.\d+)?"
                r"|\d[\d,]*(?:\.\d+)?\s?(?:億円|万円|円|ドル|ユーロ)"),
     "［金額］"),
    # 口座番号形: 独立した7桁（前後が数字・ハイフンでない）。
    # 日付（2026-12-18）や時刻は対象にならない。
    ("口座番号形（7桁）", re.compile(r"(?<![\d-])\d{7}(?![\d-])"),
     "［口座番号］"),
]


def load_dictionary(path):
    """辞書JSONを読む。失敗時は例外（実値は例外文に含めない）。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("置換"), dict):
        data = data["置換"]
    if not isinstance(data, dict):
        raise ValueError("dictionary must be a JSON object")
    table = {}
    for real, alias in data.items():
        if not isinstance(real, str) or not isinstance(alias, str):
            raise ValueError("dictionary entries must be strings")
        if real.strip() and alias.strip():
            table[real] = alias
    return table


def mask(text, dictionary):
    """(置換後テキスト, {種別: 件数}) を返す。実値は戻り値に含めない。"""
    counts = {}
    text = text.translate(_TRANS)
    # 辞書語は長い順に（部分一致の取りこぼし防止）。件数は種別のみ数える。
    for real in sorted(dictionary, key=len, reverse=True):
        n = text.count(real)
        if n:
            text = text.replace(real, dictionary[real])
            counts["辞書語"] = counts.get("辞書語", 0) + n
    for label, pat, repl in PATTERNS:
        text, n = pat.subn(repl, text)
        if n:
            counts[label] = counts.get(label, 0) + n
    return text, counts


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="入力前マスク: 辞書語・連絡先・番号・金額を伏せて標準出力へ")
    parser.add_argument("input", nargs="?", default="-",
                        help="入力ファイル（省略または - で標準入力）")
    parser.add_argument("--dict", dest="dict_path", default=None,
                        help="端末ローカルの名前辞書JSON（AIに渡さない）")
    parser.add_argument("--quiet", action="store_true",
                        help="標準エラーへの件数表示を止める")
    args = parser.parse_args(argv)

    dictionary = {}
    if args.dict_path:
        try:
            dictionary = load_dictionary(args.dict_path)
        except (OSError, ValueError):
            print("エラー: 辞書ファイルが読めません（形式を確認してください）",
                  file=sys.stderr)
            return 2
    try:
        if args.input == "-":
            text = sys.stdin.read()
        else:
            text = Path(args.input).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        print("エラー: 入力が読めません", file=sys.stderr)
        return 2

    masked, counts = mask(text, dictionary)
    sys.stdout.write(masked)
    if not args.quiet:
        if counts:
            summary = "、".join(f"{k} {v}件" for k, v in counts.items())
            print(f"伏せた項目: {summary}（実値は記録していません）",
                  file=sys.stderr)
        else:
            print("伏せた項目: なし（検出漏れが無い保証ではありません）",
                  file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
