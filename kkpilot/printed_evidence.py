"""Check boxed registry numbers and split birth dates against source geometry."""
from __future__ import annotations

import re
import statistics
from nik_router.routing import birth, box
from kkpilot.photo_quality import identity_hash

BOX_WIDTHS = (2, 8, 5, 4)
GROUPED = re.compile(r'([0-9]{2}) *\. *([0-9]{8}) */ *([0-9]{5}) */ *([0-9]{4})')


def grouped_value(text):
    if not isinstance(text, str) or len(text) > 80:
        return None
    parsed = GROUPED.fullmatch(text.strip(" "))
    if not parsed:
        return None
    return text.strip(" ").replace(" ", "")


def number_key(value):
    text = grouped_value(value)
    if text:
        return text.replace(".", "").replace("/", "")
    if isinstance(value, str) and re.fullmatch("[0-9]{19}", value):
        return value
    return None


def _two_scales(observations, width, allow_space=False):
    if not isinstance(observations, list) or len(observations) != 2:
        return None
    strings = []
    for result in observations:
        if not (.90 <= result["confidence"] <= 1 and .90 <= result["weakest_digit"] <= 1):
            return None
        text = result["text"].strip(" ")
        if allow_space and re.fullmatch(r"[0-9]+(?: +[0-9]+)*", text):
            text = text.replace(" ", "")
        if len(text) != width or not re.fullmatch("[0-9]+", text):
            return None
        strings.append(text)
    return strings[0] if strings[0] == strings[1] else None


def verified_box_read(reads):
    pieces = [_two_scales(reads.get("part"+str(i)), width) for i,width in enumerate(BOX_WIDTHS)]
    if not all(pieces):
        return None
    combined = _two_scales(reads.get("line"),sum(BOX_WIDTHS),True)
    return combined if combined == "".join(pieces) else None


def verified_header(document, primary, hybrid, digits, ocr, regions):
    if not digits or document.get("layout_family") != "legacy" or len(regions) != sum(BOX_WIDTHS):
        return None
    # A distinct labeled number is a conflict, even if our optical strip is clear.
    for text, score in zip(ocr.get("rec_texts", []), ocr.get("rec_scores", [])):
        match = re.fullmatch(r"NO(?:MOR)?(?: +KK)?[. :]+([0-9][0-9 ./-]*)", text.strip(), re.I)
        if match and .90 <= score <= 1:
            value = re.sub(r"[. /-]", "", match[1])
            if len(value) >= 13 and value != digits:
                return None
    original = document["household"].get("kk_number_raw")
    if number_key(original) != digits:
        return None
    candidates = [item.get("household",{}).get("kk_number_raw") for item in (primary,hybrid)]
    if number_key(candidates[0]) != digits:
        return None
    printed = next((grouped_value(v) for v in (original,*candidates) if grouped_value(v)), None)
    if not printed or number_key(printed) != digits:
        return None
    if number_key(candidates[1]) != digits:
        # A separate, optically located form serial is not the family number.
        def serial(text):
            parsed = re.fullmatch(r"[A-Za-z]{0,3} *([0-9]{8,12})",text or "")
            return parsed[1] if parsed else None
        other = serial(candidates[1])
        if not other or other != serial(document["household"].get("form_serial")):
            return None
        separate = [b for t,s,poly in zip(ocr['rec_texts'],ocr['rec_scores'],ocr['rec_polys'])
                    if serial(t)==other and .90 <= s <= 1 and (b:=box(poly))
                    and b[3] < min(x[1] for x in regions) and b[0] > regions[-2][0]]
        if len(separate) != 1:
            return None
    return printed


def joined_date(words, expected, pitch, slope):
    """Accept a single day / named month / four-digit year in a bounded row."""
    ordered = sorted(words,key=lambda w:w['bbox_pixels'][0])
    possible = []
    for i in range(len(ordered)-2):
        triple=ordered[i:i+3]
        tokens=[(w.get('text') or '').strip() for w in triple]
        if not (re.fullmatch('[0-9]{1,2}',tokens[0]) and re.fullmatch('[A-Za-z]{3,9}',tokens[1])
                and re.fullmatch('[0-9]{4}',tokens[2])):
            continue
        positions=[w['bbox_pixels'] for w in triple]
        heights=[b[3]-b[1] for b in positions]
        levels=[(b[1]+b[3]-slope*(b[0]+b[2]))/2 for b in positions]
        if min(heights)<=0 or max(levels)-min(levels)>.25*pitch:
            continue
        gaps=[b[0]-a[2] for a,b in zip(positions,positions[1:])]
        if any(not -.22*pitch <= gap <= .8*pitch for gap in gaps):
            continue
        score=min(w.get('confidence') or 0 for w in triple)
        possible.append((birth(' '.join(tokens)),score))
    if len(possible)!=1 or not expected or not .90<=possible[0][1]<=1:
        return "unverified"
    observed=possible[0][0]
    if not observed:
        return "unverified"
    return "confirmed" if observed==birth(expected) else "conflict"


def supports_birth(signals):
    """Two local full-date reads plus distinct DU words and an aligned NIK."""
    if not signals or not signals.get('readers_agree') or signals.get('protected'):
        return False
    du=signals.get('du') or {}
    if (du.get('joined_birth')!='confirmed' or du.get('dob') or not du.get('name')
            or not du.get('idmatch') or du.get('du_id_count')!=1
            or not .90<=du.get('minimum',0)<=1 or not .90<=du.get('du_id_quality',0)<=1):
        return False
    if du.get("column_checked") is not True:
        return False
    for key in ('name','nik','dob','ord'):
        cell=signals['cells'].get(key)
        if (not cell or cell['match']!=[True,True] or not cell['stable']
                or cell.get("different") or cell.get("unread") != 0
                or len(cell['confidence'])!=2 or not all(.90 <= x <= 1 for x in cell['confidence'])
                or not 0 <= cell['signal']['row_offset'] <= .35):
            return False
    for key in ('ord','nik','dob'):
        scores=signals['cells'][key].get('weakest_digit', [])
        if len(scores)!=2 or not all(0 < x <= 1 for x in scores):
            return False
        if min(scores)<.90 and (key!='dob' or not du.get('separate_numbers')):
            return False
    return True


def bound_header(observations, document, source):
    if not source:
        return None
    confirmed=set()
    if set(observations) != {m["row_number"] for m in document["members"]}:
        return None
    for n,proof in observations.items():
        if (not proof or not proof.get('bound') or proof.get('row')!=n or proof.get('source')!=source
                or proof.get('identity')!=identity_hash(document)):
            return None
        value=proof.get('boxed_header')
        if not value:
            return None
        confirmed.add(value)
    if len(confirmed)!=1:
        return None
    header=confirmed.pop()
    if not grouped_value(header) or number_key(header)!=number_key(document['household'].get('kk_number_raw')):
        return None
    return header




def boxes(image, ocr):
    import cv2
    import numpy as np
    from nik_router.routing import box, namekey
    words = [(namekey(t), sc, box(poly)) for t, sc, poly in
             zip(ocr['rec_texts'], ocr['rec_scores'], ocr['rec_polys'])]
    titles = [b for t,sc,b in words if t=='KARTU KELUARGA' and sc>=.85 and b]
    if len(titles)!=1:
        return []
    title=titles[0]
    candidates=[b for t,sc,b in words if b and t.strip(' .:') in {'NO','NOMOR','NO KK','NOMOR KK'}
                and sc>=.75 and title[3]<b[1]<title[3]+2*(title[3]-title[1])
                and b[0]<title[0]]
    if len(candidates)!=1:
        return []
    x,y,xx,yy=map(round,candidates[0])
    height=yy-y
    if height<10:
        return []
    left=max(0,xx-round(height*.2));top=max(0,y-height)
    band=np.asarray(image.convert('L'))[top:yy+height,left:]
    # The two edges of a character box are separated by a consistent width.
    binary=cv2.adaptiveThreshold(band,255,cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                 cv2.THRESH_BINARY_INV,31,6)
    lines=cv2.morphologyEx(binary,cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT,(1,max(round(height*.55),6))))
    edges=sorted(cv2.boundingRect(c) for c in cv2.findContours(
        lines,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0])
    verticals=[(x+w/2,y,y+h) for x,y,w,h in edges if h>.60*height and w<height*.3
               and y<height*1.9 and y+h>height]
    pairs=[]
    for a,b in zip(verticals,verticals[1:]):
        if not .65*height<=b[0]-a[0]<=1.12*height:
            continue
        if pairs and pairs[-1][1]==a:
            return []
        pairs.append((a,b))
    if len(pairs)!=19:
        return []
    widths=[b[0]-a[0] for a,b in pairs]
    width=statistics.median(widths)
    if max(widths)>1.18*min(widths):
        return []
    breaks=[n for n,((_,a),(b,_)) in enumerate(zip(pairs,pairs[1:]),1) if b[0]-a[0]>.75*width]
    if breaks!=[2,10,15]:
        return []
    centers=[(a[1]+a[2]+b[1]+b[2])/4 for a,b in pairs]
    out=[]
    for i,(a,b) in enumerate(pairs):
        cy=statistics.median(centers[max(0,i-2):i+3])
        out.append((round(left+a[0]+2),round(top+cy-.53*width),
                    round(left+b[0]-2),round(top+cy+.53*width)))
    return out

def strip_cells(image,regions):
    """Group disjoint cells into a read-only strip, keeping every printed position."""
    from PIL import Image,ImageOps
    import numpy as np
    cells=[]
    for index,bounds in enumerate(regions):
        tile=image.crop(bounds).convert('L')
        # Never synthesize a digit to fill an empty or clipped box.
        raw=np.asarray(tile)
        lo,hi=np.percentile(raw,[3,85])
        if hi-lo<18:return {}
        ink=raw<(hi-(hi-lo)*.43)
        cols=np.where(np.sum(ink,axis=0)>=2)[0]
        ys=np.where(np.sum(ink,axis=1)>=2)[0]
        if len(cols)<2 or len(ys)<5:return {}
        left=max(0,int(cols[0])-1)
        right=min(tile.width,int(cols[-1])+2)
        cells.append(tile.crop((left,0,right,tile.height)))
    def strip(tiles):
        result=Image.new('L',(sum(t.width+1 for t in tiles)+2,max(t.height for t in tiles)+2),255)
        x=1
        for tile in tiles:
            result.paste(ImageOps.autocontrast(tile,cutoff=1),(x,1))
            x+=tile.width+1
        return result.convert('RGB')
    output={'line':strip(cells)}
    for i,(start,end) in enumerate(((0,2),(2,10),(10,15),(15,19))):
        output['part'+str(i)]=strip(cells[start:end])
    return output


def read_boxed_header(image, ocr, document, primary, hybrid, read_tiles):
    """Scan a boxed legacy header once per source. Never pass expected text to the scanner."""
    if document.get('layout_family') != 'legacy':
        return None
    regions = boxes(image, ocr)
    if not regions:
        return None
    tiles = strip_cells(image, regions)
    if len(tiles) != len(BOX_WIDTHS) + 1:
        return None
    reads = read_tiles(tiles)
    if not reads or set(reads) != set(tiles):
        return None
    return verified_header(document, primary, hybrid, verified_box_read(reads), ocr, regions)


def number_tiles(image):
    """Separate day and year without looking up the expected date."""
    import numpy as np
    if image.width < 16 or image.height < 4:
        return {}
    gray = np.asarray(image.convert('L'))
    low, middle, high = np.percentile(gray, [5, 80, 95])
    ink = gray < middle - max(12, (high-low)*.43)
    counts = ink.sum(0)
    bounds = [0]
    for center in (.25, .55):
        start, end = round(image.width*(center-.05)), round(image.width*(center+.05))
        cut = min(range(start,end+1),key=lambda x:(counts[x],abs(x-image.width*center)))
        bounds.append(cut)
    bounds.append(image.width)
    return {name:image.crop((bounds[n],0,bounds[n+1],image.height))
            for n,name in ((0,'day'),(2,'year'))}


def check_date_column(near, expected, pitch, slope, anchors, numeric_reader):
    """Cross-check DU words against a single optically located date, then verify both numeric parts."""
    result = dict(joined_birth="unverified", column_checked=False, separate_numbers=False)
    if not expected or not birth(expected) or pitch <= 0 or len(anchors) != 1:
        return result
    page_text, score, bounds = anchors[0]
    if not bounds or not .90 <= score <= 1:
        return result
    left, top, right, bottom = bounds
    if right-left < 1.2*pitch or bottom <= top:
        return result
    tokens = sorted(near,key=lambda w:w['bbox_pixels'][0])
    inside = []
    for item in tokens:
        x, y, xx, yy = item['bbox_pixels']
        if left <= (x+xx)/2 <= right and top <= (y+yy)/2 <= bottom:
            if x < left-.25*pitch or xx > right+.25*pitch or x >= xx or y >= yy:
                return result
            inside.append(item)
        elif re.search(r'[0-9]{4}',item.get('text') or '') or birth(item.get('text')):
            return result
    if len(inside)!=3:
        return result
    verdict = joined_date(inside,expected,pitch,slope)
    if verdict != "confirmed":
        return {**result,"joined_birth":verdict}
    day, month, year = (x['text'].strip() for x in inside)
    # Missing glyphs cannot contradict a printed digit. Do not translate letters into guessed digits.
    printed = ' '.join((day,month,year)).upper()
    text = ' '.join(page_text.upper().split())
    if len(printed)!=len(text):
        return result
    gaps = [i for i,(x,y) in enumerate(zip(text,printed)) if x!=y]
    if any(text[i].isdigit() for i in gaps):
        return {**result, "joined_birth":"conflict"}
    if len(gaps)>1 or any(i>=len(day) or not text[i].isalpha() for i in gaps):
        return result
    reads = numeric_reader()
    for label,target in (('day',day),('year',year)):
        pair = (reads or {}).get(label, [])
        if len(pair)!=2:
            return result
        for token in pair:
            if not 0 < token.get('confidence',0) <= 1 or not 0 < token.get('weakest_digit',0) <= 1:
                return result
            if token.get('text','').strip() != target:
                return result
    return dict(joined_birth="confirmed", column_checked=True, separate_numbers=True)
