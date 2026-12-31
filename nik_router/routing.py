"""Field-level review routing; no reference values or sample identifiers."""
from collections import Counter
from datetime import date
import math
import re


def digits(value, *, allow_legacy=False):
    if not isinstance(value,str) or not re.fullmatch(r'[0-9]+(?:[ .-]+[0-9]+)*',value.strip()):
        return None
    v=re.sub(r'[ .-]','',value.strip())
    return v if len(v)==16 or (allow_legacy and len(v)==13) else None


def birth(value):
    s=(value or '').strip().casefold()
    try:
        iso=re.fullmatch(r'([0-9]{4})-([0-9]{2})-([0-9]{2})',s)
        if iso:return date(*map(int,iso.groups()))
        m=re.fullmatch(r'([0-9]{1,2})([-./ ])([a-z]+|[0-9]{1,2})\2([0-9]{4})',s)
        if not m:return None
        day,_,month,year=m.groups()
        months='januari februari maret april mei juni juli agustus september oktober november desember'.split()
        lookup={alias:i for i,full in enumerate(months,1) for alias in (full,full[:3])}
        lookup.update({'ags':8,'agt':8,'nop':11,'nopember':11})
        num=int(month) if month.isdigit() else lookup[month]
        return date(int(year),num,int(day))
    except (KeyError,ValueError):return None


def namekey(value):return ' '.join((value or '').upper().split())


def box(poly):
    if not isinstance(poly,list) or len(poly)<3 or any(not isinstance(p,list) or len(p)!=2 or not all(type(x) in (int,float) and math.isfinite(x) for x in p) for p in poly):
        return None
    xs,ys=zip(*poly)
    return (min(xs),min(ys),max(xs),max(ys)) if max(xs)>min(xs) and max(ys)>min(ys) else None


def neighbors(name,number,slope):
    if not name or not number or name[2]>number[0]:return False
    def band(b):
        offset=(b[0]+b[2])*slope/2
        return b[1]-offset,b[3]-offset
    a,b=band(name),band(number)
    return min(a[1],b[1])-max(a[0],b[0])>=.5*(max(a[1],b[1])-min(a[0],b[0]))


OCR_MIN_CONFIDENCE = 0.90


def _member_names(lines, names, head, idlines, slope, min_confidence):
    """Ignore a repeated head name only when the header is positively identified."""
    candidates = [line for line in lines if line[0] and line[0] in names]
    if not head or names[head] != 1:
        return candidates
    copies = [line for line in candidates if line[0] == head]
    if len(copies) != 2 or any(not line[3] for line in copies):
        return candidates
    def top(bounds):
        return bounds[1] - slope * (bounds[0] + bounds[2]) / 2

    header, member = sorted(copies, key=lambda line: top(line[3]))
    if top(member[3]) - top(header[3]) < 2 * (header[3][3] - header[3][1]):
        return candidates
    labels = [line for line in lines if line[0].rstrip(':').strip() in
              {'KEPALA KELUARGA', 'NAMA KEPALA KELUARGA'} and min_confidence <= line[2] <= 1
              and neighbors(line[3], header[3], slope)]
    if (len(labels) == 1 and min_confidence <= header[2] <= 1
            and not any(neighbors(header[3], number[3], slope) for number in idlines)
            and sum(neighbors(member[3], number[3], slope) for number in idlines) == 1):
        return [line for line in candidates if line is not header]
    return candidates


def _same_band(left, right, slope):
    """Compare de-skewed centers. Never expand a band to include a neighbouring row."""
    if not left or not right or left[2] > right[0]:
        return False
    def level(bounds):
        return (bounds[1] + bounds[3] - slope * (bounds[0] + bounds[2])) / 2

    heights = (left[3] - left[1], right[3] - right[1])
    return (max(heights) <= 2 * min(heights)
            and abs(level(left) - level(right)) <= .45 * max(heights))


def _date_evidence(lines, ids, number_box, expected, slope, threshold):
    """A second optical witness must be an actual date on this member's line."""
    candidates = [(birth(text), score, bounds) for text, _, score, bounds in lines
                  if _same_band(number_box, bounds, slope) and birth(text) is not None]
    if len(candidates) != 1 or expected is None:
        return 'unverified'
    date_on_page, score, bounds = candidates[0]
    if not threshold <= score <= 1 or sum(_same_band(t[3], bounds, slope) for t in ids) != 1:
        return 'unverified'
    return 'confirmed' if date_on_page == expected else 'conflict'


def _ordinal(lines, name_box, number_box, slope, threshold):
    possible = []
    for text, _, score, bounds in lines:
        if not re.fullmatch(r'[0-9]{1,2}[.)]?', text):
            continue
        if _same_band(bounds, name_box, slope) and _same_band(bounds, number_box, slope):
            possible.append((int(text.rstrip('.)')), score))
    if not possible:
        return None
    if len(possible) != 1:
        return 0
    ordinal, confidence = possible[0]
    # A faint ordinal is missing evidence, not a reliable contradiction.
    # It can never unlock a new spelling, a repeated name, or an application.
    return ordinal if threshold <= confidence <= 1 else None


def _printed_owners(lines, named, idlines, names, slope, min_confidence):
    """Index unique name–NIK pairs. Parent names elsewhere cannot prove identity."""
    def compact(text):
        return ''.join(text.split())

    roster = {}
    for name, count in names.items():
        if not name:
            continue
        key = compact(name)
        roster[key] = name if count == 1 and key not in roster else None
    # A compact spelling may only match a single saved name. Punctuation and
    # letters are preserved. Low-confidence alternatives still veto a collision.
    visible = [line for line in lines if compact(line[0]) in roster]
    exact_count = Counter(t[0] for t in named)
    id_counts = Counter(t[1] for t in idlines)
    candidates = {}
    for _, value, score, bounds in idlines:
        if id_counts[value] != 1 or not min_confidence <= score <= 1 or not bounds:
            continue
        adjacent = [t for t in visible if _same_band(t[3], bounds, slope)]
        if len(adjacent) != 1:
            continue
        token, _, name_score, name_box = adjacent[0]
        name = roster[compact(token)]
        if not name or not min_confidence <= name_score <= 1:
            continue
        if sum(_same_band(name_box, t[3], slope) for t in idlines) != 1:
            continue
        ordinal = _ordinal(lines, name_box, bounds, slope, min_confidence)
        if ordinal == 0:
            continue
        if ordinal is None and (token != name or exact_count[name] != 1 or not neighbors(name_box, bounds, slope)):
            continue
        candidates[value] = (name, bounds, ordinal)
    occurrences = Counter(pair[0] for pair in candidates.values())
    ordinals = Counter(pair[2] for pair in candidates.values() if pair[2] is not None)
    return {value: pair for value, pair in candidates.items()
            if occurrences[pair[0]] == 1 and (pair[2] is None or ordinals[pair[2]] == 1)}


def _column_rank(bounds, idlines, size, slope):
    """Infer only vertical order, never digits. A partial column supplies no rank."""
    if size == 1:
        return 1 if len(idlines) == 1 else None
    width = bounds[2] - bounds[0]
    mid_x = (bounds[0] + bounds[2]) / 2
    column = []
    for _, identifier, _, box_on_page in idlines:
        if not box_on_page:
            continue
        x = (box_on_page[0] + box_on_page[2]) / 2
        if abs(x - mid_x) > .25 * width:
            continue
        if not .65 * width <= box_on_page[2] - box_on_page[0] <= 1.5 * width:
            return None
        y = (box_on_page[1] + box_on_page[3]) / 2 - slope * x
        column.append((y, box_on_page, identifier))
    if len(column) != size or len({v for _, _, v in column}) != size:
        return None
    column.sort(key=lambda t: t[0])
    spacing = []
    for (y1, first, _), (y2, second, _) in zip(column, column[1:]):
        if y2 - y1 <= .5 * max(first[3]-first[1], second[3]-second[1]):
            return None
        spacing.append(y2 - y1)
    if max(spacing) > 1.7 * min(spacing):
        return None
    return next((i for i, (_, b, _) in enumerate(column, 1) if b == bounds), None)


def _reversed_rows(positions, slope):
    """Even a correctly paired name and NIK can be on the wrong numbered row."""
    conflicts = set()
    for earlier, first in positions.items():
        for later, second in positions.items():
            if earlier >= later or max(first[0], second[0]) >= min(first[2], second[2]):
                continue
            first_top = first[1] - (first[0] + first[2]) * slope / 2
            second_bottom = second[3] - (second[0] + second[2]) * slope / 2
            if first_top >= second_bottom:
                conflicts.update((earlier, later))
    return conflicts


def reread_clears(flag, *, same, state, uncertain, legacy_confirmed=False):
    """A read of the digits alone cannot establish who owns them."""
    if flag['row_binding'] != 'confirmed' or state != 'returned' or not same or uncertain is not False:
        return False
    if 'legacy_print_check' in flag['reasons']:
        return (legacy_confirmed and not flag['structural']
                and 'model_missing_or_disagrees' not in flag['reasons'])
    return not flag['structural']


def classify(saved,primary,hybrid,raw_ocr,angle,*,min_confidence=OCR_MIN_CONFIDENCE):
    if not 0 <= min_confidence <= 1:raise ValueError("min_confidence must be between zero and one")
    rows=saved['members']
    legacy = saved.get('layout_family') == 'legacy'
    def index(read):
        pairs=[(m['row_number'],digits(m['nik_raw'],allow_legacy=legacy)) for m in read['members']]
        return dict(pairs) if len(dict(pairs))==len(pairs) else {}
    readers=[index(read) for read in (primary,hybrid)]
    counts=Counter(digits(m['nik_raw'], allow_legacy=legacy) for m in rows)
    short_layout = legacy and sum(1 for v in counts if v and len(v)==13) >= 2
    names=Counter(namekey(m['full_name']) for m in rows)
    texts=raw_ocr.get('rec_texts',[]);scores=raw_ocr.get('rec_scores',[])
    polys=raw_ocr.get('rec_polys') or [None]*len(texts)
    if not len(texts)==len(scores)==len(polys):raise ValueError('inconsistent OCR data')
    lines=[(namekey(t),digits(t, allow_legacy=legacy),s,box(p)) for t,s,p in zip(texts,scores,polys)]
    idlines=[l for l in lines if l[1]]
    slope=math.tan(math.radians(angle)) if angle is not None else 0.
    head = namekey((saved.get('household') or {}).get('head_name'))
    named = _member_names(lines, names, head, idlines, slope, min_confidence)
    owners = _printed_owners(lines, named, idlines, names, slope, min_confidence)
    positions = {}
    results=[]
    for m in rows:
        n=m['row_number'];v=digits(m['nik_raw']);name=namekey(m['full_name']);dob=birth(m['birth_date_raw'])
        reasons=[]
        printed_value = digits(m['nik_raw'], allow_legacy=legacy)
        old_print = bool(short_layout and printed_value and len(printed_value)==13)
        if not v and not old_print:reasons.append('invalid_format')
        if printed_value and counts[printed_value]>1:reasons.append('duplicate')
        if v and dob:
            allowed={dob.day,dob.day+40};sex=(m.get('sex') or '').strip().upper()
            if sex in ('L','LAKI-LAKI','LAKI LAKI'):allowed={dob.day}
            if sex in ('P','PEREMPUAN'):allowed={dob.day+40}
            if int(v[6:8]) not in allowed or int(v[8:10])!=dob.month or int(v[10:12])!=dob.year%100:
                reasons.append('birth_conflict')
        structural=bool(reasons)
        if old_print:
            reasons.append('legacy_print_check')
        if not printed_value or any(read.get(n)!=printed_value for read in readers):
            reasons.append('model_missing_or_disagrees')
        internal=bool(reasons)
        found=[l for l in idlines if l[1]==printed_value]
        supported=len(found)==1 and found[0][2]>=min_confidence
        if not supported:reasons.append('no_unique_clear_ocr')
        binding = 'unverified'
        ordinal = None
        rank = None
        date_state = (_date_evidence(lines, idlines, found[0][3], dob, slope, min_confidence)
                      if supported else 'unverified')
        if name and names[name] == 1 and counts[printed_value] == 1 and printed_value in owners:
            printed_name, bounds, ordinal = owners[printed_value]
            rank = _column_rank(bounds, idlines, len(rows), slope)
            if printed_name == name:
                # Keep displaced pairs in the order check; a crossed middle
                # row cannot be treated as independent of both neighbours.
                positions[n] = bounds
            if printed_name != name or ordinal not in (None, n) or rank not in (None, n):
                binding = 'conflict'
            elif ordinal == n or rank == n:
                binding = 'confirmed'
        results.append({'row':n, 'structural':structural, 'internal':internal,
                        'row_binding':binding, 'printed_ordinal':ordinal, 'column_rank':rank, 'birth_evidence':date_state,
                        'reasons':reasons, 'dob_available':dob is not None})
    reversed_rows = _reversed_rows(positions, slope)
    for flag in results:
        if flag['row'] in reversed_rows:
            flag['row_binding'] = 'conflict'
        if flag['row_binding'] == 'conflict':
            flag['structural'] = True
            flag['internal'] = True
            flag['reasons'].append('row_identity_conflict')
        elif flag['row_binding'] == 'unverified':
            flag['reasons'].append('no_unique_row_anchor')
        flag['primary'] = flag['strict'] = bool(flag['reasons'])
    return results
