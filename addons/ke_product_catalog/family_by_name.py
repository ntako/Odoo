"""
Famiglie per nome (2026-12-23): prodotti della stessa marca con lo stesso nome a parte colore, peso, misura.

Dove il fornitore non dice la famiglia (Amazon, inserzioni singole; listini Lineaeffe, Tubertini, Seika,
Trabucco; Pure Fishing senza "Master code") ogni colore o misura è diventato un prodotto: "AKAMI WILD 190 LONG
JERK MINNOW 34GR COL TOFU", "... COL STM". Qui solo il calcolo, senza Odoo: dal nome si toglie la parte che
cambia da una variante all'altra (colore, peso, lunghezza, diametro, misura egi) e quello che resta, con la
marca, è la chiave della famiglia (le parole, in qualsiasi ordine: "J-Braid X8 Grand" = "J-Braid Grand X8").
Una chiave contenuta in un'altra (almeno 2 parole) la assorbe: "wild 140" prende "wild 140 long jerk minnow".

Prudente per scelta: i numeri senza unità restano ("Wild 140" e "Wild 190" sono due modelli), e senza marca
non si raggruppa. Il risultato è da rivedere a mano.
"""
import re
from collections import defaultdict

# Da qui in poi il nome descrive la variante: " - COLORE STM", "COL TOFU", "Colore: Blu", "C726".
_VARIANT_START = re.compile(
    r'\s[-–—|]\s|(?<!\d),|,(?!\d)|\(|:|\bcol(?:ore|or|our)?\b\.?|\bc\.?\s?\d{2,4}\b|\btype\b', re.I)
# Misure con l'unità, prima o dopo il numero: "34GR", "16 g", "CM10,50", "0,06 mm", "135 m", "30lb", "x150m".
_NUM = r'\d+(?:[.,]\d+)?'
_UNIT = r'(?:g|gr|grs|grammi|grams?|mm|cm|m|mt|mtr|metri|lb|lbs|kg|oz|in|inch|yds)'
# Non "113 Gr. 0,20" (Tubertini Pro 113: l'unità va col numero dopo) né '"1M"' (un codice modello tra virgolette).
_MEASURE = re.compile(
    rf'(?<!["\'\d.,])x?{_NUM}\s*{_UNIT}\b(?!\.\s*\d)\.?|(?<![a-z]){_UNIT}\.?\s*{_NUM}(?![\d,]|\.\d)', re.I)
# Misure egi e diametri senza unità: "2.5", "3.0", "0,28".
_DECIMAL = re.compile(r'(?<![\d.,])\d{1,2}[.,]\d{1,2}(?![\d.,])')
_WORDS = re.compile(r'[a-z0-9]+')
COLORS = set("""
    red rosso rossa blue blu azzurro green verde white bianco bianca black nero nera pink rosa orange arancione
    arancio yellow giallo silver argento gold oro grey gray grigio brown marrone purple viola chartreuse
    multicolor multicolore multi dark light fluo fluoro glow holo uv wht blk chr natural naturale clear
    trasparente camo camou mirror lime olive tiger
""".split())
STOPWORDS = set("""
    per la le il lo i gli di da dei degli delle del della in con e ed a al alla su the for and with of to
    pesca fishing esca esche lure lures pz pcs pezzi set pack confezione bustina new nuovo filo
""".split())
# "Full Color Oita", "Soft TT Color": qui "color" fa parte del nome del modello, non introduce il colore.
_COLOR_IN_NAME = {'full', 'soft', 'tt', 'multi', 'true'}
MIN_PREFIX_WORDS = 2
MAX_KEY_WORDS = 5
# Una chiave che ne conterrebbe più di tante è un nome generico (una linea: "K-Karp", "Squid Jig"), non un modello.
MAX_ABSORBED = 4


# "Null" dove l'inserzione Amazon non aveva il dato ("DTD TOTANARA Null Diamond GLAVOC", 2026-12-23): non è nome.
_NULL = re.compile(r'\bnull\b', re.I)


def _clean(name):
    return ' '.join(_NULL.sub(' ', (name or '').strip()).split())


def _strip_brand(text, brand):
    if brand and text.casefold().startswith(brand.casefold()):
        return text[len(brand):]
    return text


def model_text(name, brand):
    """Il nome senza marca e senza la parte che cambia, come è scritto: "Wild 190 Long Jerk Minnow"."""
    text = _strip_brand(_clean(name), brand).lstrip(' -–—|,:')
    for match in _VARIANT_START.finditer(text):
        before = _WORDS.findall(text[:match.start()].casefold())
        if not before:
            continue
        if match.group().strip().lower().startswith('col') and before[-1] in _COLOR_IN_NAME:
            continue
        text = text[:match.start()]
        break
    # Il modello finisce dove comincia la prima misura: "4D LT Trout 15CM 40G S Pumpkin" → "4D LT Trout"
    # (misura e colore sono le varianti). Non se la misura è la prima cosa del nome.
    for regex in (_MEASURE, _DECIMAL):
        for match in regex.finditer(text):
            if _WORDS.findall(text[:match.start()].casefold()):
                text = text[:match.start()]
                break
    return text.rstrip(' -–—|,:(').strip()


# Codice del colore del fornitore in mezzo al nome: "C.070", "C070", "COL.526", "COL500", "C726".
_COLOR_CODE_IN_NAME = re.compile(r'(?<![\w.])(?:COL|C)\.?\s?\d{2,4}(?![\w,.]\d)\b', re.I)


# Diametro "D.0,125", pezzi "6pcs", "4 PZ": misure anche loro, non colore.
_OTHER_MEASURE = re.compile(r'(?<![a-z])D\.?\s?\d+[.,]\d+|\b\d+\s*(?:pcs|pc|pz|pezzi)\b\.?', re.I)


def color_from_label(label):
    """
    Il colore dalla parte del nome che cambia, tolte misure e codice colore: "CM11,50 GR31 C.070 GLOW.YELLOW" →
    "GLOW.YELLOW", "20G BLACK/RED/SILVER V2" → "BLACK/RED/SILVER V2". '' se non resta un nome (solo misure).
    """
    text = _OTHER_MEASURE.sub(' ', label or '')
    text = _MEASURE.sub(' ', text)
    text = _DECIMAL.sub(' ', text)
    text = _COLOR_CODE_IN_NAME.sub(' ', text)
    text = re.sub(r'\bcol(?:ore|or|our)?\b\.?:?', ' ', text, flags=re.I)
    text = ' '.join(text.split()).strip(' -–—|,:;/#*')
    return text if re.search(r'[A-Za-zÀ-ÿ]{2}', text) else ''


def variant_label(name, brand, model):
    """La parte che cambia: "34GR COL TOFU" da "AKAMI WILD 190 LONG JERK MINNOW 34GR COL TOFU". '' se non c'è."""
    text = _strip_brand(_clean(name), brand).lstrip(' -–—|,:')
    if model and text.casefold().startswith(model.casefold()):
        return text[len(model):].strip(' -–—|,:').strip()
    # Stesse parole in un altro ordine ("J-Braid X8 Grand" / "J-Braid Grand X8"): via le prime finché sono del modello.
    model_words = set(_WORDS.findall(model.casefold()))
    tokens = text.split()
    while tokens and set(_WORDS.findall(tokens[0].casefold())) <= model_words and _WORDS.findall(tokens[0].casefold()):
        tokens.pop(0)
    return ' '.join(tokens).strip(' -–—|,:').strip()


def name_key(name, brand):
    """Parole che identificano il modello: marca e parte variabile tolte. '' se non resta nulla."""
    text = model_text(name, brand)
    text = _MEASURE.sub(' ', text)
    text = _DECIMAL.sub(' ', text)
    words = [w for w in _WORDS.findall(text.casefold()) if w not in STOPWORDS and w not in COLORS]
    if brand:
        brand_words = set(_WORDS.findall(brand.casefold()))
        words = [w for w in words if w not in brand_words]
    return ' '.join(sorted(set(words[:MAX_KEY_WORDS])))


def _code_stem(codes):
    """Inizio comune dei codici (senza il prefisso del fornitore): "538501", "538506" → "5385"."""
    codes = [re.sub(r'^[A-Za-z]+-', '', c or '') for c in codes]
    if not all(codes):
        return ''
    stem = codes[0]
    for code in codes[1:]:
        while not code.startswith(stem):
            stem = stem[:-1]
    return stem


def group_by_name(items):
    """
    items: [{'id', 'name', 'brand', 'code'}] (un prodotto ciascuno). Ritorna le famiglie con almeno 2 prodotti:
    [{'brand', 'key', 'ids', 'codes_alike', 'name', 'labels'}], ordinate per marca e chiave. codes_alike: i
    codici hanno un inizio comune lungo (stesso modello anche per il fornitore) → più sicura. name: marca e
    modello come scritti nel nome più corto del gruppo; labels: {id: parte del nome che cambia}.
    """
    by_brand = defaultdict(lambda: defaultdict(list))
    for item in items:
        brand = (item.get('brand') or '').strip()
        key = name_key(item.get('name'), brand)
        if brand and key:
            by_brand[brand][key].append(item)
    out = []
    for brand, keys in by_brand.items():
        # Una chiave (almeno 2 parole) assorbe quelle che la contengono; se ce n'è più d'una, la più lunga.
        parent_of = {}
        for key in sorted(keys, key=lambda k: (len(k.split()), k)):
            words = set(key.split())
            parents = [p for p in keys if p != key and len(p.split()) >= MIN_PREFIX_WORDS
                       and set(p.split()) < words and p not in parent_of]
            if parents:
                parent_of[key] = max(parents, key=lambda p: (len(p.split()), p))
        children = defaultdict(list)
        for key, parent in parent_of.items():
            children[parent].append(key)
        generic = {p for p, kids in children.items() if len(kids) > MAX_ABSORBED}
        merged = defaultdict(list)
        for key in keys:
            parent = parent_of.get(key)
            merged[key if parent is None or parent in generic else parent].extend(keys[key])
        for key, members in merged.items():
            if len(members) < 2:
                continue
            codes = [m.get('code') or '' for m in members]
            stem = _code_stem(codes)
            shortest = min((len(re.sub(r'^[A-Za-z]+-', '', c)) for c in codes), default=0)
            # Nome della famiglia: il modello di chi ha proprio questa chiave (non uno assorbito), il più corto.
            own = [m for m in keys.get(key, ())] or members
            model = min((model_text(m.get('name'), brand) for m in own), key=lambda t: (len(t), t))
            # La marca come è scritta nel nome ("AKAMI WILD 190"), se il nome comincia con lei.
            written = next((_clean(m['name'])[:len(brand)] for m in own
                            if _clean(m.get('name')).casefold().startswith(brand.casefold())), brand)
            name = f'{written} {model}'
            labels = {}
            for m in members:
                label = variant_label(m.get('name'), brand, model)
                if not label:   # nome uguale al modello o scritto in un altro ordine: tutto il nome senza marca
                    label = _strip_brand(_clean(m.get('name')), brand).strip(' -–—|,:')
                labels[m['id']] = label
            out.append({'brand': brand, 'key': key, 'ids': [m['id'] for m in members],
                        'codes_alike': bool(stem) and shortest > 0 and len(stem) >= max(4, shortest - 3),
                        'name': name.strip(), 'labels': labels})
    return sorted(out, key=lambda g: (g['brand'].casefold(), g['key']))
