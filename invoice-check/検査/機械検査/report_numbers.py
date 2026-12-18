"""Check important values against records prepared before drafting the report."""

FIELDS = {
    "reported": ("subject", "result", "source", "designation"),
    "computed": ("subject", "result", "source", "formula", "tool"),
    "uncomputed": ("subject", "formula", "missing"),
}


def verify_numbers(control, blocks, issue, has_all, actual_link):
    records = control.get("number_records")
    if records is None:
        issue("number_inventory_missing")
        return
    if not isinstance(records, list):
        raise ValueError("number_records must be a list")

    report_lines = [line for lines in blocks.values() for line in lines]
    calculation_lines = blocks.get("対応した内容・計算方法", [])
    seen = set()
    statuses = set()
    for record in records:
        identifier = record.get("id")
        status = record.get("status")
        if not isinstance(identifier, str) or not identifier.strip() or identifier in seen:
            raise ValueError("Every number record must have a distinct id")
        if status not in FIELDS:
            raise ValueError("Unknown number record status")
        seen.add(identifier)
        statuses.add(status)

        tokens = [record.get(field) for field in FIELDS[status]]
        if not all(isinstance(token, str) and token.strip() for token in tokens):
            issue("number_record_incomplete", identifier)
            continue

        qualifier = record.get("qualifier")
        if qualifier is not None:
            tokens.append(qualifier)
        if status == "uncomputed":
            tokens.append("未計算")
        rows = calculation_lines if status == "computed" else report_lines
        link = record.get("source_url")
        if not any(has_all(row, tokens) and (not link or actual_link(row, link)) for row in rows):
            issue("number_trace_missing", identifier)

    previous_status = {"executed": "computed", "uncomputed": "uncomputed"}.get(control.get("calculation"))
    if previous_status and previous_status not in statuses:
        issue("number_inventory_conflicts_with_calculation")
