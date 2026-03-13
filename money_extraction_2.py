import json
import re
import sys

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

MONEY_RE = re.compile(
    r'(?:EUR|BGN|USD|GBP)\s*[\d,]+(?:\.\d+)?'
    r'|[\d,]+(?:\.\d+)?\s*(?:Euros?|EUR|BGN|USD|GBP|Bulgarian\s+levs?)',
    re.IGNORECASE
)

def all_elements_text(elements):
    """Recursively yield every content string inside an elements list."""
    for elem in elements:
        if isinstance(elem, dict):
            text = elem.get('content', '')
            if text:
                yield text
            yield from all_elements_text(elem.get('elements', []))

def find_money(text):
    return MONEY_RE.findall(text)

def normalise(val):
    """Lowercase + strip spaces for dedup key."""
    return re.sub(r'\s+', '', val.lower())

def dedup(lst):
    seen, out = set(), []
    for v in lst:
        k = normalise(v)
        if k not in seen:
            seen.add(k)
            out.append(v)
    return out

# ---------------------------------------------------------------------------
# Core classifier
# ---------------------------------------------------------------------------

def classify_text(text):
    """
    Returns (damage_type, transaction_type) or (None, None) if no money found.

    damage_type  : 'total' | 'pecuniary' | 'non_pecuniary' | 'costs' | 'fine'
    transaction  : 'claimed' | 'awarded'
    """
    t = text.lower()
    money = find_money(text)
    if not money:
        return None, None, []

    # ---- transaction direction ----
    claim_kw  = bool(re.search(
        r'\b(claimed?|claim|sought|requested?|seeking|seeks|applied\s+for|alleged)\b', t))
    award_kw  = bool(re.search(
        r'\b(awards?|awarded|grants?|reimburse|entitled\s+to\s+recover'
        r'|pay\s+the\s+applicant|orders?\s+the\s+respondent'
        r'|the\s+court\s+.{0,40}(awards?|grants?)'
        r'|global\s+award|reasonable\s+to\s+award)\b', t, re.IGNORECASE))

    if claim_kw and not award_kw:
        transaction = 'claimed'
    elif award_kw and not claim_kw:
        transaction = 'awarded'
    elif award_kw and claim_kw:
        # e.g. "the court rejects the claim … awards EUR X"
        transaction = 'awarded'
    else:
        return None, None, []

    # ---- damage type ----
    has_non_pec  = bool(re.search(r'non.pecuniary', t))
    has_pec      = bool(re.search(r'\bpecuniary\b', t))
    has_costs    = bool(re.search(
        r'\b(costs?|expenses?|fees?|legal\s+costs?|translation|postage|office\s+supplies?)\b', t))
    has_fine     = bool(re.search(r'\b(fine|penalty|paid\s+the\s+fine)\b', t))

    # KEY FIX 1 — "total of … pecuniary and non-pecuniary"
    is_combined_total = bool(re.search(
        r'(total\s+of|in\s+respect\s+of\s+the\s+pecuniary\s+and\s+the\s+non.pecuniary'
        r'|pecuniary\s+and\s+non.pecuniary|non.pecuniary\s+and\s+pecuniary)', t))

    if is_combined_total:
        damage_type = 'total'
    elif has_non_pec:
        damage_type = 'non_pecuniary'
    elif has_pec:
        damage_type = 'pecuniary'
    elif has_costs:
        damage_type = 'costs'
    elif has_fine:
        damage_type = 'fine'
    else:
        # fallback — treat as total
        damage_type = 'total'

    return damage_type, transaction, money


# ---------------------------------------------------------------------------
# Walk all content elements and bucket every monetary mention
# ---------------------------------------------------------------------------

def extract_all_damages(content_sections):
    buckets = {
        'total_claimed':        [],
        'pecuniary_claimed':    [],
        'non_pecuniary_claimed':[],
        'costs_claimed':        [],
        'total_awarded':        [],
        'pecuniary_awarded':    [],
        'non_pecuniary_awarded':[],
        'costs_awarded':        [],
        'fine_paid':            [],
    }

    def walk(elem):
        if not isinstance(elem, dict):
            return
        text = elem.get('content', '')
        if text:
            dtype, trans, vals = classify_text(text)
            if dtype and trans:
                key = f"{dtype}_{'paid' if dtype == 'fine' else trans}"
                # normalise key name
                if key == 'fine_claimed':
                    key = 'fine_paid'
                if key in buckets:
                    buckets[key].extend(vals)

        for child in elem.get('elements', []):
            walk(child)

    for section in content_sections:
        if isinstance(section, dict):
            walk(section)

    # dedup each bucket
    for k in buckets:
        buckets[k] = dedup(buckets[k])

    return buckets


# ---------------------------------------------------------------------------
# Format into clean claimed / awarded dicts (skip empty buckets)
# ---------------------------------------------------------------------------

def format_results(buckets):
    claimed_map = {
        'total (pecuniary + non-pecuniary)': buckets['total_claimed'],
        'pecuniary':                          buckets['pecuniary_claimed'],
        'non_pecuniary':                      buckets['non_pecuniary_claimed'],
        'costs':                              buckets['costs_claimed'],
    }
    awarded_map = {
        'total':         buckets['total_awarded'],
        'pecuniary':     buckets['pecuniary_awarded'],
        'non_pecuniary': buckets['non_pecuniary_awarded'],
        'costs':         buckets['costs_awarded'],
        'fine_paid':     buckets['fine_paid'],
    }

    claimed = {k: v for k, v in claimed_map.items() if v}
    awarded = {k: v for k, v in awarded_map.items() if v}
    return claimed or None, awarded or None


# ---------------------------------------------------------------------------
# Article helpers
# ---------------------------------------------------------------------------

def extract_violated_articles(conclusion_list):
    violated, seen = [], set()
    if not isinstance(conclusion_list, list):
        return violated
    for item in conclusion_list:
        if isinstance(item, dict) and item.get('type') == 'violation':
            art = item.get('article') or item.get('base_article', '')
            if art and art not in seen:
                seen.add(art)
                violated.append(art)
    return violated


# ---------------------------------------------------------------------------
# Per-case processor
# ---------------------------------------------------------------------------

def process_case(case):
    item_id   = case.get('itemid', '')
    title     = case.get('docname', '')
    articles  = case.get('__articles', '')
    documents = case.get('documents', [])
    document  = documents[0] if documents else ''

    violated = extract_violated_articles(case.get('conclusion', []))

    # Gather all content sections from all attached documents
    all_sections = []
    for doc_sections in case.get('content', {}).values():
        if isinstance(doc_sections, list):
            all_sections.extend(doc_sections)

    buckets = extract_all_damages(all_sections)
    claimed, awarded = format_results(buckets)

    return {
        'itemid':            item_id,
        'title':             title,
        'document':          document,
        'articles_involved': articles,
        'violated_articles': violated,
        'damage_claimed':    claimed,
        'damage_awarded':    awarded,
    }


# ---------------------------------------------------------------------------
# Dataset processor
# ---------------------------------------------------------------------------

def process_dataset(data):
    if isinstance(data, list):
        cases = data
    elif isinstance(data, dict):
        cases = list(data.values())
    else:
        cases = [data]

    results = []
    for case in cases:
        if not isinstance(case, dict):
            continue
        try:
            results.append(process_case(case))
        except Exception as e:
            print(f"Error processing {case.get('itemid', '?')}: {e}", file=sys.stderr)
    return results


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    if len(sys.argv) < 2:
        print("Usage: python extract_damages.py <input.json> [output.json]")
        sys.exit(1)

    input_path  = sys.argv[1]
    output_path = sys.argv[2] if len(sys.argv) > 2 else 'extracted_damages.json'

    with open(input_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    results = process_dataset(data)

    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

    print(f"Processed {len(results)} cases → {output_path}")

    # Quick preview
    for r in results:
        print(f"\n{'='*60}")
        print(f"  {r['itemid']}  |  {r['title']}")
        print(f"  Articles : {r['articles_involved']}")
        print(f"  Violated : {r['violated_articles']}")
        print(f"  Claimed  : {json.dumps(r['damage_claimed'], indent=4)}")
        print(f"  Awarded  : {json.dumps(r['damage_awarded'], indent=4)}")


if __name__ == '__main__':
    main()