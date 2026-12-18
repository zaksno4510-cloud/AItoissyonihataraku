"""Check which work may be delivered. This is not permission to execute actions."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from 設計前の確認.check_requirements import check

def check_delivery(request, issue):
    record=request.get("requirements_review")
    ids=request.get("report_work_ids")
    if not isinstance(record,dict) or not isinstance(ids,list) or not ids:
        issue("work_scope_missing")
        return
    try:
        result=check(record,scope=(request.get("case_id"),request.get("version")))
        states={item["id"]:item["status"] for item in result["work"]}
        if result.get("interruption",{}).get("scope")=="case":
            issue("work_scope_case_paused")
        elif any(not isinstance(k,str) or states.get(k)!="ready" for k in ids):
            issue("work_scope_not_ready")
    except (ValueError,TypeError,KeyError,AttributeError,OSError):
        issue("work_scope_invalid")

