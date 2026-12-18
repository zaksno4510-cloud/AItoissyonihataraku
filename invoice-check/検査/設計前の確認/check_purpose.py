import json, hashlib, argparse
from pathlib import Path

def check(data, scope=None):
    def txt(x): return isinstance(x,str) and bool(x.strip())
    def need(ok):
        if not ok: raise ValueError("Invalid purpose record")
    need(isinstance(data,dict))
    for k in ('case_id','version','revision'): need(txt(data.get(k)))
    need(scope is None or scope==(data['case_id'],data['version']))
    need(type(data.get('required')) is bool)
    if not data['required']: return {'status':'not_required'}
    origins={'user','interpretation','proposal','unknown'}
    def rows(key):
        items=data.get(key); need(isinstance(items,list) and bool(items)); ids=set()
        for r in items:
            need(isinstance(r,dict) and txt(r.get('id')) and txt(r.get('label')) and r.get('origin') in origins and r['id'] not in ids)
            ids.add(r['id']); details=r.get('details'); need(isinstance(details,list) and bool(details))
            for x in details: need(isinstance(x,dict) and txt(x.get('label')) and txt(x.get('value')) and x.get('origin') in origins)
        return ids
    ids=rows('objectives'); rows('perspectives')
    for r in data['perspectives']:
        refs=r.get('objective_ids'); need(isinstance(refs,list) and bool(refs) and all(txt(x) and x in ids for x in refs) and txt(r.get('reason')))
    basis={k:v for k,v in data.items() if k!='approval'}
    digest=hashlib.sha256(json.dumps(basis,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    a=data.get('approval'); ok=isinstance(a,dict) and all(a.get(k)==data[k] for k in ('case_id','version','revision')) and a.get('digest')==digest and a.get('kind')=='user_answer' and txt(a.get('by')) and txt(a.get('locator'))
    return {'status':'approved' if ok else 'purpose_pending','digest':digest}

if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('input',type=Path); args=parser.parse_args()
    try: print(json.dumps(check(json.loads(args.input.read_text(encoding='utf-8-sig'))),ensure_ascii=False))
    except (ValueError,TypeError,KeyError,OSError) as e: parser.error(str(e))
