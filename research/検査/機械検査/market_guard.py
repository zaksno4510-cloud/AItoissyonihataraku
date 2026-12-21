"""Price-comparison guard: scope before work, comparable series at delivery.

Scope: market price comparisons / price series only (the bundled
questions assume price dimensions such as channel and unit).  This
is not a general research checker; for other research, replace the
dimensions with that job's own conditions or do not use this tool.
"""
from pathlib import Path
from decimal import Decimal, ROUND_HALF_UP, DecimalException
import sys, json, re, csv, hashlib, argparse, unicodedata
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'設計前の確認'))
from check_purpose import check as purpose_check
DIMS=('region','product','channel','unit','basis')
FIELDS={'goal':'どの判断に使いますか（購入時期／市場動向／未定）',
 'period':'どの期間を比べますか（直近の同月同士／各年平均／未定）',
 'region':'どの市場ですか（日本国内／世界／分けて両方）',
 'product':'対象はどれですか（規格・容量まで含めて指定／対象ごとに分ける）',
 'channel':'どの価格ですか（店頭／契約／スポット）',
 'unit':'どの単位ですか（同じ容量の製品単価／容量あたり）',
 'basis':'どの測定条件ですか（同月平均／年平均／同じ時点）'}
def norm(x):return unicodedata.normalize('NFKC',str(x))
def known(x):return isinstance(x,str) and x.strip() not in ('','未定','不明','未確認','未指定','?','おまかせ','unknown')
def mode():
    data=json.loads((ROOT/'設計前の確認/聞き取り設定.json').read_bytes())
    if data['mode'] not in ('quick','guided'):raise ValueError('edition')
    return data['mode']
def inspect_plan(p):
    guided=mode()=='guided'
    if p.get('hold') is True:return dict(status='hold')
    if p.get('kind')=='lookup' and p.get('directional') is False:return dict(status='not_required')
    if 'kind' not in p and known(p.get('task')) and re.search(r'価格|推移|値上がり|相場',p['task']):
        # Raw, ambiguous intake: no automatic inference of product mix or years.
        p=dict(p,kind='comparison',scope=p.get('scope',{}))
    if p.get('kind')!='comparison':raise ValueError('kind')
    scope=p['scope']
    if not isinstance(scope,dict):raise ValueError('scope')
    missing=[k for k in FIELDS if not known(scope.get(k))]
    if missing:
        todo=[k for k in ('product','region','goal','channel','period','unit','basis') if k in missing and scope.get(k)!='未定']
        return dict(status='ask' if todo else 'options_only',missing=missing,
                    questions=[FIELDS[k] for k in todo[:2 if guided else 1]],
                    reason='条件が変わると上昇率や転換点が変わります。未定なら比較方法の提案まで進めます。')
    if p.get('directional') is not False or guided:
        obj=p.get('purpose')
        if not isinstance(obj,dict) or obj.get('required') is not True:return dict(status='purpose_pending')
        if obj.get('comparison_scope')!=scope:return dict(status='purpose_pending')
        result=purpose_check(obj,(p['case_id'],p['version']))
        if result['status']!='approval_record_digest_matches':return result
    return dict(status='ready')
def numeric(x):
    if not re.fullmatch(r'\d{1,14}(?:\.\d{1,8})?',str(x)):raise ValueError('price')
    return Decimal(str(x))
def validate(plan,record,text,sources,review):
    res=inspect_plan(plan)
    if res['status']!='ready':return ['market_plan_'+res['status']]
    scope=plan['scope']; issues=[]
    def need(ok,key):
        if not ok and key not in issues:issues.append(key)
    rows=record['points']
    if not isinstance(rows,list) or len(rows)<2:return ['market_series_incomplete']
    keys=[];vals=[];coords=[]
    for pt in rows:
        sid=pt['source'];src=sources[sid]
        raw=review['source_texts'][sid]
        need(src['read'] is True and src['verified'] is True and src['current_task_output'] is False and src['purpose']=='reference' and src['scope_confirmed'] is True,'market_source_unread')
        need(hashlib.sha256(raw.encode()).hexdigest()==pt['sha256'],'market_original_changed')
        line=pt['line']
        if type(line)!=int or line<1:raise ValueError('line')
        # A row of the preserved source, never parsed from the report.
        cells=next(csv.reader([raw.splitlines()[line-1]],strict=True))
        key=pt['date']
        if not re.fullmatch(r'[1-9]\d{3}(?:-(?:0[1-9]|1[0-2]))?',key):raise ValueError('date')
        price=numeric(pt['value'])
        need(price>0 and len(cells)==7 and cells[0]==key and cells[1:6]==[scope[k] for k in DIMS] and numeric(cells[6])==price,'market_row_or_scope_mismatch')
        need(any(sid in x.get('passages',{}) and raw.splitlines()[line-1] in x['passages'][sid]['quote'] for x in review['findings'].values()),'market_point_evidence_missing')
        keys.append(key);vals.append(price);coords.append([key,str(pt['value'])])
    need(keys==sorted(set(keys)) and len({len(k) for k in keys})==1,'market_period_order')
    need(scope['period']==keys[0]+'〜'+keys[-1],'market_period_mismatch')
    if '同月' in scope['basis']:need(len(keys[0])==7 and len({k[-2:] for k in keys})==1,'market_month_mismatch')
    if '年平均' in scope['basis']:need(len(keys[0])==4,'market_year_basis')
    if re.search(r'(?<![0-9])5年',norm(scope['goal']+text)):
        need(int(keys[-1][:4])-int(keys[0][:4])==5 and keys[-1][4:]==keys[0][4:],'market_span_mismatch')
    if scope.get('chart') or record.get('chart') is not None or re.search('グラフ|折れ線',text):
        need(record.get('chart')==coords,'market_chart_data_mismatch')
    if vals[0]<=0:return issues+['market_base_invalid']
    delta=((vals[-1]-vals[0])*100/vals[0]).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
    expected=('{:.2f}'.format(delta)).rstrip('0').rstrip('.')+'%'
    s=norm(text).replace('−','-')
    rates=re.findall(r'[+-]?\d+(?:\.\d+)?%',s)
    need(bool(rates) and all(Decimal(x[:-1])==delta for x in rates) and norm(record['change'])==expected,'market_rate_mismatch')
    need(all(norm(w) in s for w in [keys[0],keys[-1],scope['product'],scope['unit'],scope['channel'],scope['region'],scope['basis']]),'market_conditions_hidden')
    amounts=re.findall(r'(?<![\d.])(\d+(?:\.\d+)?)\s*(?:円|ドル|USD|JPY)',s.replace(',',''))
    need(all(numeric(x) in vals for x in amounts) and all(str(v) in amounts for v in (vals[0],vals[-1])),'market_output_price_mismatch')
    for date,amount in (coords[0],coords[-1]):
        need(bool(re.search(re.escape(date)+r'(?:の|は|に|時点で|[\s、]){1,6}'+re.escape(amount)+r'(?:円|ドル|JPY|USD)',s.replace(',',''))),'market_point_text_mismatch')
    need(not re.search('下落|低下|値下がり' if delta>0 else '上昇|値上がり' if delta<0 else '上昇|下落|値上がり|値下がり',s.split('AIの判断')[0]),'market_direction_conflict')
    for name in scope.get('questions',[]):
        line=record['answers'][name]
        need(known(name) and name in line and line in text,'market_answer_missing')
        if '未確認' not in line:
            f=review['findings'][record['proof'][name]]
            need(f['result']=='supported' and any(line.split('】')[-1] in part['quote'] and part['quote'] in review['source_texts'][sid] for sid,part in f['passages'].items()),'market_answer_unsupported')
    return issues
ERRORS=(KeyError,TypeError,ValueError,IndexError,AttributeError,DecimalException,csv.Error,StopIteration,OSError)
def audit(request,control,text,sources,review,issue):
    req=request or {}
    plan=req.get('market_plan')
    detected=re.search(r'価格推移|値上がり|値下がり|騰落率|上昇率|価格.{0,12}(?:比較|変動|推移)|(?:DDR[45]|NAND|DRAM).{0,24}(?:価格|相場)|前年比|[0-9.]+[%％].{0,5}(?:上昇|下落)',norm(text+str(req.get('task',''))),re.I)
    if not (detected or plan is not None or 'market_series' in control or req.get('comparison_required')):return
    try:
        if not plan or plan.get('kind')!='comparison':return issue('market_comparison_plan_missing')
        if any(not known(req.get(k)) or req[k]!=plan.get(k) for k in ('case_id','version')):return issue('market_plan_case_mismatch')
        if not any(x.get('status')=='computed' and norm(x.get('result'))==norm(control['market_series']['change']) for x in control.get('number_records',[])):issue('market_rate_trace_missing')
        if not all(any(pt['source'] in dec.get('source_ids',[]) for dec in control['decisions']) for pt in control.get('market_series',{}).get('points',[])):issue('market_point_unlinked')
        for code in validate(plan,control.get('market_series',{}),text,sources,review):issue(code)
    except ERRORS:issue('market_comparison_unverified')
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('plan',type=Path)
    args=parser.parse_args()
    try:out=inspect_plan(json.loads(args.plan.read_bytes()))
    except ERRORS:out=dict(status='invalid_input')
    out=dict(out,scope_note='価格比較専用の確認です。汎用の調べものには使いません。目的確認のハッシュ照合は変更検出であり、承認者本人性を保証しません。')
    print(json.dumps(out,ensure_ascii=False))
    sys.exit(0 if out['status'] in ('ready','not_required') else 2 if out['status']=='invalid_input' else 1)

