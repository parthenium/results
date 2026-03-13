import os
import re
import json
import sys
import subprocess
from pathlib import Path

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

MONEY_RE = re.compile(
    r'(?:EUR|BGN|USD|GBP)\s*[\d,]+(?:\.\d+)?'
    r'|[\d,]+(?:\.\d+)?\s*(?:Euros?|EUR|BGN|USD|GBP|Bulgarian\s+levs?)',
    re.IGNORECASE
)

EXCLUDED_CONTENT_PATTERNS = re.compile(
    r'\b(separate\s+opinion|concurring\s+opinion|dissenting\s+opinion'
    r'|appendix|done\s+in\s+english|pursuant\s+to\s+rule\s+77'
    r'|in\s+accordance\s+with\s+article\s+45)\b',
    re.IGNORECASE
)

LAW_SECTION_MARKERS = re.compile(
    r'^(the\s+law|application\s+of\s+article\s+41|just\s+satisfaction'
    r'|article\s+41|damage|costs\s+and\s+expenses|non.pecuniary'
    r'|pecuniary)',
    re.IGNORECASE
)

SKIP_SECTION_MARKERS = re.compile(
    r'^(the\s+facts?|procedure|relevant\s+(domestic\s+)?law'
    r'|circumstances\s+of\s+the\s+case|introduction)',
    re.IGNORECASE
)

# ---------------------------------------------------------------------------
# Text extraction — fixed for Windows encoding issues
# ---------------------------------------------------------------------------

def extract_text_from_docx(docx_path):
    """
    Extract plain text from a .docx file.
    Strategy:
      1. Try python-docx (pure Python, no encoding issues, always UTF-8)
      2. Try pandoc with explicit UTF-8 output encoding
      3. Return empty string if both fail
    """
    # --- Method 1: python-docx (preferred on Windows, no encoding issues) ---
    try:
        import docx as docx_lib
        doc = docx_lib.Document(str(docx_path))
        paragraphs = []
        for para in doc.paragraphs:
            if para.text.strip():
                paragraphs.append(para.text)
        # Also grab text from tables
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    if cell.text.strip():
                        paragraphs.append(cell.text)
        text = '\n'.join(paragraphs)
        if text.strip():
            return text
    except ImportError:
        pass  # fall through to pandoc
    except Exception as e:
        print(f"  python-docx warning on {Path(docx_path).name}: {e}",
              file=sys.stderr)

    # --- Method 2: pandoc with forced UTF-8 ---
    try:
        env = os.environ.copy()
        # Force pandoc / Python subprocess to use UTF-8 on Windows
        env['PYTHONIOENCODING'] = 'utf-8'
        env['PYTHONUTF8'] = '1'

        result = subprocess.run(
            ['pandoc', '--track-changes=all', '-t', 'plain',
             str(docx_path)],
            capture_output=True,
            timeout=60,
            env=env,
            # KEY FIX: tell subprocess the output is UTF-8, not the system default
            encoding='utf-8',
            errors='replace'   # replace undecodable chars instead of crashing
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout
        if result.stderr:
            print(f"  pandoc stderr: {result.stderr[:200]}", file=sys.stderr)
    except FileNotFoundError:
        pass  # pandoc not installed
    except Exception as e:
        print(f"  pandoc warning on {Path(docx_path).name}: {e}",
              file=sys.stderr)

    # --- Method 3: read raw XML from the zip (last resort) ---
    try:
        import zipfile
        from xml.etree import ElementTree as ET
        texts = []
        with zipfile.ZipFile(str(docx_path), 'r') as z:
            with z.open('word/document.xml') as f:
                tree = ET.parse(f)
                root = tree.getroot()
                ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
                for elem in root.iter(f'{ns}t'):
                    if elem.text:
                        texts.append(elem.text)
        return ' '.join(texts)
    except Exception as e:
        print(f"  XML fallback failed on {Path(docx_path).name}: {e}",
              file=sys.stderr)

    return ''   # give up — never return None


# ---------------------------------------------------------------------------
# Title extraction
# ---------------------------------------------------------------------------

def extract_title_from_text(text, filename):
    match = re.search(
        r'(CASE\s+OF\s+[A-Z][^\n]{3,80}(?:v\.?|V\.?|versus)\s*[A-Z][^\n]{2,40})',
        text[:3000]
    )
    if match:
        return match.group(1).strip()
    for line in text[:2000].splitlines():
        line = line.strip()
        if (len(line) > 10 and line.isupper()
                and re.search(r'\bV(ERSUS)?\b|V\.', line)):
            return line
    return Path(filename).stem


# ---------------------------------------------------------------------------
# Section filtering
# ---------------------------------------------------------------------------

def get_law_section_text(full_text):
    lines = full_text.splitlines()
    result_lines = []
    in_skip = True

    for line in lines:
        stripped = line.strip()
        if SKIP_SECTION_MARKERS.match(stripped):
            in_skip = True
            continue
        if LAW_SECTION_MARKERS.match(stripped):
            in_skip = False
        if not in_skip:
            result_lines.append(line)

    return '\n'.join(result_lines)


# ---------------------------------------------------------------------------
# Core classifier
# ---------------------------------------------------------------------------

def find_money(text):
    return MONEY_RE.findall(text)

def normalise(val):
    return re.sub(r'\s+', '', val.lower())

def dedup(lst):
    seen_count = {}
    for v in lst:
        k = normalise(v)
        seen_count[k] = seen_count.get(k, 0) + 1
    reset = {}
    out = []
    for v in lst:
        k = normalise(v)
        reset[k] = reset.get(k, 0) + 1
        if reset[k] <= 2:
            out.append(v)
    return out


def classify_text(text):
    t = text.lower()
    money = find_money(text)
    if not money:
        return None, None, []
    if EXCLUDED_CONTENT_PATTERNS.search(t):
        return None, None, []

    claim_kw = bool(re.search(
        r'\b(claimed?|claim|sought|requested?|seeking|seeks'
        r'|applied\s+for|alleged)\b', t))
    award_kw = bool(re.search(
        r'\b(awards?|awarded|grants?|reimburse|entitled\s+to\s+recover'
        r'|pay\s+the\s+applicant|orders?\s+the\s+respondent'
        r'|the\s+court\s+.{0,60}(awards?|grants?)'
        r'|global\s+award|reasonable\s+to\s+award'
        r'|considers\s+it\s+reasonable\s+to\s+award)\b', t, re.IGNORECASE))

    if claim_kw and not award_kw:
        transaction = 'claimed'
    elif award_kw and not claim_kw:
        transaction = 'awarded'
    elif award_kw and claim_kw:
        transaction = 'awarded'
    else:
        return None, None, []

    has_non_pec     = bool(re.search(r'non.?pecuniary', t))
    has_pec         = bool(re.search(r'\bpecuniary\b', t))
    has_costs       = bool(re.search(
        r'\b(costs?|expenses?|fees?|legal\s+costs?|translation'
        r'|postage|office\s+supplies?|legal\s+fees?)\b', t))
    has_fine        = bool(re.search(r'\b(fine|penalty|paid\s+the\s+fine)\b', t))
    is_combined_total = bool(re.search(
        r'(total\s+of'
        r'|in\s+respect\s+of\s+the\s+pecuniary\s+and\s+the\s+non.?pecuniary'
        r'|pecuniary\s+and\s+non.?pecuniary'
        r'|non.?pecuniary\s+and\s+pecuniary'
        r'|any\s+pecuniary\s+and\s+non.?pecuniary'
        r'|pecuniary\s+and\s+non.?pecuniary.*costs)', t))

    has_mixed = has_non_pec and has_pec and not is_combined_total

    if has_mixed:
        return 'mixed', transaction, money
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
        damage_type = 'total'

    return damage_type, transaction, money


def split_mixed_sentence(text, transaction):
    results = []
    for match in MONEY_RE.finditer(text):
        val = match.group()
        start = max(0, match.start() - 120)
        context = text[start:match.end()].lower()
        has_non_pec = bool(re.search(r'non.?pecuniary', context))
        has_pec     = bool(re.search(r'\bpecuniary\b', context))
        has_costs   = bool(re.search(
            r'\b(costs?|expenses?|fees?|legal\s+fees?)\b', context))
        is_combined = bool(re.search(
            r'(total\s+of|pecuniary\s+and\s+non.?pecuniary'
            r'|non.?pecuniary\s+and\s+pecuniary)', context))
        if is_combined:
            dtype = 'total'
        elif has_non_pec:
            dtype = 'non_pecuniary'
        elif has_pec:
            dtype = 'pecuniary'
        elif has_costs:
            dtype = 'costs'
        else:
            dtype = 'total'
        results.append((dtype, val))
    return results


# ---------------------------------------------------------------------------
# Damage extraction from plain text
# ---------------------------------------------------------------------------

def extract_damages_from_text(law_text):
    buckets = {
        'total_claimed':         [],
        'pecuniary_claimed':     [],
        'non_pecuniary_claimed': [],
        'costs_claimed':         [],
        'total_awarded':         [],
        'pecuniary_awarded':     [],
        'non_pecuniary_awarded': [],
        'costs_awarded':         [],
        'fine_paid':             [],
    }

    sentences = re.split(r'(?<=[.!?])\s+|\n{2,}', law_text)

    for sent in sentences:
        sent = sent.strip()
        if not sent or len(sent) < 10:
            continue

        dtype, trans, vals = classify_text(sent)

        if dtype == 'mixed' and trans:
            for sub_dtype, sub_val in split_mixed_sentence(sent, trans):
                key = f"{sub_dtype}_{trans}"
                if key in buckets:
                    buckets[key].append(sub_val)
        elif dtype and trans:
            key = f"{dtype}_{'paid' if dtype == 'fine' else trans}"
            if key == 'fine_claimed':
                key = 'fine_paid'
            if key in buckets:
                buckets[key].extend(vals)

    for k in buckets:
        buckets[k] = dedup(buckets[k])

    return buckets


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
# Per-file processor
# ---------------------------------------------------------------------------

def process_docx(docx_path):
    docx_path = Path(docx_path)
    filename  = docx_path.name

    full_text = extract_text_from_docx(docx_path)

    # FIXED: guard against empty string (never None now)
    if not full_text.strip():
        print(f"  WARNING: no text extracted from {filename}", file=sys.stderr)
        return {
            'itemid':         docx_path.stem,
            'title':          filename,
            'document':       filename,
            'damage_claimed': None,
            'damage_awarded': None,
        }

    title    = extract_title_from_text(full_text, filename)
    law_text = get_law_section_text(full_text)
    if not law_text.strip():
        law_text = full_text

    buckets = extract_damages_from_text(law_text)
    claimed, awarded = format_results(buckets)

    return {
        'itemid':         docx_path.stem,
        'title':          title,
        'document':       filename,
        'damage_claimed': claimed,
        'damage_awarded': awarded,
    }


# ---------------------------------------------------------------------------
# Folder / file processor
# ---------------------------------------------------------------------------

def process_input(input_path):
    input_path = Path(input_path)
    results = []

    if input_path.is_dir():
        docx_files = sorted(input_path.glob('**/*.docx'))
        if not docx_files:
            print(f"No .docx files found in {input_path}", file=sys.stderr)
            return results
        print(f"Found {len(docx_files)} .docx files in {input_path}")
        for f in docx_files:
            print(f"  Processing {f.name}...")
            try:
                results.append(process_docx(f))
            except Exception as e:
                print(f"  ERROR on {f.name}: {e}", file=sys.stderr)
                results.append({
                    'itemid':         f.stem,
                    'title':          f.name,
                    'document':       f.name,
                    'damage_claimed': None,
                    'damage_awarded': None,
                })

    elif input_path.suffix.lower() == '.docx':
        results.append(process_docx(input_path))
    else:
        print("Input must be a .docx file or folder.", file=sys.stderr)

    return results


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    if len(sys.argv) < 2:
        print("Usage: python extract_damages_docx.py "
              "<file.docx or folder/> [output.json]")
        sys.exit(1)

    input_path  = sys.argv[1]
    output_path = sys.argv[2] if len(sys.argv) > 2 else 'extracted_damages.json'

    results = process_input(input_path)

    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

    print(f"\nProcessed {len(results)} file(s) → {output_path}")

    for r in results:
        print(f"\n{'='*60}")
        print(f"  File    : {r['document']}")
        print(f"  Title   : {r['title']}")
        print(f"  Claimed : {json.dumps(r['damage_claimed'], indent=4)}")
        print(f"  Awarded : {json.dumps(r['damage_awarded'], indent=4)}")


if __name__ == '__main__':
    main()