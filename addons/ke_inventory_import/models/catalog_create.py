"""
Import del catalogo fornitore integrato con i prodotti esistenti (2026-11-20).

Con "Crea gli articoli mancanti", prima dell'arricchimento (enrich.py):
1. riga che corrisponde a un prodotto ARCHIVIATO (codice con prefisso, codice nudo come negli import di
   marzo, EAN) → riattivato e col codice giusto, mai un doppione (Odoo rifiuterebbe anche l'EAN);
2. riga senza prodotto → creata DENTRO la sua famiglia del fornitore: aggiunta come variante alla famiglia
   che c'è già in Odoo (stesso codice famiglia), oppure in una famiglia nuova insieme alle altre righe
   della stessa famiglia; una famiglia di una riga sola è un prodotto semplice.
Poi l'arricchimento riempie tutto (testi, specifiche, costo, marca, immagini) e alla fine i nomi
(ke_apply_supplier_names) per i prodotti creati o riattivati.

Famiglia di una riga: la colonna "codice famiglia"; se manca, il nome famiglia; se il file non ha
famiglie e il preset lo chiede, il nome dell'articolo senza le misure finali ("Marginal Carp X 1,50 Mt."
→ "Marginal Carp X"; Trabucco: la parte prima di "*"). Righe senza codice con un nome famiglia (righe di
intestazione, es. il fotolistino C4) valgono per le righe che seguono.
"""
import re

_UNIT_WORDS = {'mt', 'm', 'mm', 'cm', 'gr', 'g', 'kg', 'lb', 'lbs', 'pz', 'pcs', 'nr', 'n', 'misura', 'size',
               'tg', 'taglia', 'ml', 'lt', 'l', 'oz', 'xs', 's', 'xl', 'xxl', 'xxxl', 'cl', 'mis'}


def name_stem(text):
    """Nome dell'articolo senza le misure finali (famiglia ricavata dal nome)."""
    text = re.sub(r'\s+', ' ', (text or '').split('*')[0]).strip()
    text = re.sub(r'[!#]+$', '', text).strip()
    tokens = text.split(' ')
    while len(tokens) > 1 and (re.search(r'\d', tokens[-1]) or tokens[-1].lower().strip('.,') in _UNIT_WORDS):
        tokens.pop()
    return ' '.join(tokens).strip(' -,.') or text


def first_value(row, lines, value_fn):
    return next((v for v in (re.sub(r'\s+', ' ', value_fn(row, l)).strip() for l in lines) if v), '')


_COLORS = (r'ner[oa]|bianc[oa]|blu|grigi[oa]|ross[oa]|giall[oa]|verde|arancio(?:ne)?|argento|oro|fuxia|rosa|'
           r'black|white|blue|grey|gray|red|yellow|green|orange|silver|gold|pink')
_SIZES = r'(?:XXS|XS|S|M|ML|L|XL|XXL|XXXL|[2-5]XL)'
# Valore di una riga che è un dettaglio della variante, non un nome di articolo (C4, 2026-12-01).
_VARIANT_DETAIL = re.compile(
    rf'(?:extra\s*)?(?:soft|medium|hard)(?:\s*[/-]\s*(?:extra\s*)?(?:soft|medium|hard))?'
    rf'|\d+(?:[.,]\d+)?\s*(?:mm|cm|kg|gr?|mt|m)?\.?'
    rf'|{_SIZES}(?:\s*/\s*{_SIZES})?|\d{{2}}\s*/\s*\d{{2}}'
    rf'|(?:{_COLORS})(?:\s*[/-]\s*(?:{_COLORS}))?', re.I)


_COLOR_WORDS = (r'ner[oa]|bianc[oa]|blu|grigi[oa]|ross[oa]|giall[oa]|verde|arancio(?:ne)?|argento|oro|fuxia|fucsia|'
                r'rosa|viola|azzurr[oa]|black|white|blue|grey|gray|red|yellow|green|orange|silver|gold|pink')
# Colore dentro un nome ("MELTEMI BLU FLUO con…", "Maschera SKYLINE blu chiaro antifog", "RONIN nero"): parole di
# colore con i loro modificatori, separate da spazi o "/" (2026-12-01).
_COLOR_RUN = re.compile(rf'(?<![\w-])(?:{_COLOR_WORDS})(?:(?:\s+|\s*/\s*)(?:{_COLOR_WORDS}|fluo|chiaro|scuro|jeans|opaco|'
                        rf'lucido))*(?![\w-])', re.I)
# Pezzo di una muta: famiglie diverse ("MUTA CAMOSKIN MED - Giacca", "… - Pantalone").
_GARMENT = [(re.compile(r'\bgiacc[ah]e?\b', re.I), 'Giacca'),
            (re.compile(r'\bpantalon[ei]|\bpant\.|\bcalzon[ei]\b', re.I), 'Pantalone'),
            (re.compile(r'\bsalopette\b', re.I), 'Salopette'), (re.compile(r'\blong\s*john\b', re.I), 'Long John')]


def split_color(name):
    """(modello senza il colore, colore) di un nome; colore '' se il nome non ne ha o è solo un colore."""
    text = re.sub(r'(?i)(fluo)(con)\b', r'\1 \2', name or '')        # "BLU FLUOcon reggi…" (refuso nel listino)
    found = list(_COLOR_RUN.finditer(text))
    if not found:
        return name, ''
    model = re.sub(r'\s+', ' ', _COLOR_RUN.sub(' ', text)).strip(' -/,')
    if not re.search(r'[A-Za-z]{2}', model):
        return name, ''
    return model, ' '.join(m.group(0) for m in found)


class RowFamilies:
    """Famiglia del fornitore di ogni riga, con le righe di intestazione che valgono per le successive."""

    def __init__(self, lines_by, options, value_fn):
        self.ref_lines = lines_by('_supplier_family_ref')
        self.name_lines = lines_by('_supplier_family_name')
        self.item_name_lines = lines_by('name') + lines_by('_supplier_name')
        self.from_name = options.get('family_from_name')
        # Linea dal codice (2026-12-01): con le famiglie dal nome, articoli con lo stesso nome ma linee di codice
        # diverse sono famiglie diverse (Trabucco "AKURA.20": 025-05 = 7000, 025-10 = altro amo; Lineaeffe
        # "GALL.LF.P/S ASTA VETRO": 4113, 4115… sono galleggianti diversi).
        pattern = (options.get('family_code_regex') or '').strip()
        self.code_line = re.compile(pattern) if pattern else None
        self.line_items = {}
        self.value = value_fn
        self.current = ('', '')
        self.color = ''           # colore della riga letto dal suo nome (C4): specifica Colore

    def of(self, row, code):
        """(codice famiglia, nome famiglia) della riga; per una riga di intestazione la ricorda e torna None."""
        ref = first_value(row, self.ref_lines, self.value)
        name = first_value(row, self.name_lines, self.value)
        if not code:
            if ref or name:
                self.current = (ref, name)
            return None
        # Intestazione (C4: riga senza codice con il modello, "PINNE UP"): vale lei se il valore della riga è solo un
        # dettaglio della variante ("SOFT", "5 mm", "25", "L/XL", "nero": durezza, spessore, taglia, colore), che
        # diventa una specifica. Prima la famiglia diventava "SOFT", "MEDIUM", "5 mm" (2026-12-01). Un nome vero
        # ("Portachiavi Apneista carbonio" sotto "SLEEVES") resta la famiglia della riga: sotto le intestazioni
        # generiche ci sono articoli diversi.
        self.color = ''
        if not ref and any(self.current) and (not name or _VARIANT_DETAIL.fullmatch(name)):
            if name and _COLOR_RUN.fullmatch(name):
                self.color = name                                   # "nero" sotto "Stringinaso ZETA plastic"
            ref, name = self.current
            # Mute: giacca e pantalone sono prodotti diversi (2026-12-01).
            item = first_value(row, self.item_name_lines, self.value)
            piece = next((label for rx, label in _GARMENT if rx.search(item)), None)
            if piece and name:
                ref, name = f'{ref or "N:" + name.casefold()}|{piece.casefold()}', f'{name} - {piece}'
        elif not ref and name and any(self.current):
            # Modello e colore nel nome della riga ("MELTEMI BIANCO con reggi cinghiolo"): famiglia = il modello,
            # il colore diventa una specifica. "antifog" resta nel modello: antifog e normale restano separati.
            model, color = split_color(name)
            if color:
                name, self.color = model, color
        elif not ref and not name:
            ref, name = self.current
        if not ref and name:
            ref = 'N:' + name.casefold()
        if not ref and self.from_name and self.code_line:
            line = self.code_line.search(str(code).strip())
            if line:
                # Stesso nome E stessa linea: la linea divide le famiglie dal nome, non unisce nomi diversi (una
                # linea di codice può essere una categoria: Lineaeffe 1206 = più mulinelli, Trabucco 188-08 = esche).
                item = first_value(row, self.item_name_lines, self.value)
                stem = name_stem(item)
                ref = 'L:' + (line.group(1) if line.groups() else line.group(0)) + '|' + stem.casefold()
                self.line_items.setdefault(ref, []).append(item)
                return ref, stem
        if not ref and self.from_name:
            stem = name_stem(first_value(row, self.item_name_lines, self.value))
            if stem:
                ref, name = 'N:' + stem.casefold(), stem
        return ref, name


def _line_name(items):
    """Nome di una linea: le parole iniziali uguali in tutti i suoi articoli (punti e maiuscole a parte)."""
    # Gli asterischi di Trabucco separano le parti del nome ("PULSE * SPIN MASTER * 2102"): come spazi.
    texts = [re.sub(r'\s+', ' ', re.sub(r'\s*\*\s*', ' ', t or '')).strip() for t in items if t]
    if not texts:
        return ''
    if len(texts) == 1:
        # Un articolo solo: via la misura dopo l'ultimo asterisco ("AKURA.20 B.x15ami 6001*02"), se no le misure finali.
        raw = next(t for t in items if t)
        if '*' in raw:
            return re.sub(r'\s+', ' ', re.sub(r'\s*\*\s*', ' ', raw.rsplit('*', 1)[0])).strip(' -,.')
        return name_stem(texts[0])
    split = [t.split(' ') for t in texts]
    key = lambda w: re.sub(r'[.\s]', '', w).casefold()
    words = []
    for i, word in enumerate(split[0]):
        if all(len(s) > i and key(s[i]) == key(word) for s in split[1:]):
            words.append(word)
        else:
            break
    return ' '.join(words).strip(' -,.') or name_stem(texts[0])


def line_names(line_items):
    """{ref linea: nome}; due linee con lo stesso nome prendono anche il codice ("… ASTA VETRO 4113")."""
    names = {ref: _line_name(items) for ref, items in line_items.items()}
    seen = {}
    for ref, name in names.items():
        seen.setdefault(name.casefold(), []).append(ref)
    for refs in seen.values():
        if len(refs) > 1:
            for ref in refs:
                names[ref] = f'{names[ref]} {ref[2:].split("|")[0]}'.strip()
    return names


def archived_index(env, prefix, code_key, ean_key):
    """Varianti archiviate (o di prodotti archiviati): codice con prefisso, codice nudo, EAN → id."""
    env.flush_all()
    env.cr.execute("""
        SELECT pp.id, pp.default_code, pp.barcode FROM product_product pp
          JOIN product_template pt ON pt.id = pp.product_tmpl_id
         WHERE NOT (pp.active AND pt.active)""")
    by_code, by_raw, by_ean = {}, {}, {}
    prefix = (prefix or '').upper()
    for vid, code, barcode in env.cr.fetchall():
        key = code_key(code)
        if key and prefix and key.startswith(prefix):
            by_code.setdefault(key[len(prefix):], vid)
        elif key:
            by_raw.setdefault(key, vid)
        if barcode:
            by_ean.setdefault(ean_key(barcode), vid)
    return by_code, by_raw, by_ean


def revive(env, variant_ids, wanted_codes):
    """Riattiva varianti archiviate (e i loro prodotti); codice con prefisso se libero. Ritorna i prodotti."""
    Variant = env['product.product'].with_context(active_test=False)
    templates = env['product.template']
    for variant in Variant.browse(variant_ids):
        tmpl = variant.product_tmpl_id
        if not tmpl.active:
            tmpl.with_context(create_product_product=False).write({'active': True})
        if not variant.active:
            variant.active = True
        code = wanted_codes.get(variant.id)
        if code and variant.default_code != code and not env['product.product'].search_count(
                [('default_code', '=', code), ('id', '!=', variant.id)], limit=1):
            variant.default_code = code
        tmpl.message_post(body='Riattivato dall\'import del catalogo fornitore (articolo presente nel file).')
        templates |= tmpl
    return templates


def create_families(env, groups, options, brand, report, matched=None):
    """
    groups: {codice famiglia: (nome famiglia, [(valori variante, etichetta)])}. Aggiunge le varianti alla
    famiglia esistente (stesso codice famiglia del fornitore, o articoli dello stesso file abbinati sotto
    quella famiglia: 'matched' = {codice famiglia: [id varianti]}) o crea la famiglia. Ritorna i prodotti toccati.
    """
    matched = matched or {}
    Tmpl = env['product.template'].with_context(create_product_product=False)
    Variant = env['product.product']
    tag = options.get('supplier_tag') or ''
    touched = env['product.template']
    for n, (ref, (family_name, items)) in enumerate(groups.items(), 1):
        target = env['product.template']
        if ref and not ref.startswith('R:'):
            existing = Variant.search([('ke_supplier_family_ref', '=', ref),
                                       ('ke_supplier_tag', 'in', [tag, False])])
            existing |= Variant.browse(matched.get(ref, [])).filtered(lambda v: v.active and v.product_tmpl_id.active)
            if existing:
                target = max(existing.product_tmpl_id,
                             key=lambda t: (len(existing & t.product_variant_ids), -t.id))
        try:
            with env.cr.savepoint():
                added_to_existing = bool(target)
                if not target:
                    target = Tmpl.create({
                        'name': family_name or items[0][0].get('default_code'),
                        'type': 'consu', 'is_storable': True, 'list_price': 0.0,
                        'sale_ok': True, 'purchase_ok': True,
                        'ke_brand_id': brand.id if brand else False,
                        'ke_supplier_name': family_name or False,
                    })
                target.ke_family_add_variants(items)
                report['families_existing' if added_to_existing else 'families_new'] += 1
                report['variants_created'] += len(items)
                touched |= target
        except Exception as exc:   # noqa: BLE001 — una famiglia che non si crea non ferma le altre
            report['errors'].append(f'{family_name or ref}: {exc}')
        if n % 50 == 0:
            env.cr.commit()
            env.invalidate_all()
    env.cr.commit()
    return touched


def apply_names(env, templates, cr):
    """Nomi del fornitore (prodotto e varianti) ai prodotti creati o riattivati, a blocchi."""
    ids = templates.ids
    done = 0
    for i in range(0, len(ids), 100):
        done += len(env['product.template'].browse(ids[i:i + 100]).ke_apply_supplier_names())
        cr.commit()
        env.invalidate_all()
    return done
