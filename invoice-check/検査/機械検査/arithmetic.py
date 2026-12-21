"""Recompute reported arithmetic independently, without running input as code."""
from fractions import Fraction
import re
import unicodedata

NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
UNITS = r"万円|億円|千円|円|時間|分|秒|日|件|人|個|点|枚|台|冊|本|箱|回|社|名|kg|km|%|g|m"
MEASURE = re.compile(rf"([+-]?{NUM})({UNITS})?")
OBSERVED = re.compile(rf"(?<![\d,.])([+-]?{NUM})({UNITS})(?![A-Za-z])")
COUNT = {"件","人","個","点","枚","台","冊","本","箱","回","社","名"}
MONEY = {"円","万円","億円","千円"}


def plain(s):
    s = re.sub(r"\[([^\]]+)\]\([^\n)]*\)",r"\1",s)
    return re.sub(r"[\s*]","",unicodedata.normalize("NFKC",s).replace("−","-").replace("–","-"))


def measure(raw):
    match = MEASURE.fullmatch(raw)
    if not match or len(raw)>60:
        raise ValueError("value")
    return Fraction(match[1].replace(",","")),match[2] or ""


def combine(a,op,b):
    x,u = a
    y,v = b
    if op in "+-":
        if u and v and u!=v:
            raise ValueError("unit")
        return (x+y if op=="+" else x-y),u or v
    if op in "×*":
        if u=="%":
            return x*y/100,v
        if v=="%":
            return x*y/100,u
        if u and v:
            if u in COUNT and v in MONEY:
                return x*y,v
            if v in COUNT and u in MONEY:
                return x*y,u
            raise ValueError("product")
        return x*y,u or v
    if v and v!=u and not (v in COUNT and u in MONEY):
        raise ValueError("division")
    return x/y,("" if v==u else u)


def evaluate(formula):
    if len(formula)>512 or not formula:
        raise ValueError("length")
    clock = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)-([01]?\d|2[0-3]):([0-5]\d)",formula)
    if clock:
        h,m,a,b=map(int,clock.groups())
        return Fraction(60*(h-a)+m-b),"分"
    offset=0
    def atom():
        nonlocal offset
        sign=1
        if offset<len(formula) and formula[offset] in "+-":
            if formula[offset]=="-":
                sign=-1
            offset+=1
        if formula.startswith("(",offset):
            offset+=1
            n,u=expr()
            if not formula.startswith(")",offset):
                raise ValueError("parenthesis")
            offset+=1
        else:
            token=MEASURE.match(formula,offset)
            if token is None or token[0].startswith(("+","-")):
                raise ValueError("token")
            offset=token.end()
            n,u=measure(token[0])
        return n*sign,u
    def term():
        nonlocal offset
        val=atom()
        while offset<len(formula) and formula[offset] in "×*/÷":
            op=formula[offset]
            offset+=1
            val=combine(val,op,atom())
        return val
    def expr():
        nonlocal offset
        val=term()
        while offset<len(formula) and formula[offset] in "+-":
            op=formula[offset]
            offset+=1
            val=combine(val,op,term())
        return val
    value=expr()
    if offset!=len(formula):
        raise ValueError("unread")
    return value


def check_subtotals(calc,issue):
    # Check additional one-step subtotals even if only the final sum was registered.
    # Leave chained expressions and explicit rounding to their full records.
    amount=rf"{NUM}(?:{UNITS})?"
    equations=re.compile(rf"(?<![\d,.+×/÷:(-])({amount}[+×÷/-]{amount})=({amount})(?![\d,.+×÷/-])")
    for sentence in calc.split("。"):
        if "四捨五入" in sentence or "約" in sentence:
            continue
        for match in equations.finditer(sentence):
            try:
                n,u=evaluate(match[1])
                reported,unit=measure(match[2])
                if unit=="%" and not u:
                    continue
                if n!=reported or (u and unit!=u):
                    issue("recalc_subtotal")
            except (ValueError,ZeroDivisionError,OverflowError):
                issue("recalc_subtotal")


def audit(control,blocks,issue):
    computed=[]
    details=[]
    seen={}
    calc=plain("。".join(blocks.get("対応した内容・計算方法",[])))
    check_subtotals(calc,issue)
    for rec in control.get("number_records") or []:
        if rec.get("status")!="computed":
            continue
        key=rec["id"]
        if not all(isinstance(rec.get(k),str) and rec[k].strip() for k in ("result","formula","subject")):
            issue("recalc_missing",key)
            continue
        formula=plain(rec["formula"].replace("*","×"))
        rhs=formula.split("=")
        expr=rhs[0]
        try:
            actual,unit=measure(plain(rec["result"]))
            if len(rhs)>2 or (len(rhs)==2 and measure(rhs[1])!=(actual,unit)):
                issue("recalc_inline",key)
            n,u=evaluate(expr)
            if u=="分" and unit=="時間":
                n,u=n/60,"時間"
            if unit=="%" and not u and not re.search(r"[×*]100(?:\.0+)?$",expr):
                n*=100
            if u and u!=unit:
                raise ValueError("unit")
            if "round_places" in rec:
                places=rec["round_places"]
                if type(places)!=int or not 0<=places<=8 or "四捨五入" not in calc:
                    raise ValueError("rounding")
                scale=10**places
                n=Fraction((abs(n)*scale+Fraction(1,2))//1,scale)*(-1 if n<0 else 1)
            if n!=actual:
                issue("recalc_mismatch",key)
            for suffix in re.findall(r"(?<![\d,.])"+re.escape(expr)+rf"=([+-]?{NUM}(?:{UNITS})?)",calc):
                if measure(suffix)!=(actual,unit):
                    issue("recalc_inline",key)
            subject=plain(rec["subject"])
            if not isinstance(rec.get("summary_labels",[]),list):
                raise ValueError("labels")
            for label in (subject,*rec.get("summary_labels",[])):
                if not isinstance(label,str) or not label.strip():
                    raise ValueError("label")
                seen.setdefault((plain(label),unit),set()).add(actual)
            computed.append((key,subject,actual,unit))
            details.append({"id":key,"verified":n==actual})
        except (ValueError,ZeroDivisionError,OverflowError,RecursionError):
            issue("recalc_unverified",key)
            details.append({"id":key,"verified":False})
    # Compare summaries with the calculated result for the same subject, not line
    # prices, unpaid amounts or a different subtotal elsewhere in the paragraph.
    for line in blocks.get("結論",[])+blocks.get("AIの判断",[]):
        for sentence in re.split(r"[。；;\n]",plain(line)):
            values=list(OBSERVED.finditer(sentence))
            for (label,unit),allowed in seen.items():
                if not unit or not label or label not in sentence:
                    continue
                for v in values:
                    left=sentence[:v.start()]
                    if label in {"合計","集計"} and control.get("card_id") in ("invoice-check","G-W03") and re.search(r"(?:請求書?|発注書?|未検収)(?:の|分|金額|額){0,3}"+label,left):
                        continue
                    if v[2]==unit and re.search(re.escape(label)+r"(?:額|金額|分|時間|は|が|で|に|の|:|=|合計|計|税込|税抜|約){0,6}$",left):
                        if measure(v[0])[0] not in allowed:
                            issue("summary_amount_conflict",label)
            if control.get("card_id") in ("invoice-check","G-W03"):
                totals=[n for _,s,n,u in computed if u=="円" and re.search("検収済|合計|集計",s)]
                if len(totals)==1 and re.search(r"検収済(?:み)?(?:分|額|金額)?(?:は|が|の|:|=)",sentence):
                    main=re.split(r"未検収|請求総額|請求額|[（(]",sentence,maxsplit=1)[0]
                    prices=[v for v in OBSERVED.finditer(main) if v[2]=="円" and v.start()>main.find("検収済")]
                    if "検収済" in main and len(prices)==1 and measure(prices[0][0])[0]!=totals[0]:
                        issue("summary_amount_conflict","検収済み")
    return details

