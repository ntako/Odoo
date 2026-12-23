"""
Specifiche dalla descrizione del fornitore (2026-11-28).

Molte righe dei cataloghi hanno le colonne delle specifiche vuote e le misure solo nella descrizione:
Pure Fishing (3.415 righe del file di novembre 2026: "3D NEEDLE JIG 17CM 60G S PBS"), Lineaeffe e Tubertini
("FF GT SPINNING MT.2,43 GR.5-20", "M.Filo Erre Tre Mt.1000 D.0,180"), Trabucco ("R.PRO CORSARO*F*ZPK*100mm/14g").

Le unità si scrivono prima ("MT.2,43", "GR.80", "D.0,20", "DIAM.0,14") o dopo il numero ("17CM", "2.2g",
"0.18MM", "4.25 M"): per ogni unità si prova la lettura che dà un valore valido, prima quella con il numero
dopo l'unità. Si scartano le dimensioni di una scatola ("180X80X45 MM") e i codici modello ("S812M": "M" da
sola vale solo dopo uno spazio o un simbolo).

Cosa si legge:
- lunghezza (cm, mm, m, mt); in mm sotto i 3 mm è un diametro;
- diametro ("D.0,20", "DIAM.0,14", "Ø0,30", "0.18MM");
- peso (g, gr, kg); un intervallo ("GR.5-20", "7-28G") è la grammatura di lancio, e lo è anche un peso
  solo se la riga è una canna; i kg di un filo (c'è un diametro) sono il carico di rottura;
- misura dell'amo ("4/0", "#06"), pezzi ("25PCS", "Pz.15"; in una canna sono le sezioni);
- colore: "COL. RED/BLUE" o, per le sigle (Pure Fishing "S PFGD PHP"), dal vocabolario che chi chiama
  impara dalle righe dello stesso file che hanno sia la descrizione sia il colore (ColorLexicon).
"""
import re

from .spec_rules import parse_spec

TEXT_SPECS = ('length', 'diameter', 'weight', 'casting_weight', 'breaking_strength', 'hook_size', 'pieces',
              'sections', 'color', 'line_rating', 'size', 'assembly', 'stiffness', 'thickness')

_NUM = r'\d+(?:[.,]\d+)?'
_RANGE = rf'{_NUM}(?:\s*-\s*{_NUM})?'
_UNIT_RE = re.compile(r'(?<![A-Za-z])(GRAMS?|DIAM|DI|MT|MM|CM|GR|KG|G|M|D|Ø)(?![A-Za-z])', re.I)
_SECTIONS = re.compile(r'(?<![\d.,])(\d{1,2})\s*SEC\b', re.I)
_CAST_RANGE = re.compile(rf'{_NUM}\s*-\s*{_NUM}\s*(?:GR?|GRAMS?)\b|(?:GR?)\.\s*{_NUM}\s*-\s*{_NUM}', re.I)
_AFTER = re.compile(rf'(\s*)(\.?)(\s*)({_RANGE})(?![\d.,]*\s*[xX]\s*\d)')
# Prima del numero: inizio, un simbolo o una lettera (non "x": "14X10X3,4 CM" è una scatola).
_BEFORE = re.compile(rf'(^|[^A-Za-z\d.,\-]|(?<=[A-Za-z])\.|[A-WYZa-wyz])({_RANGE})(\s*)$')
# Fili, cavi, terminali: i kg sono il carico di rottura anche senza diametro ("CAV.ACC… CM.45 KG.15").
_LINE_WORDS = re.compile(r'\b(fil[oi]|nylon|mono\w*|braid\w*|trecc\w*|cav\.?|cavo|leader|terminal\w*|fluoro\w*|'
                         r'dyneema|line)\b', re.I)
_TRABUCCO_DIAMETER = re.compile(r'\*\s*(0[.,]\d{1,3})(?![\d.,])')
_LEN = {'mm': 'mm', 'cm': 'cm', 'm': 'm', 'mt': 'm'}
_MASS = {'g': 'g', 'gr': 'g', 'gram': 'g', 'grams': 'g', 'kg': 'kg'}
_ROD_WORDS = re.compile(r'\b(rod|rods|canna|canne|cann\.|combo|combos)\b', re.I)
# "4/0", "#06"; non "#2.5" (misura di una totanara), non "#04/0.37" (Sabiki: amo 4, poi i diametri) né "#2-3" (classe di una coda di topo).
_HOOK = re.compile(r'(?<![\d/])(\d{1,2}/0)(?![\d/.,])|#\s*(\d{1,2}(?:/0(?![.,\d]))?)(?![\d-]|[.,]\d)')
# "25PCS", "Pz.5"; non "Lb 200 Pz.3" né "Size 10-20 Pz.15" (il numero prima non è dei pezzi: "Pz." ha il suo).
_PIECES = re.compile(r'(?<![\d.,])(\d{1,4})\s*(?:PCS|PZ|PC)\b(?!\.\s*\d)|\bPZ\.?\s*(\d{1,4})\b', re.I)
# Classe della coda di una canna o di un mulinello da mosca (2026-12-01): "#7" dopo la lunghezza in piedi
# ("9'#8", "12'0/#7\"", "10'6 #7/8\"", "7'6(3pcs)/#4\"") o due classi vicine ("#2/3", "#7/9"). Non è la misura
# dell'amo. "#1/4,7x10mm" (stopper) e "#4/10mm" no: classi lontane o seguite da una misura.
# Solo dopo la lunghezza in piedi (2026-12-01): "2.5g/#04" di un'esca è l'amo, non una classe da mosca.
_FLY_CLASS = re.compile(r'''\d'(?:\d{1,2})?(?:''|")?\s*/?\s*#\s*(\d{1,2}(?:[/-]\d{1,2})?)(?![\d.,])''')
_FLY_PAIR = re.compile(r'(?<![\w/])#\s*(\d{1,2})([/-])(\d{1,2})(?![\d.,/]|\s*(?:kg|lbs?|g|oz)\b)', re.I)
# Taglia di pinne, mute, calzari (2026-12-01, fotolistino C4): "tg.36/37", "- tg. XL", "STONE-36/37".
_SIZE_TG = re.compile(r'(?:\btg\.?\s*|(?<=[A-Za-z])-\s*|\s-\s*)(\d{2}\s*/\s*\d{2})(?![\d/])'
                      r'|\btg\.?\s*(XXS|XS|S|M|ML|L|XL|XXL|XXXL|[2-5]XL|\d)\b'
                      r'|(?<=\dmm)\s+(XXS|XS|S|M|ML|L|XL|XXL|XXXL)\s*$', re.I)
_FINS = re.compile(r'\b(pinn[ae]|monopinna|pal[ae]|fins?|blades?)\b', re.I)
# Neoprene: "2.0mm" di guanti, mute, calzari è lo spessore, non un diametro.
_NEOPRENE = re.compile(r'\b(guant\w*|mut[ae]|calzar\w*|giacca|pantalon\w*|cappucc\w*|sottomuta|neopren\w*|gloves?|wetsuit)\b', re.I)
_STIFF_WORD = re.compile(r'\b((?:extra\s*)?(?:soft|medium|hard))\b', re.I)
# "COL." o "COL " staccato: non "Coltello RONIN nero" (2026-12-01).
_COLOR = re.compile(r'\bCOL(?:\.\s*|\s+)([^*|]+?)(?=\s+(?:MIS|CM|MM|MT|GR|G|KG|D|DIAM)\b\.?|\s*[*|]|$)', re.I)
_NOISE = re.compile(r'\b(\d+\s*(?:PCS|PZ|PC)|BULK|PZ\.?\s*\d+|\d+p\d+\w*)\b', re.I)


def _fly_class(text):
    """(classe, span) della coda da mosca nel testo, o None."""
    m = _FLY_CLASS.search(text)
    if m:
        low, _sep, high = m.group(1).replace('-', '/').partition('/')
        if not high or 0 < int(high) - int(low) <= 2:
            return m.group(1), m.span()
    m = _FLY_PAIR.search(text)
    if m and 0 < int(m.group(3)) - int(m.group(1)) <= 2:
        return f'{m.group(1)}{m.group(2)}{m.group(3)}', m.span()
    return None


def is_rod(text):
    """Il testo (descrizione o categoria del fornitore) parla di una canna: un peso da solo è la grammatura."""
    return bool(_ROD_WORDS.search(text or ''))


def _num(text):
    return float(text.replace(',', '.'))


def _quantities(text):
    """
    [(unità, [(numero, inizio, fine)…])]: per ogni unità le letture possibili in ordine di preferenza — numero
    attaccato prima ("0.18MM", "17CM"), unità col punto prima del numero ("MT.2,43", "D. 0,20"), numero
    staccato prima ("4.25 M", "50-100 GR."). "SILENCER MONO 0.18MM 150M": 0,18 mm e 150 m, non "MM 150".
    """
    out = []
    for m in _UNIT_RE.finditer(text):
        unit = m.group(1).lower()
        ranked = []
        before = None if unit in ('d', 'di', 'diam') else _BEFORE.search(text[:m.start()])   # "3D" non è un diametro
        # "0,12 Ø" (Sbirulino SEKUR, 2026-12-23): il simbolo dopo il numero solo con un decimale da filo.
        if before and unit == 'ø' and not re.fullmatch(r'0[.,]\d{1,3}', before.group(2).strip()):
            before = None
        if before and not before.group(2).startswith('00'):
            glued_to_letters = before.group(1)[-1:].isalpha()
            # Numero attaccato a lettere ("PULSET14CM" sì, "S812M" no: codice modello).
            # Staccato dall'unità e attaccato a lettere ("MOD.F005 MM"): un codice, non una misura.
            if not (glued_to_letters and (unit in ('m', 'mt') or before.group(3))):
                rank = 1 if not before.group(3) else 3
                ranked.append((rank, before.group(2), before.start(2), m.end()))
        after = _AFTER.match(text, m.end())
        # "Ø 0,16": il simbolo del diametro vale anche staccato dal numero.
        if after and unit != 'm' and (after.group(2) or unit == 'ø' or not (after.group(1) or after.group(3))):
            # "M.4-8" non è una lunghezza ("4.25 M.4-8 Gr."): "M" da sola vale solo dopo il numero.
            ranked.append((2, after.group(4), m.start(), after.end()))
        ranked.sort(key=lambda r: r[0])
        if ranked:
            out.append((unit, [(n.replace(' ', ''), s, e) for _r, n, s, e in ranked]))
    for m in _TRABUCCO_DIAMETER.finditer(text):
        out.append(('d', [(m.group(1), m.start(), m.end())]))
    return out


def specs_from_text(text, codes=None, rod=None):
    """
    {codice: valore di specifica (come parse_spec)} letti dalla descrizione. codes: solo questi (None: tutti
    quelli di TEXT_SPECS tranne il colore da sigla). rod: la riga è una canna (None: lo dice il testo).
    """
    text = re.sub(r'\s+', ' ', str(text or '')).strip()
    if not text:
        return {}
    wanted = set(codes or TEXT_SPECS)
    rod = is_rod(text) if rod is None else rod
    found, used = {}, []

    def take(code, value, span):
        if code in wanted and code not in found and value:
            spec = parse_spec(code, [value])
            if spec:
                found[code] = spec
                used.append(span)
                return True
        return False

    quantities = _quantities(text)
    rodlike = rod or bool(_CAST_RANGE.search(text))

    def overlaps(start, end):
        return any(s < end and start < e for s, e in used)

    # Prima i diametri (D., DIAM., Ø, mm sotto 3): dicono se i kg sono un carico di rottura.
    for unit, readings in quantities:
        for number, start, end in readings:
            if '-' in number or overlaps(start, end):
                continue
            if unit in ('d', 'di', 'diam', 'ø') or (unit == 'mm' and _num(number) < 3 and not _NEOPRENE.search(text)):
                if take('diameter', f'{number} mm', (start, end)):
                    break
    for unit, readings in quantities:
        for number, start, end in readings:
            if overlaps(start, end):
                continue
            if '-' in number:
                low, high = (_num(x) for x in number.split('-'))
                if unit in _MASS and low < high and take(
                        'casting_weight', f'{number.replace(".", ",")} {_MASS[unit]}', (start, end)):
                    break
                continue
            if unit == 'mm' and _NEOPRENE.search(text):
                # Guanti, mute, calzari: i mm sono lo spessore ("3mm giacca"), mai una lunghezza (2026-12-01).
                if take('thickness', f'{number} mm', (start, end)):
                    break
                continue
            if unit in _LEN and not (unit == 'mm' and _num(number) < 3):
                # Canna (o grammatura di lancio nel testo): "662M", "702M" sono modelli, non 662 m.
                if _LEN[unit] == 'm' and rodlike and _num(number) > 6:
                    continue
                if take('length', f'{number} {_LEN[unit]}', (start, end)):
                    break
            elif unit in _MASS:
                code = 'breaking_strength' if unit == 'kg' and ('diameter' in found or _LINE_WORDS.search(text)) else \
                    'casting_weight' if rod else 'weight'
                value = f'{number.replace(".", ",")} {_MASS[unit]}' if code == 'casting_weight' else f'{number} {_MASS[unit]}'
                if take(code, value, (start, end)):
                    break
    # Lunghezza in metri da canna (1–15 m) con un solo peso in grammi: è una canna anche senza la parola
    # ("LF GAURA PRO CAST MT.4,20 GR.180", "Ashent Mt.2,25 Gr.150"): il peso è la grammatura di lancio.
    length = found.get('length')
    weight = found.get('weight')
    if weight and length and length[2] == 'm' and 1 <= length[1] <= 15 and weight[2] == 'g' \
            and 'casting_weight' in wanted and 'casting_weight' not in found:
        cast = parse_spec('casting_weight', [f'{weight[1]:g} g'.replace('.', ',')])
        if cast:
            found['casting_weight'] = cast
            del found['weight']
    fly = _fly_class(text)
    if fly:
        take('line_rating', '#' + fly[0], fly[1])
    hook = _HOOK.search(text)
    if hook and not (fly and fly[1][0] < hook.end() and hook.start() < fly[1][1]):
        take('hook_size', hook.group(1) or hook.group(2), hook.span())
    sections = _SECTIONS.search(text)
    if sections:
        take('sections', sections.group(1), sections.span())
    pieces = _PIECES.search(text)
    if pieces:
        # Canne: "2PCS" sono le sezioni, non i pezzi della confezione.
        take('sections' if rod else 'pieces', pieces.group(1) or pieces.group(2), pieces.span())
    size = _SIZE_TG.search(text)
    if size:
        take('size', re.sub(r'\s+', '', size.group(1) or (size.group(2) or size.group(3)).upper()), size.span())
    if _FINS.search(text):
        # Pinne e pale: "soft"/"medium" è la durezza; montate se non dice "smontata" (solo con la taglia: pinne).
        stiff = _STIFF_WORD.search(text) or re.search(r'\bdurezza\s+(\d{1,2})\b', text, re.I)
        if stiff:
            take('stiffness', stiff.group(1), stiff.span())
        if re.search(r'smontat', text, re.I):
            take('assembly', 'smontata', (0, 0))
        elif 'size' in found and re.search(r'\b(pinn[ae]|monopinna)\b', text, re.I):
            take('assembly', 'montata', (0, 0))
    color = _COLOR.search(text)
    if color and 'color' in wanted:
        take('color', color.group(1).strip(' .-/'), color.span())
    return found


def color_tail(text):
    """
    Sigla del colore in fondo a una descrizione con misure ("3D NEEDLE JIG 15CM 40G S PFGD PHP" → "S PFGD PHP";
    "CRAFT CANNIBAL PT 6.5CM 4G ROACH 50PCS" → "ROACH"): il testo dopo l'ultima misura, senza pezzi e "BULK".
    Vuota se la descrizione non ha misure.
    """
    text = re.sub(r'\s+', ' ', str(text or '')).strip()
    spans = [readings[0][1:] for _u, readings in _quantities(text)]
    hook = _HOOK.search(text)
    if hook:
        spans.append(hook.span())
    if not spans:
        return ''
    tail = _NOISE.sub(' ', text[max(e for _s, e in spans):])
    tail = re.sub(r'\s+', ' ', tail).strip(' *|/-.,')
    if _UNIT_RE.fullmatch(tail):
        return ''
    return tail if 0 < len(tail) <= 40 and re.search(r'[A-Za-z]', tail) else ''


def _key(text):
    return re.sub(r'[^a-z0-9]+', ' ', (text or '').casefold()).strip()


class ColorLexicon:
    """
    Sigle di colore → nome del colore, imparate dalle righe che hanno sia la descrizione sia il colore
    ("…15CM 40G S PFGD PHP" con "Pink Flash Glow Dots Photo Print"). Una sigla che nel file vale per colori
    diversi non si usa. Anche il nome stesso vale come sigla ("ROACH" → "Roach").
    """

    def __init__(self):
        self._seen = {}
        self._manual = {}

    def teach(self, code, color):
        """
        Sigla scritta a mano (dizionario del preset, "S MAC AYU = Mackerel Ayu"): vale sopra quelle imparate.
        Anche senza la lettera dell'azione davanti ("MAC AYU" vale per "S MAC AYU" e "FS MAC AYU").
        """
        key, color = _key(code), (color or '').strip()
        if key and color:
            self._manual[key] = color

    def _manual_for(self, key):
        if not key or not self._manual:
            return None
        if key in self._manual:
            return self._manual[key]
        first, _sp, rest = key.partition(' ')
        return self._manual.get(rest) if rest and len(first) <= 3 else None

    def learn(self, text, color):
        color = (color or '').strip()
        if not color:
            return
        for key in {_key(color_tail(text)), _key(color)} - {''}:
            self._seen.setdefault(key, set()).add(color)

    def lookup(self, text):
        """
        (colore o None, sigla): la sigla solo se assomiglia a quelle che il file spiega (stessa prima parola:
        "S PBS" come "S FULL GLOW"); altrimenti è un'altra parola in fondo alla descrizione ("Spin", "X3 pack").
        """
        tail = color_tail(text)
        key = _key(tail)
        manual = self._manual_for(key)
        if manual:
            return manual, tail
        colors = self._seen.get(key) if key else None
        if colors and len(colors) == 1:
            return next(iter(colors)), tail
        first = key.split(' ')[0] if key else ''
        alike = first and len(first) <= 3 and any(k != key and k.split(' ')[0] == first for k in self._seen)
        return None, tail if alike else ''


# Ordine dei valori di un attributo (2026-11-29): per grandezza, non per data di creazione ("6 cm, 9 cm,
# 15 cm", non "15 cm, 9 cm, 6 cm"). Unità diverse ricondotte a una sola; il primo numero del testo decide.
_SORT_UNITS = {'mm': 0.001, 'cm': 0.01, 'm': 1, 'mt': 1, 'km': 1000, 'g': 1, 'gr': 1, 'kg': 1000,
               'oz': 28.35, 'lb': 453.6, 'lbs': 453.6}
_SORT_NUM = re.compile(r'(\d+(?:[.,]\d+)?)\s*([a-z]{1,3})?(?![a-z])', re.I)
_SORT_HOOK = re.compile(r'^\s*#?\s*(\d{1,2})\s*/\s*0\b')


def value_sort_key(text, code=None):
    """
    Chiave per ordinare i valori di una specifica: prima i numerici, dal più piccolo; poi i testi in ordine
    alfabetico. Misura dell'amo dalla più piccola: 10, 8 … 1, poi 1/0, 2/0 … (più grande il numero, più
    piccolo l'amo, fino a 1; poi n/0 cresce).
    """
    text = (text or '').strip()
    folded = text.casefold()
    if code == 'hook_size':
        hook = _SORT_HOOK.match(text)
        if hook:
            return (0, int(hook.group(1)), folded)
        found = _SORT_NUM.search(text)
        if found:
            return (0, -_num(found.group(1)), folded)
        return (1, 0, folded)
    found = _SORT_NUM.search(text)
    if not found:
        return (1, 0, folded)
    factor = _SORT_UNITS.get((found.group(2) or '').lower(), 1)
    return (0, _num(found.group(1)) * factor, folded)
