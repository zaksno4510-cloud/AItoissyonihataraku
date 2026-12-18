"""Check the generated pair. Fingerprints detect drift, not author identity."""
from pathlib import Path
from hashlib import sha256
import json
import re

HOME = Path(__file__).resolve().parents[1]
BASE = HOME / "業務本体/config/workflow_cards.json"
HUMAN = "会社専用マニュアル.html"
AI = "company_workflow_cards.json"
GUIDE = "AI用業務動線.md"
REVIEW = "review_record.json"
INDEX = "company_manifest.json"
NAMES = (HUMAN, AI, GUIDE, REVIEW, INDEX)
REMAKE = "会社用手順書の組合せを確認できません。該当する会社ルールは使わず、元資料と確認記録を照合して人用とAI用を一緒に再生成してください。影響を受けない作業は続けられます。"


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return sha256(value).hexdigest()


def snapshot(folder):
    data = json.loads((folder/AI).read_bytes())
    cards = data.pop("cards")
    original = BASE.read_bytes()
    ids = [x["id"] for x in json.loads(original)["cards"]]
    if [x["id"] for x in cards] != ids:
        raise ValueError("業務一覧または順序が異なります。")
    page = (folder/HUMAN).read_bytes()
    sections = re.split(b"(<section>.*?</section>)",page,flags=re.S)
    if len(sections) != len(cards)*2+1:
        raise ValueError("人用の業務区分を識別できません。")
    return {
        "schema":1, "base":digest(original),
        "release":json.loads((HOME/"RELEASE.json").read_bytes())["product_version"],
        "common":digest(data),
        "guide":digest((folder/GUIDE).read_bytes()),
        "review":digest((folder/REVIEW).read_bytes()),
        "layout":digest([digest(s) for s in sections[::2]]),
        "workflows":{c["id"]:{"human":digest(section),"ai":digest(c)}
                     for c,section in zip(cards,sections[1::2])}}


def seal(folder):
    state = snapshot(folder)
    state["pair_id"] = digest(state)
    with (folder/INDEX).open("x", encoding="utf8") as stream:
        json.dump(state,stream,ensure_ascii=False,indent=2)


def locate(explicit=None):
    if explicit is not None:
        return Path(explicit)
    paths = [HOME, HOME/"company_out", HOME.parent/"company_out",
             HOME/"業務本体/company_overlay/company_out"]
    found = [p for p in paths if any((p/n).is_file() for n in NAMES)]
    if len(found)>1:
        raise ValueError("会社用の手順書が複数あります。対象のフォルダーを指定してください。")
    return found[0] if found else None


def verify(folder=None, card=None, expected=None):
    try:
        root = locate(folder)
        if root is None and expected is None:
            return {"status":"base_only","usable":True}
        if root is None:
            raise ValueError("登録済みの会社用手順書がありません。")
        saved = json.loads((root/INDEX).read_bytes())
        token = saved.pop("pair_id")
        if digest(saved)!=token or (expected is not None and expected!=token):
            raise ValueError("会社用の版または照合記録が一致しません。")
        live = snapshot(root)
        before = saved.pop("workflows")
        now = live.pop("workflows")
        if live!=saved or set(before)!=set(now):
            raise ValueError("共通の手順、確認記録、製品版または構成が異なります。")
        changed = [key for key in now if before[key]!=now[key]]
        applicable = card is None or card in now
        usable = (card in now and card not in changed) if card else not changed
        result = {"status":"company_drift" if changed else "pair_matches",
                  "changed_cards":changed,"pair_id":token,"usable":usable}
        if not applicable:
            result.update(status="outside_company_cards",usable=True)
        if changed:
            result["guidance"] = REMAKE
        return result
    except (ValueError, KeyError, TypeError, AttributeError, OSError, IndexError) as exc:
        return {"status":"company_unverified","usable":False,"changed_cards":None,
                "guidance":REMAKE, "reason":str(exc)}

