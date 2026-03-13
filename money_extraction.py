import json
import re
from collections import defaultdict

def extract_monetary_values(text):
    """Extract monetary values from text with their context."""
    patterns = [
        r'EUR\s*[\d,]+(?:\.\d+)?',
        r'[\d,]+(?:\.\d+)?\s*(?:euros?|EUR)',
        r'BGN\s*[\d,]+(?:\.\d+)?',
        r'[\d,]+(?:\.\d+)?\s*(?:Bulgarian levs?|BGN)',
        r'USD\s*[\d,]+(?:\.\d+)?',
    ]
    matches = []
    for pattern in patterns:
        found = re.findall(pattern, text, re.IGNORECASE)
        matches.extend(found)
    return matches

def get_all_text_from_section(elements):
    """Recursively extract all text from a section."""
    texts = []
    if isinstance(elements, list):
        for elem in elements:
            if isinstance(elem, dict):
                if 'content' in elem:
                    texts.append(elem['content'])
                if 'elements' in elem:
                    texts.extend(get_all_text_from_section(elem['elements']))
    return texts

def find_section_by_name(content_list, section_name):
    """Find a specific section in the content list."""
    for section in content_list:
        if isinstance(section, dict) and section.get('section_name') == section_name:
            return section
    return None

def extract_damages_from_text(texts):
    """
    Extract claimed and awarded damages from a list of text strings.
    Returns dict with claimed and awarded values and context.
    """
    claimed = []
    awarded = []
    
    # Keywords indicating claims
    claim_keywords = [
        r'claimed?\s+(?:a\s+total\s+of\s+)?(?:EUR|BGN|USD)?\s*[\d,]+(?:\.\d+)?\s*(?:EUR|BGN|USD)?',
        r'(?:EUR|BGN|USD)\s*[\d,]+(?:\.\d+)?\s*(?:in\s+respect\s+of|for)',
        r'sought\s+(?:EUR|BGN|USD)?\s*[\d,]+(?:\.\d+)?',
        r'requested?\s+(?:EUR|BGN|USD)?\s*[\d,]+(?:\.\d+)?',
        r'claim(?:ed|s|ing)?\s+(?:EUR|BGN|USD)?\s*[\d,]+(?:\.\d+)?',
    ]
    
    # Keywords indicating awards
    award_keywords = [
        r'awards?\s+(?:the\s+applicants?\s+)?(?:EUR|BGN|USD)?\s*[\d,]+(?:\.\d+)?',
        r'awarded?\s+(?:EUR|BGN|USD)?\s*[\d,]+(?:\.\d+)?',
        r'(?:EUR|BGN|USD)\s*[\d,]+(?:\.\d+)?\s*(?:under\s+this\s+head|by\s+way\s+of)',
        r'orders?\s+(?:the\s+respondent\s+state\s+to\s+pay\s+)?(?:EUR|BGN|USD)?\s*[\d,]+(?:\.\d+)?',
        r'pay(?:able|s|ment\s+of)?\s+(?:EUR|BGN|USD)?\s*[\d,]+(?:\.\d+)?',
        r'grants?\s+(?:EUR|BGN|USD)?\s*[\d,]+(?:\.\d+)?',
        r'(?:EUR|BGN|USD)\s*[\d,]+(?:\.\d+)?\s*(?:in\s+non-pecuniary|in\s+pecuniary)',
    ]
    
    for text in texts:
        text_lower = text.lower()
        
        # Check for claim patterns
        for pattern in claim_keywords:
            matches = re.finditer(pattern, text, re.IGNORECASE)
            for match in matches:
                # Get surrounding context
                start = max(0, match.start() - 50)
                end = min(len(text), match.end() + 50)
                context = text[start:end].strip()
                
                # Extract the monetary value
                money = re.search(r'(?:EUR|BGN|USD)\s*[\d,]+(?:\.\d+)?|[\d,]+(?:\.\d+)?\s*(?:EUR|BGN|USD|euros?|levs?)', 
                                 match.group(), re.IGNORECASE)
                if money:
                    claimed.append({
                        'value': money.group().strip(),
                        'context': context
                    })
        
        # Check for award patterns
        for pattern in award_keywords:
            matches = re.finditer(pattern, text, re.IGNORECASE)
            for match in matches:
                start = max(0, match.start() - 50)
                end = min(len(text), match.end() + 50)
                context = text[start:end].strip()
                
                money = re.search(r'(?:EUR|BGN|USD)\s*[\d,]+(?:\.\d+)?|[\d,]+(?:\.\d+)?\s*(?:EUR|BGN|USD|euros?|levs?)', 
                                 match.group(), re.IGNORECASE)
                if money:
                    awarded.append({
                        'value': money.group().strip(),
                        'context': context
                    })
    
    return claimed, awarded

def parse_article_41_section(content_sections):
    """
    Dedicated parser for Article 41 / damages section.
    Returns structured claimed and awarded values with damage type.
    """
    results = {
        'pecuniary_claimed': [],
        'non_pecuniary_claimed': [],
        'total_claimed': [],
        'costs_claimed': [],
        'pecuniary_awarded': [],
        'non_pecuniary_awarded': [],
        'costs_awarded': [],
        'total_awarded': [],
        'fine_paid': [],
    }
    
    # Monetary value regex
    money_re = re.compile(
        r'(?:EUR|BGN|USD|GBP)\s*[\d,]+(?:\.\d+)?|[\d,]+(?:\.\d+)?\s*(?:EUR|BGN|USD|GBP|euros?|Bulgarian\s+levs?)',
        re.IGNORECASE
    )
    
    def process_element(elem, parent_context=""):
        if not isinstance(elem, dict):
            return
        
        text = elem.get('content', '')
        text_lower = text.lower()
        money_vals = money_re.findall(text)
        
        if not money_vals:
            # Still recurse
            for child in elem.get('elements', []):
                process_element(child, parent_context)
            return
        
        # Classify this text
        is_pecuniary = 'pecuniary' in text_lower and 'non-pecuniary' not in text_lower and 'non pecuniary' not in text_lower
        is_non_pecuniary = 'non-pecuniary' in text_lower or 'non pecuniary' in text_lower
        is_costs = 'cost' in text_lower or 'expense' in text_lower or 'fee' in text_lower or 'legal' in text_lower
        is_fine = 'fine' in text_lower or 'paid' in text_lower or 'penalty' in text_lower
        
        is_claim = any(kw in text_lower for kw in [
            'claimed', 'claim', 'sought', 'requested', 'seeking', 'submitted a claim',
            'applied for', 'alleged', 'seeks'
        ])
        
        is_award = any(kw in text_lower for kw in [
            'awards', 'awarded', 'award', 'grants', 'orders the respondent', 
            'pay the applicant', 'pays', 'reimburse', 'entitled to recover',
            'the court', 'therefore awards', 'global award'
        ])
        
        for val in money_vals:
            entry = {'value': val.strip(), 'context': text.strip()[:200]}
            
            if is_claim and not is_award:
                if is_pecuniary:
                    results['pecuniary_claimed'].append(entry)
                elif is_non_pecuniary:
                    results['non_pecuniary_claimed'].append(entry)
                elif is_costs:
                    results['costs_claimed'].append(entry)
                else:
                    results['total_claimed'].append(entry)
                    
            elif is_award and not is_claim:
                if is_pecuniary:
                    results['pecuniary_awarded'].append(entry)
                elif is_non_pecuniary:
                    results['non_pecuniary_awarded'].append(entry)
                elif is_costs:
                    results['costs_awarded'].append(entry)
                elif is_fine:
                    results['fine_paid'].append(entry)
                else:
                    results['total_awarded'].append(entry)
            
            elif is_fine and not is_claim and not is_award:
                results['fine_paid'].append(entry)
        
        # Recurse into children
        for child in elem.get('elements', []):
            process_element(child, text_lower)
    
    # Process all sections looking for Article 41 content
    for section in content_sections:
        if not isinstance(section, dict):
            continue
        section_content = section.get('content', '').lower()
        # Process all sections, but weight Article 41 sections
        for elem in section.get('elements', []):
            process_element(elem)
    
    # Deduplicate within each category
    def deduplicate(entries):
        seen = set()
        unique = []
        for e in entries:
            key = e['value'].lower().replace(' ', '')
            if key not in seen:
                seen.add(key)
                unique.append(e)
        return unique
    
    for key in results:
        results[key] = deduplicate(results[key])
    
    return results

def extract_violated_articles(conclusion_list):
    """Extract violated articles from the conclusion array."""
    violated = []
    if not isinstance(conclusion_list, list):
        return violated
    
    for item in conclusion_list:
        if isinstance(item, dict) and item.get('type') == 'violation':
            article = item.get('article') or item.get('base_article', '')
            element = item.get('element', '')
            if article and article not in violated:
                violated.append(article)
    
    return violated

def format_damage_summary(damage_results):
    """Format damage results into clean claimed/awarded summaries."""
    
    def vals_to_str(entries):
        if not entries:
            return None
        return [e['value'] for e in entries]
    
    claimed_parts = {}
    awarded_parts = {}
    
    for key in ['pecuniary_claimed', 'non_pecuniary_claimed', 'costs_claimed', 'total_claimed']:
        vals = vals_to_str(damage_results.get(key, []))
        if vals:
            label = key.replace('_claimed', '').replace('_', ' ')
            claimed_parts[label] = vals
    
    for key in ['pecuniary_awarded', 'non_pecuniary_awarded', 'costs_awarded', 'total_awarded', 'fine_paid']:
        vals = vals_to_str(damage_results.get(key, []))
        if vals:
            label = key.replace('_awarded', '').replace('_paid', ' (fine paid)').replace('_', ' ')
            awarded_parts[label] = vals
    
    return claimed_parts, awarded_parts

def process_case(case):
    """Process a single case and extract all required fields."""
    
    # Basic fields
    item_id = case.get('itemid', '')
    title = case.get('docname', '')
    articles_involved = case.get('__articles', '')
    
    # Get document name (first document key)
    documents = case.get('documents', [])
    doc_name = documents[0] if documents else ''
    
    # Violated articles from conclusion
    conclusion = case.get('conclusion', [])
    violated_articles = extract_violated_articles(conclusion)
    
    # Get content sections
    content_dict = case.get('content', {})
    all_sections = []
    for doc_key, sections in content_dict.items():
        if isinstance(sections, list):
            all_sections.extend(sections)
    
    # Extract damage information
    damage_results = parse_article_41_section(all_sections)
    claimed_parts, awarded_parts = format_damage_summary(damage_results)
    
    return {
        'itemid': item_id,
        'title': title,
        'document': doc_name,
        'articles_involved': articles_involved,
        'violated_articles': violated_articles,
        'damage_claimed': claimed_parts if claimed_parts else None,
        'damage_awarded': awarded_parts if awarded_parts else None,
        # Detailed breakdown for debugging/analysis
        '_raw_damage_detail': {
            k: [e['value'] for e in v] 
            for k, v in damage_results.items() if v
        }
    }

def process_dataset(data):
    """
    Process the full dataset.
    `data` can be a list of cases or a dict with cases as values.
    """
    results = []
    
    if isinstance(data, list):
        cases = data
    elif isinstance(data, dict):
        cases = list(data.values())
    else:
        cases = [data]
    
    for case in cases:
        if not isinstance(case, dict):
            continue
        try:
            result = process_case(case)
            results.append(result)
        except Exception as e:
            item_id = case.get('itemid', 'unknown')
            print(f"Error processing case {item_id}: {e}")
    
    return results

def main():
    # ── Load your data ──────────────────────────────────────────────────────────
    # Option 1: load from a file
    # with open('your_dataset.json', 'r', encoding='utf-8') as f:
    #     data = json.load(f)

    # Option 2: inline – paste the JSON string here
    # data = json.loads(your_json_string)

    # For demonstration, using the two cases from the pasted document
    import sys

    if len(sys.argv) > 1:
        with open(sys.argv[1], 'r', encoding='utf-8') as f:
            data = json.load(f)
    else:
        print("Usage: python extract_damages.py <path_to_json_file>")
        print("Running demo on embedded sample data instead...\n")
        # Minimal stub so the script is still runnable without a file
        data = []

    results = process_dataset(data)

    # ── Pretty-print results ────────────────────────────────────────────────────
    for r in results:
        print("=" * 70)
        print(f"Item ID          : {r['itemid']}")
        print(f"Title            : {r['title']}")
        print(f"Document         : {r['document']}")
        print(f"Articles Involved: {r['articles_involved']}")
        print(f"Violated Articles: {r['violated_articles']}")
        print(f"Damage Claimed   : {json.dumps(r['damage_claimed'], indent=2)}")
        print(f"Damage Awarded   : {json.dumps(r['damage_awarded'], indent=2)}")
        if r.get('_raw_damage_detail'):
            print(f"Raw Detail       : {json.dumps(r['_raw_damage_detail'], indent=2)}")
    
    # ── Save to JSON ────────────────────────────────────────────────────────────
    output_path = 'extracted_damages.json'
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    print(f"\nResults saved to {output_path}")

    # ── Optionally save to CSV ──────────────────────────────────────────────────
    try:
        import csv
        csv_path = 'extracted_damages.csv'
        with open(csv_path, 'w', newline='', encoding='utf-8') as f:
            fieldnames = [
                'itemid', 'title', 'document',
                'articles_involved', 'violated_articles',
                'damage_claimed', 'damage_awarded'
            ]
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for r in results:
                writer.writerow({
                    'itemid': r['itemid'],
                    'title': r['title'],
                    'document': r['document'],
                    'articles_involved': r['articles_involved'],
                    'violated_articles': '; '.join(r['violated_articles']),
                    'damage_claimed': json.dumps(r['damage_claimed']),
                    'damage_awarded': json.dumps(r['damage_awarded']),
                })
        print(f"CSV saved to {csv_path}")
    except Exception as e:
        print(f"CSV export failed: {e}")

if __name__ == '__main__':
    main()