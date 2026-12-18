"""MR-01 delivery gate for a separate review of the cited source passages."""
import re
from hashlib import sha256
from unicodedata import normalize


# Intentionally conservative. Broader or ambiguous claims need a separate reading pass.
OPERATION = re.compile(
    r"(?:本格(?:稼働|導入|運用)|商用(?:稼働|運用)|本番(?:稼働|運用)|実(?:稼働|運用))"
    r"(?:を|が|に)?(?:も)?(?:開始|済み|中(?:です|$)|してい|に入|入っ|を始)?"
    r"|稼働(?:を|が)?(?:開始|済み|を始|してい)"
    r"|運用(?:を|が)(?:開始|始め)"
)
QUALIFIER = re.compile(
    r"とは(?:断定|判断|認定|確認)(?:できない|できません|しない|しません)|予定|計画|目標|今後|将来|未確認|未定|検討|見据え|目指|向け|"
    r"(?:実証|実験|デモ|試験|試験的)(?:で|の|[中用]|運用|稼働|$)|"
    r"稼働前|前段階|準備|(?:確認|稼働|開始|運用|導入)(?:されて|して|できて|[はが])?(?:いない|いません|ない)|"
    r"かどうか|か未|(?:という|との)記載(?:は|が)?(?:ない|ありません)"
)
CLAUSE = re.compile(r"[。！？!?；;\n]|[、,](?=\s*(?:しかし|一方|ただし|その後|既に|すでに))")
MARKDOWN_LINK = re.compile(r"\[[^\]\n]+\]\([^\n)]*\)")


def normalized(value):
    return " ".join(normalize("NFKC", value).split())


def operating_statement(passage):
    """Return the first positive operation clause, if one is recognizable."""
    text = normalize("NFKC", MARKDOWN_LINK.sub("", passage))
    # A heading such as "試験の条件" must not change the meaning of the sentence that follows it.
    heading = re.match(r"^\s*(?:[-+]\s+|\d+[.)]\s+)?\*\*(.+?)\*\*", text)
    if heading:
        text = heading[1] + "。\n" + text[heading.end():]
    for clause in CLAUSE.split(text.replace("*", "")):
        if OPERATION.search(clause) and not QUALIFIER.search(clause):
            return clause.strip()
    return None


def source_supports_operation(source_text, quote):
    """Use the original sentence, including nearby qualifications outside the quote."""
    source = normalized(source_text)
    excerpt = normalized(quote)
    if not operating_statement(excerpt):
        return False
    for match in re.finditer(re.escape(excerpt), source):
        sentence_start = max(source.rfind(mark, 0, match.start()) for mark in "。!?") + 1
        if source[match.end() - 1] in "。!?":
            sentence_end = match.end()
        else:
            ends = [source.find(mark, match.end()) for mark in "。!?"]
            sentence_end = min((end for end in ends if end >= 0), default=len(source))
        context = source[sentence_start:sentence_end]
        # Require an explicit assertion in the original article for a stronger status.
        if any(
            operating_statement(sentence)
            and re.search(r"開始し|開始済み|済み|を始め|してい[るま]|に入っ", sentence)
            for sentence in CLAUSE.split(context)
        ):
            return True
    return False


def verify_market_evidence(report_bytes, rows, review, issue):
    """Check review coverage and block a recognized stage upgrade from the actual excerpts."""
    if review is None:
        issue("market_evidence_review_missing")
        return
    if not isinstance(review, dict):
        raise ValueError("Expected a market evidence review object")
    if review.get("report_sha256") != sha256(report_bytes).hexdigest():
        issue("market_evidence_review_stale")
    if review.get("result") != "supported":
        issue("market_report_not_supported")

    findings = review.get("findings", {})
    source_texts = review.get("source_texts", {})
    if not isinstance(findings, dict) or not isinstance(source_texts, dict):
        raise ValueError("Expected findings and source_texts objects")

    for claim_id, (row, source_ids) in rows.items():
        finding = findings.get(claim_id)
        if not isinstance(finding, dict):
            issue("market_claim_review_missing", claim_id)
            continue
        if finding.get("result") != "supported":
            issue("market_claim_not_supported", claim_id)

        passages = finding.get("passages", {})
        if not isinstance(passages, dict):
            raise ValueError("Expected a passages object per claim")
        operation_supported = False
        for source_id in source_ids:
            entry = passages.get(source_id, {})
            if not isinstance(entry, dict):
                raise ValueError("Expected an object per source passage")
            locator = entry.get("locator", "")
            quote = entry.get("quote", "")
            source_text = source_texts.get(source_id, "")
            if not all(isinstance(item, str) and item.strip() for item in (locator, quote, source_text)):
                issue("market_evidence_passage_missing", f"{claim_id}/{source_id}")
                continue
            if normalized(quote) not in normalized(source_text):
                issue("market_evidence_passage_mismatch", f"{claim_id}/{source_id}")
                continue
            operation_supported |= source_supports_operation(source_text, quote)

        if operating_statement(row) and not operation_supported:
            issue("market_operating_stage_unsupported", claim_id)

