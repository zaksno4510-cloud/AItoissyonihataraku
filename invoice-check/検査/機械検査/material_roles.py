
"""Classify a material for this task using supplied provenance and intended use."""
import argparse
import json
from pathlib import Path
import sys


def filled(value):
    return isinstance(value,str) and bool(value.strip())


def classify(item):
    if not isinstance(item,dict):
        return {"role":"ROLE_UNRESOLVED","reason":"資料情報が未確認"}
    if item.get("current_task_output") is True:
        return {"role":"CURRENT_OUTPUT","reason":"今回の作業で作った成果物"}
    provenance = all(filled(item.get(key)) for key in ("origin","document","revision","locator"))
    if item.get("current_task_output") is not False or not provenance or item.get("scope_confirmed") is not True:
        return {"role":"ROLE_UNRESOLVED","reason":"出所・所在・版・今回の成果物かどうか・対象案件の確認が必要"}
    use = item.get("purpose")
    if use=="reference" and item.get("authority") in ("approved","published") and item.get("verified") is True:
        return {"role":"REFERENCE","reason":"確認済みの出所と適用範囲がある参照資料"}
    if use=="review":
        return {"role":"REVIEW_TARGET","reason":"内容を照合する対象"}
    if use=="context":
        return {"role":"WORK_CONTEXT","reason":"業務の背景情報"}
    return {"role":"ROLE_UNRESOLVED","reason":"利用目的または参照資料としての承認状態が未確認"}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("materials",type=Path)
    args=parser.parse_args()
    data=json.loads(args.materials.read_text(encoding="utf-8-sig"))
    if not isinstance(data,list):
        parser.error("Input must be a list of materials")
    output=[{"id":item.get("id") if isinstance(item,dict) else None,**classify(item)} for item in data]
    sys.stdout.buffer.write((json.dumps(output,ensure_ascii=False,indent=2)+"\n").encode("utf-8"))

if __name__=="__main__":
    main()

