"""Read-only checks of the recorded requirements for research work.

Purpose confirmation is mandatory in this pack: omitting
purpose_required or the purpose record leaves every work item at
purpose_pending instead of ready.  The purpose digest check detects
change only; it does not verify the approver's identity (see
check_purpose.py).
"""
import argparse
import json
from pathlib import Path
import sys
try:
    from .check_purpose import check as check_purpose
except ImportError:
    from check_purpose import check as check_purpose


PROTECTED_WORK = {"design", "estimate"}
WORK_KINDS = PROTECTED_WORK | {"research", "comparison", "routine"}
STATES = {"confirmed", "missing", "conflict", "delegated", "undecided", "not_required"}
HUMAN_SOURCES = {"user_answer", "approved_record"}


def has_text(value):
    return isinstance(value, str) and bool(value.strip())


def text(record, key):
    value = record.get(key)
    if not has_text(value):
        raise ValueError(f"{key} must be a nonempty string")
    return value


def index(rows):
    if not isinstance(rows, list):
        raise ValueError("Expected a list of records")
    records = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Each record must be an object")
        key = text(row, "id")
        if key in records:
            raise ValueError(f"Duplicate record: {key}")
        records[key] = row
    return records


def references(record, name, known):
    keys = record.get(name, [])
    if not isinstance(keys, list) or any(not has_text(key) or key not in known for key in keys):
        raise ValueError(f"Unknown or invalid reference in {name}")
    if len(set(keys)) != len(keys):
        raise ValueError(f"Duplicate reference in {name}")
    return keys


def check_answer(row):
    state = row.get("state")
    if state not in STATES:
        raise ValueError("Unknown requirement state")
    text(row, "label")
    text(row, "revision")
    if state not in {"confirmed", "delegated"}:
        return state

    source = row.get("source")
    allowed_sources = HUMAN_SOURCES if state == "confirmed" else {"user_answer"}
    if (not isinstance(source, dict) or source.get("kind") not in allowed_sources
            or not all(has_text(source.get(key)) for key in ("by", "locator"))):
        return "missing"
    if state == "confirmed":
        return "confirmed" if has_text(row.get("value")) else "missing"
    if not has_text(row.get("delegated_scope")):
        return "missing"
    if row.get("human_only") is True:
        return "missing"
    return "delegated" if has_text(row.get("value")) else "selection_pending"


def prerequisites(requirements):
    pending = {key: references(row, "ask_after", requirements) for key, row in requirements.items()}
    seen = set()
    while pending:
        ready = [key for key, dependencies in pending.items() if set(dependencies) <= seen]
        if not ready:
            raise ValueError("Requirement questions have a circular prerequisite")
        seen.update(ready)
        for key in ready:
            del pending[key]


def question_text(row):
    question = row.get("question")
    reason = row.get("impact")
    options = row.get("options", [])
    if row.get("state") == "delegated" and row.get("human_only") is True:
        return (f"{row['label']}は、権限のある担当者が確認できる回答か承認記録を示してください。",
                "この要件の確定には人の判断が必要です。", [])
    return (
        question if has_text(question) else f"{row['label']}について、確認できる内容を教えてください。",
        reason if has_text(reason) else "該当する仕事を進めるために必要です。",
        options if isinstance(options, list) and all(has_text(choice) for choice in options) else [],
    )


def consultation_questions(requirements, answers, work, results, required_questions, purpose):
    """Select optional questions for the guided intake; never change workflow status."""
    profile = json.loads(Path(__file__).with_name("聞き取り設定.json").read_text(encoding="utf-8-sig"))
    if profile["mode"] not in {"quick", "guided"}:
        raise ValueError("Unknown intake profile")
    if profile["mode"] == "quick" or required_questions or (purpose and purpose["status"] == "purpose_pending"):
        return []

    required = {key for item in work.values() for key in item.get("requires", [])}
    ready = {row["id"] for row in results if row["status"] == "ready" and work[row["id"]]["kind"] in PROTECTED_WORK}
    eligible = []
    stages = ("目的と利用場面", "使う人と使い方", "進め方と制約", "完成の条件")
    for key, requirement in requirements.items():
        consultation = requirement.get("consultation")
        if consultation is None or key in required or answers[key] not in {"missing", "conflict"}:
            continue
        if not isinstance(consultation, dict) or consultation.get("stage") not in stages:
            raise ValueError("Unknown consultation stage")
        applies = [ref for ref in references(consultation, "work_ids", work) if ref in ready]
        if not applies or any(answers[dep] not in {"confirmed", "delegated", "not_required"}
                              for dep in requirement.get("ask_after", [])):
            continue
        prompt, reason, choices = question_text(requirement)
        question = {
            "id": key, "stage": consultation["stage"], "label": requirement["label"],
            "question": prompt, "reason": reason,
            "options": choices, "affects": [work[ref]["label"] for ref in applies],
        }
        if "recommendation" in consultation:
            question["recommendation"] = text(consultation, "recommendation")
            question["recommendation_reason"] = text(consultation, "recommendation_reason")
        eligible.append(question)
    if not eligible:
        return []
    first = min(stages.index(item["stage"]) for item in eligible)
    return [item for item in eligible if item["stage"] == stages[first]]


def check(data, *, scope=None):
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("Expected requirements schema version 1")
    case_id = text(data, "case_id")
    version = text(data, "version")
    if scope is not None and (case_id, version) != scope:
        raise ValueError("Requirements belong to a different case or version")

    purpose = check_purpose(data['purpose_review'], (case_id, version)) if 'purpose_review' in data else None
    if data.get('purpose_required') is not True or purpose is None or purpose['status']=='not_required':
        purpose = {'status':'purpose_pending', 'approval_identity_verified': False,
                   'notice': '調べものでは目的確認が必須です。省略した場合は確認待ちとして扱います。'}
    requirements = index(data["requirements"])
    work = index(data["work"])
    if not work:
        raise ValueError("At least one piece of work is required")
    answers = {key: check_answer(row) for key, row in requirements.items()}
    prerequisites(requirements)
    usable = {"confirmed", "delegated"}
    results, open_questions = [], {}

    for key, item in work.items():
        kind = item.get("kind")
        if kind not in WORK_KINDS:
            raise ValueError("Unknown type of work")
        label = text(item, "label")
        needed = references(item, "requires", requirements)
        if (kind in PROTECTED_WORK and not needed) or any(answers[dep] == "not_required" for dep in needed):
            raise ValueError(f"Relevant requirements are needed for {key}")
        current = {dep: requirements[dep]["revision"] for dep in needed}
        if "basis_revisions" in item and not isinstance(item["basis_revisions"], dict):
            raise ValueError("basis_revisions must be an object")
        unresolved = [dep for dep in needed if answers[dep] not in usable]
        row = {"id": key, "label": label, "action": "PROCEED_DRAFT", "status": "ready",
               "waiting_for": unresolved, "basis_revisions": current}
        if "hold_reason" in item:
            row.update(action="HOLD", status="on_hold", reason=text(item, "hold_reason"),
                       resume_condition=text(item, "resume_condition"))
        elif purpose and purpose['status']=='purpose_pending' and not (kind in {'research','comparison'} and item.get('purpose_preliminary') is True and not unresolved):
            row.update(action='ASK', status='purpose_pending')
        elif unresolved:
            row.update(action="ASK", status="requirements_pending")
            for dep in unresolved:
                if answers[dep] in {"missing", "conflict"}:
                    open_questions.setdefault(dep, []).append(label)
        elif "basis_revisions" not in item:
            row.update(action="ASK", status="basis_revisions_missing")
        elif item["basis_revisions"] != current:
            row.update(action="ASK", status="requirements_changed")
        results.append(row)

    questions = []
    for key, work_labels in open_questions.items():
        row = requirements[key]
        if any(answers[dep] not in usable and answers[dep] != "not_required" for dep in row.get("ask_after", [])):
            continue
        prompt, reason, choices = question_text(row)
        questions.append({"id": key, "label": row["label"], "question": prompt,
                          "reason": reason, "options": choices, "affects": work_labels})

        if "recommendation" in row and not row.get("human_only"):
            questions[-1].update(recommendation=text(row,"recommendation"),
                                 recommendation_reason=text(row,"recommendation_reason"))
    pending = {dep for row in results if row["status"] == "requirements_pending" for dep in row["waiting_for"]}
    followups = [{"id": key, "label": requirements[key]["label"], "state": state}
                 for key, state in answers.items() if key in pending and state in {"undecided", "selection_pending"}]
    output = {"case_id": case_id, "version": version, "work": results, "questions": questions,
              "followups": followups, "purpose_check": purpose, "execution": "human_only"}
    # Only unresolved conditions actually needed by this case can pause it.
    active = set(references(data, "new_gaps", requirements))
    used = {dep for item in work.values() for dep in item.get("requires", [])}
    if active - used:
        raise ValueError("A new gap must be tied to a work item")
    changed = [key for key in requirements if key in active and answers[key] in {"missing", "conflict", "undecided"}]
    if changed:
        profile = json.loads(Path(__file__).with_name("聞き取り設定.json").read_bytes())
        if profile["mode"] not in {"quick", "guided"}:
            raise ValueError("Unknown intake profile")
        pause_case = profile["mode"] == "guided"
        output["interruption"] = {"scope": "case" if pause_case else "affected", "pending": changed}
        if pause_case:
            for row in results:
                if row["status"] == "ready":
                    row.update(status="case_confirmation_pending", action="ASK", waiting_for=changed)
            return output
    optional = consultation_questions(requirements, answers, work, results, questions, purpose)
    if optional:
        output["consultation_questions"] = optional
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    try:
        result = check(json.loads(args.input.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        result = {"status": "invalid_input", "reason": str(error), "execution": "human_only"}
        sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False) + "\n").encode("utf-8"))
        sys.exit(2)
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    # 0 only when every work item is ready; pending work is not a pass.
    sys.exit(0 if all(item["status"] == "ready" for item in result["work"]) else 1)


if __name__ == "__main__":
    main()
