"""日報パックの受入試験（架空サンプルだけを使う）。

使い方: python 受入試験.py
各ケースのコマンド・終了コード・判定を表示する。
検出メッセージやマスク結果に架空の機密値が残っていないことも確認する
（値そのものはこのスクリプトの出力に出さない）。
終了コード: 0=全ケース合格, 1=不合格ケースあり
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAMPLE = HERE / "サンプル"

# 架空の機密値（サンプルに含まれるもの）。出力に残っていたら不合格。
SECRETS = ["架空商事", "架空太郎", "090-0000-0000",
           "sample@example.invalid", "example.invalid",
           "¥12,300", "1234567", "〒100-0000", "3万円"]


def run(args, stdin=None):
    proc = subprocess.run([sys.executable] + args, input=stdin,
                          capture_output=True, text=True, cwd=HERE)
    return proc.returncode, proc.stdout, proc.stderr


def main():
    cases = []

    def case(name, args, expect_code, stdin=None, forbid_secrets=False,
             require=(), forbid=()):
        code, out, err = run(args, stdin)
        ok = code == expect_code
        if forbid_secrets and any(s in out + err for s in SECRETS):
            ok = False
        if any(r not in out for r in require):
            ok = False
        if any(f in out + err for f in forbid):
            ok = False
        cases.append(ok)
        print(f"{'合格' if ok else '不合格'}: {name} "
              f"[python {' '.join(args)}] 終了コード={code}"
              f"（期待 {expect_code}）")

    case("正例は合格",
         ["check_daily.py", "サンプル/正例.md",
          "--shokan-original", "サンプル/所感原文サンプル.txt"], 0)
    case("見出しのみは不合格",
         ["check_daily.py", "サンプル/異常例_見出しのみ.md"], 1)
    case("空欄・未記入は不合格",
         ["check_daily.py", "サンプル/異常例_空欄.md"], 1)
    case("複数未確認で確認先1件欠落は不合格",
         ["check_daily.py", "サンプル/異常例_確認先欠落.md"], 1)
    case("機密値混入は不合格で、実値がメッセージに出ない",
         ["check_daily.py", "サンプル/異常例_機密値混入.md"], 1,
         forbid_secrets=True)
    case("順序違い・見出し重複は不合格",
         ["check_daily.py", "サンプル/異常例_順序と重複.md"], 1)
    case("存在しないファイルは入力不備",
         ["check_daily.py", "サンプル/存在しない.md"], 2)
    case("所感が原文と違うと不合格",
         ["check_daily.py", "サンプル/異常例_確認先欠落.md",
          "--shokan-original", "サンプル/所感原文サンプル.txt"], 1)
    case("マスクCLIで辞書語・連絡先・金額・口座番号形が置換される",
         ["mask_input.py", "--dict", "名前辞書サンプル.json",
          "サンプル/マスク入力サンプル.txt"], 0,
         forbid_secrets=True,
         require=("A社", "担当者B", "［電話番号］", "［メールアドレス］",
                  "［URL］", "［金額］", "［口座番号］", "2026-12-18"))
    case("マスクCLIは標準入力でも動く",
         ["mask_input.py", "--dict", "名前辞書サンプル.json"], 0,
         stdin="架空工業の件、金額は5万円。\n",
         forbid_secrets=True, require=("C社", "［金額］"))
    case("マスクCLIの辞書が読めなければ入力不備",
         ["mask_input.py", "--dict", "存在しない.json",
          "サンプル/マスク入力サンプル.txt"], 2,
         forbid_secrets=True)

    passed = sum(cases)
    print(f"受入試験: {passed}/{len(cases)} 合格")
    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
