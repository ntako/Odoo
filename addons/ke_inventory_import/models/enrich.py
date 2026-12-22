"""
Arricchimento dei prodotti esistenti da un catalogo fornitore (2026-11-17).

Modalità "Solo arricchimento" del lavoro di import: non crea prodotti. Ogni
riga del file si abbina ai prodotti già in Odoo — codice del fornitore nel
codice articolo con il prefisso del preset (es. SAP 1636736 = PFS-1636736,
anche con "+"), poi EAN senza zeri iniziali — e scrive, secondo il mapping:
- testo e punti elenco del fornitore per lingua (ke_supplier_copy /
  ke_supplier_bullets di ke_product_catalog: la descrizione di vendita resta
  com'è, il sito usa questi testi dove la lingua li ha);
- specifiche tecniche con fonte "Fornitore" (spec_rules.parse_spec: unità,
  conversioni e valori fissi li decide la specifica; mai sopra i valori
  scritti a mano, prima di quelli Amazon); nelle famiglie per variante;
- categoria e codice del fornitore;
- famiglia del fornitore per variante (codice e nome, es. Pure Fishing "Master
  code" / "Master Description"; 2026-11-20): base delle proposte di famiglia
  di ke_product_catalog;
- peso e dimensioni solo se il prodotto non li ha.
"Solo verifica" conta senza scrivere. Il riepilogo va nel log del lavoro.
"""
import base64
import csv
import io
import logging
import re

from odoo import fields

from odoo.addons.ke_product_catalog.spec_rules import SPEC_KEYS, parse_spec, render, render_own

from .spec_from_text import TextSpecs
from odoo.addons.ke_product_catalog.models.product_supplier_texts import _split_bullets

from .catalog_create import RowFamilies, apply_names, archived_index, create_families, first_value, revive

_logger = logging.getLogger(__name__)
_COMMIT_EVERY = 200


def code_key(code):
    return (code or '').strip().rstrip('+.').strip().upper()


def _ean_digits(ean):
    text = str(ean or '').strip()
    if re.fullmatch(r'\d+\.0+', text):      # EAN letto da Excel come numero ("8055400196916.0")
        text = text.split('.')[0]
    return re.sub(r'\D', '', text)


def ean_key(ean):
    """EAN senza zeri iniziali: SOLO per confrontare. Da scrivere sul prodotto: ean_barcode."""
    return _ean_digits(ean).lstrip('0')


def ean_barcode(ean):
    """
    EAN da scrivere sul prodotto (2026-12-21): com'è nel file, con i suoi zeri iniziali. Prima si scriveva
    ean_key: 1.835 articoli Pure Fishing con "22021036363" invece di "022021036363", che il lettore non trova.
    Zeri persi già nel file (colonna numerica di Excel): rimessi fino a 12 cifre se la cifra di controllo torna.
    """
    digits = _ean_digits(ean)
    if not digits.strip('0'):
        return ''
    if len(digits) in (9, 10, 11):
        full = digits.zfill(12)
        if sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(full)) % 10 == 0:
            return full
    return digits


def _lost_zeros(current, full):
    """
    L'EAN del prodotto è quello del file senza gli zeri iniziali, e così non è un codice valido (9-11 cifre).
    Un EAN diverso, o di lunghezza giusta (12 cifre contro 13 con lo zero: stesso codice), non si tocca.
    """
    return bool(current and full and len(current) in (9, 10, 11) and len(full) in (12, 13, 14)
                and current == full.lstrip('0'))


def _named_by_code(text, variant, raw=''):
    """Il nome è solo il codice dell'articolo ("PFS-1026752", o "1026752"): nessun nome vero (2026-12-21)."""
    text = (text or '').strip().casefold()
    return bool(text) and text in {(c or '').strip().casefold() for c in (variant.default_code, variant.ke_supplier_code, raw)}


def _replace_code_name(tmpl, variant, name, raw):
    """
    Nome dal file al posto del codice, in ogni lingua in cui c'è il codice; una lingua con un nome vero resta. Anche il
    nome commerciale del fornitore, se era il codice (dà il nome sul sito: "Berkley PFS-…").
    """
    saved = tmpl._ke_raw(['name'])['name']
    for lang in sorted((l for l, text in saved.items() if _named_by_code(text, variant, raw)), key=lambda l: l == 'en_US'):
        tmpl.with_context(lang=lang).name = name
    if _named_by_code(tmpl.ke_supplier_name, variant, raw):
        tmpl.ke_supplier_name = name


def _ean_taken(env, ean, variant):
    """Un altro prodotto (anche archiviato) o una confezione ha già questo EAN, a 12, 13 o 14 cifre."""
    forms = [ean.lstrip('0').zfill(n) for n in (12, 13, 14)]
    return bool(env['product.product'].with_context(active_test=False).search_count(
        [('barcode', 'in', forms), ('id', '!=', variant.id)], limit=1)
        or env['product.uom'].search_count([('barcode', 'in', forms)], limit=1))


class _Packagings:
    """
    Imballi di Odoo dai listini (2026-12-21): unità "Confezione da N" fra gli imballi del prodotto (per ordinare a
    confezioni) e, se il file lo ha, il suo EAN (product.uom: lo legge "Arrivo merce", ke_stock_lookup). Si aggiunge
    e basta: imballi ed EAN già presenti, anche registrati a mano, non si cambiano né si tolgono.
    """

    def __init__(self, env, dry_run):
        self.env, self.dry_run = env, dry_run
        self.uoms = {}                     # (unità del prodotto, pezzi) → id dell'unità "Confezione da N"
        self.added, self.eans, self.taken = set(), set(), {}
        self.other_qty = {}                # EAN già del prodotto con un'altra confezione: (codice, ora, file)

    def _uom(self, base, number):
        key = (base.id, number)
        if key not in self.uoms:
            Uom = self.env['uom.uom']
            found = Uom.search([('relative_uom_id', '=', base.id)]).filtered(
                lambda u: abs(u.relative_factor - number) < 1e-6)[:1]
            if not found and not self.dry_run:
                found = Uom.create({'name': f'Confezione da {number}', 'relative_factor': number,
                                    'relative_uom_id': base.id})
            if not found:
                return found               # solo verifica: unità ancora da creare
            self.uoms[key] = found.id
        return self.env['uom.uom'].browse(self.uoms[key])

    def add(self, variant, number, ean):
        tmpl = variant.product_tmpl_id
        digits = re.sub(r'\D', '', ean or '')
        # EAN già registrato su questo prodotto con un'altra quantità (2026-12-22): si lascia com'è e si segnala,
        # senza aggiungere una confezione "da N" senza EAN (in "Arrivo merce" farebbe chiedere a ogni pezzo).
        known = variant.product_uom_ids.filtered(lambda p: p.barcode == digits)[:1] if digits else None
        if known and abs(known.uom_id.relative_factor - number) > 1e-6:
            self.other_qty[digits] = (variant.default_code or variant.display_name,
                                      int(known.uom_id.relative_factor), number)
            return
        uom = self._uom(tmpl.uom_id, number)
        if not uom or uom not in tmpl.uom_ids:
            self.added.add((tmpl.id, number))   # l'imballo è del prodotto: uno per tutta la famiglia
            if not self.dry_run:
                tmpl.uom_ids |= uom
        if len(digits) not in (8, 12, 13, 14) or digits.lstrip('0') == (variant.barcode or '').lstrip('0'):
            return                         # niente EAN, o lo stesso del pezzo: "Arrivo merce" chiede quale dei due è
        if digits in variant.product_uom_ids.mapped('barcode') or (variant.id, digits) in self.eans:
            return
        if _ean_taken(self.env, digits, self.env['product.product']):
            self.taken[digits] = variant.default_code or variant.display_name
            return
        self.eans.add((variant.id, digits))
        if not self.dry_run:
            self.env['product.uom'].create({'product_id': variant.id, 'uom_id': uom.id, 'barcode': digits})

    def summary(self):
        if not (self.added or self.eans or self.taken or self.other_qty):
            return []
        out = [f'Confezioni {"da aggiungere" if self.dry_run else "aggiunte"} ai prodotti: {len(self.added)}; '
               f'EAN di confezione {"da registrare" if self.dry_run else "registrati"}: {len(self.eans)}']
        if self.taken:
            out.append(f'EAN di confezione già usati da un altro articolo, non registrati: {len(self.taken)} (es. '
                       + ', '.join(f'{e} ({c})' for e, c in list(self.taken.items())[:10]) + ')')
        if self.other_qty:
            out.append(f'EAN di confezione già registrati con un\'altra quantità, lasciati com\'erano: '
                       f'{len(self.other_qty)} (es. ' + ', '.join(
                           f'{e} ({c}: da {old}, nel file da {new})'
                           for e, (c, old, new) in list(self.other_qty.items())[:10]) + ')')
        return out


def _supplier_index(env, tag, vendor_id=None):
    """
    Codice fornitore → varianti attive: il codice salvato sulla variante per questo listino (etichetta) e, con il
    fornitore scelto, il codice della sua riga in Acquisto (2026-12-22). Così un listino ritrova i suoi articoli anche
    quando il codice sulla variante è quello di un altro listino (stesso articolo da due fornitori).
    """
    out = {}
    if tag:
        for v in env['product.product'].search_read([('ke_supplier_tag', '=', tag), ('ke_supplier_code', '!=', False)],
                                                    ['ke_supplier_code']):
            out.setdefault(v['ke_supplier_code'].strip().upper(), []).append(v['id'])
    if vendor_id:
        for seller in env['product.supplierinfo'].search([('partner_id', '=', vendor_id), ('product_code', '!=', False)]):
            variants = seller.product_id if seller.product_id else seller.product_tmpl_id.product_variant_ids
            if len(variants) != 1 or not variants.active:   # riga del prodotto con più varianti: quale, non si sa
                continue
            ids = out.setdefault(seller.product_code.strip().upper(), [])
            if variants.id not in ids:
                ids.append(variants.id)
    return out


def _discount(text):
    """Sconto a cascata: "50+10" → 55 (%). Vuoto o non valido → 0."""
    left = 1.0
    for part in re.split(r'[+]', str(text or '')):
        value = _price(part)
        if value:
            left *= max(0.0, 1 - min(value, 100.0) / 100)
    return round((1 - left) * 100, 4)


def _discount_rules(text):
    """Righe "gruppo: sconto" (anche "gruppo = 50+10") → {gruppo in minuscolo: sconto %}."""
    rules = {}
    for line in str(text or '').splitlines():
        if re.search(r'[:=]', line):
            key, value = re.split(r'[:=]', line, maxsplit=1)
            if key.strip():
                rules[key.strip().casefold()] = _discount(value)
    return rules


def _pack(row, lines):
    """
    Pezzi della confezione a cui si riferisce il prezzo (2026-11-27): un numero, la sigla C4 "UM" ("CF4", "C10";
    "PZ" e "CP" = coppia restano 1), o la descrizione Trabucco "mt.300/6b" (6 bobine), "*10b/10pcs" o "10bx15pz" (10
    bustine), "*10bl" (blister), "*10 bob", "x10conf", "500yds/5" e "300yds*6" (bobine). Altrimenti 1.
    """
    for line in lines:
        text = _value(row, line).strip()
        if not text:
            continue
        number = _price(text) if re.fullmatch(r'[\d.,\s]+', text) else None
        if number and number > 1:
            return int(round(number))
        # Trabucco: un numero seguito da "b" (bustine, bobine) e non da un'altra lettera: "/6b", "*10b/10pcs",
        # "10bx15pz", "10b/150mt", "*6bx250mt", "3pcsx10b"; "1BB" (cuscinetti) no. C4 UM: "CF4", "C10".
        match = (re.search(r'(?:(?<![\w.,])|(?<=[xX]))(\d{1,3})\s*b(?![a-wyz])', text, re.I)
                 or re.fullmatch(r'(?:CF|C|CONF\.?)\s*(\d+)', text, re.I))
        if match and int(match.group(1)) > 1:
            return int(match.group(1))
        # Trabucco, sigle per esteso (2026-12-21): "*10bl.*5hx", "2pcsX5bl", "mt.150*10 bob", "mt1000*6bob/012",
        # "2pzx10conf", "500yds/5*30lb", "300yds*6". Bobine solo dopo "*": "MULINELLO 1B.B. 2BOB" ha 2 bobine sue.
        match = (re.search(r'(?:(?<![\w.,/])|(?<=[xX]))(\d{1,3})\s*bl\b', text, re.I)
                 or re.search(r'\*\s*(\d{1,3})\s*bob\b', text, re.I)
                 or re.search(r'(?<=x)(\d{1,3})\s*conf\b', text, re.I)
                 or re.search(r'\dyds\s*[/*]\s*(\d{1,2})\s*(?=\*|$)', text, re.I))
        if match and int(match.group(1)) > 1:
            return int(match.group(1))
        # Trabucco "* 10pcs" senza bustine (scatola da 10, si vende il pezzo): solo da 4 in su, "2pcs" è un set.
        match = re.search(r'(?<![\w/.,])(\d{1,3})\s*pcs\b', text, re.I)
        if match and int(match.group(1)) >= 4:
            return int(match.group(1))
    return 1


def _real_code(text):
    """Un codice ha almeno una lettera o una cifra: "-", "/", "*" nel file vogliono dire "nessun codice"."""
    return bool(re.search(r'[0-9A-Za-z]', text or ''))


def _seller_index(env, vendor):
    """
    Riga di listino base del fornitore per variante (e per prodotto, se la riga non ha variante): la più bassa
    per quantità minima, senza date di validità. Le righe con date (promozioni scritte a mano) non si toccano.
    """
    out = {}
    for seller in env['product.supplierinfo'].search([('partner_id', '=', vendor.id)], order='min_qty, id'):
        if seller.date_start or seller.date_end:
            continue
        key = seller.product_id.id if seller.product_id else ('tmpl', seller.product_tmpl_id.id)
        out.setdefault(key, seller)
    return out


def _price(text):
    """Prezzo da testo ("10,50", "1.234,50", "10.200000000000001", "€ 9,9"); None se non è un numero."""
    text = re.sub(r'[^\d,.-]', '', str(text or ''))
    if ',' in text and '.' in text:
        text = text.replace('.', '').replace(',', '.')
    elif ',' in text:
        text = text.replace(',', '.')
    try:
        return round(float(text), 4) if text else None
    except ValueError:
        return None


def _value(row, line):
    return (row.get(line['column']) if line['column'] else '') or line['default'] or ''


def _variant_index(env, prefix):
    """Codice del fornitore → varianti; EAN → varianti. Solo prodotti attivi: gli archiviati non si toccano."""
    by_code, by_ean = {}, {}
    prefix = (prefix or '').upper()
    for v in env['product.product'].search_read([], ['default_code', 'barcode']):
        code = code_key(v['default_code'])
        if code and code.startswith(prefix):
            by_code.setdefault(code[len(prefix):], []).append(v['id'])
        if v['barcode']:
            by_ean.setdefault(ean_key(v['barcode']), []).append(v['id'])
    return by_code, by_ean


def do_enrich(job, env, file_string, options, cr, cancel_event=None):
    from .import_job import _parse_linear_to_m, _parse_weight
    from odoo.addons.ke_product_catalog.models.product_family_move import QUIET
    env = env(context=dict(env.context, **QUIET))   # niente tracciamento nel chatter a ogni scrittura
    mapping = options['enrich_mapping']
    dry_run = options.get('dry_run', True)
    text_lang = options.get('spec_text_lang') or 'en_GB'
    lines_by = lambda target: [l for l in mapping if l['target'] == target]
    code_lines, ean_lines = lines_by('default_code'), lines_by('barcode')
    prefix_raw = (options.get('code_prefix') or '').strip()
    suffix = (options.get('code_suffix') or '').strip().upper()
    tag = options.get('supplier_tag') or prefix_raw

    def file_code(row):
        return next((v for v in (_value(row, l).strip() for l in code_lines) if _real_code(v)), '')

    def junk_code(row):
        """
        Codice scritto ma senza lettere né cifre ("-" nel fotolistino C4 per 284 pinne, 2026-11-27): la riga non
        ha codice, ma non è nemmeno un'intestazione. Prima "-" diventava un codice: un articolo "C4C--" su cui
        finivano i prezzi di tutte quelle righe.
        """
        return not file_code(row) and any(_value(row, l).strip() for l in code_lines)

    def match_key(raw):
        key = code_key(raw)
        return key[:-len(suffix)] if suffix and key.endswith(suffix) and len(key) > len(suffix) else key

    def row_barcode(row):
        return next((e for e in (ean_barcode(_value(row, l)) for l in ean_lines) if e), '')

    def row_ean(row):
        return ean_key(row_barcode(row))

    rows = list(csv.DictReader(io.StringIO(file_string), delimiter=options['delimiter']))
    job.write({'total_count': len(rows)})
    cr.commit()

    by_code, by_ean = _variant_index(env, options.get('code_prefix'))
    by_supplier = _supplier_index(env, tag, options.get('vendor_id'))

    def match(row):
        """(codice del file, varianti attive, abbinata per codice): codice fornitore, codice con prefisso, EAN."""
        raw = file_code(row)
        ids = by_supplier.get(raw.upper()) if raw else None
        if not ids:
            key = match_key(raw)
            ids = by_code.get(key) if key else None
        by_code_match = bool(ids)
        if not ids and options.get('match_ean'):
            ean = row_ean(row)
            ids = by_ean.get(ean) if ean else None
        return raw, ids, by_code_match

    created, touched = None, env['product.template']
    if options.get('create_missing'):
        created, touched = _create_missing(env, [r for r in rows if not junk_code(r)], options, match, match_key,
                                           row_barcode, lines_by, by_ean, dry_run, tag)
        if not dry_run:
            by_code, by_ean = _variant_index(env, options.get('code_prefix'))
            by_supplier = _supplier_index(env, tag, options.get('vendor_id'))
    Variant = env['product.product'].with_context(active_test=False)
    brand_lines = lines_by('_brand')
    cost_lines = lines_by('standard_price')
    price_lines = lines_by('list_price')
    overwrite_cost = bool(options.get('overwrite_cost'))
    overwrite_price = bool(options.get('overwrite_list_price'))
    # Listino del fornitore (2026-11-27): con il fornitore scelto il "Prezzo costo" del file è anche il prezzo
    # della sua riga di listino (product.supplierinfo), sempre aggiornato: il file è il suo listino.
    vendor = env['res.partner'].browse(options['vendor_id']) if options.get('vendor_id') and cost_lines else None
    sellers = _seller_index(env, vendor) if vendor else {}
    sellers_created, sellers_updated = set(), set()
    # Listini lordi (2026-11-27): il prezzo del file diviso per i pezzi della confezione è il prezzo della riga di
    # listino; lo sconto del fornitore (o del suo gruppo) va nella riga, e il costo stimato è il netto.
    pack_lines, group_lines = lines_by('_pack_qty'), lines_by('_discount_group')
    content_lines, pack_ean_lines = lines_by('_pack_content'), lines_by('_pack_ean')
    # Più confezioni per riga (2026-12-22, Pure Fishing: scatola e cartone): la 1ª colonna dei pezzi va con la 1ª
    # colonna degli EAN, la 2ª con la 2ª. Con una sola colonna dei pezzi, come prima: il primo EAN non vuoto.
    if len(content_lines) > 1:
        pack_pairs = [([c], [e] if e else []) for c, e in zip(content_lines, pack_ean_lines + [None] * len(content_lines))]
    else:
        pack_pairs = [(content_lines or pack_lines, pack_ean_lines)]
    packagings = _Packagings(env, dry_run)
    base_discount = _discount(options.get('supplier_discount'))
    discount_rules = _discount_rules(options.get('discount_rules'))
    packed_rows = ruled_rows = 0

    def discount_for(row):
        parts = [v for v in (_value(row, l).strip() for l in group_lines) if v]
        if parts:
            whole = ' / '.join(parts).casefold()
            if whole in discount_rules:
                return discount_rules[whole], True
            for part in parts:
                if part.casefold() in discount_rules:
                    return discount_rules[part.casefold()], True
        return base_discount, False
    media_lines = lines_by('_media_url')
    Brand = env['ke.product.brand']
    brands = {}
    row_families = RowFamilies(lines_by, options, _value)
    site_langs = set(env['res.lang'].search([('active', '=', True)]).mapped('code'))
    lang_order = sorted(site_langs, key=lambda l: (l == 'en_US', l))   # en_US per ultima

    spec_lines = {}
    for line in lines_by('_spec'):
        if line['spec']:
            spec_lines.setdefault(line['spec'], []).append(line)
    text_specs = TextSpecs(lines_by, spec_lines, rows, _value, text_lang, options.get('color_codes'))   # specifiche dalla descrizione
    keys = {}
    if (spec_lines or text_specs.codes) and not dry_run:
        Key = env['ke.product.spec.key'].sudo()
        keys = {c: Key._ensure(c, SPEC_KEYS[c][1], SPEC_KEYS[c][0]) if c in SPEC_KEYS
                else Key.search([('code', '=', c)], limit=1) for c in set(spec_lines) | text_specs.codes | {'color'}}
    text_cols = {}
    for target, field in (('_supplier_copy', 'copy'), ('_supplier_bullets', 'bullets')):
        for line in lines_by(target):
            if line['lang']:
                text_cols.setdefault(line['lang'], {})[field] = line
    # en_US (inglese di base) per ultima: se non è attiva, Odoo la riscrive a ogni lingua.
    text_langs = sorted(text_cols, key=lambda l: (l == 'en_US', l))
    dims = {t: (lines_by(t) or [None])[0] for t in ('weight', '_volume_l', '_volume_w', '_volume_h',
                                                   '_weight_unit', '_dim_unit')}

    matched = unmatched = media_written = junk_rows = 0
    # Varianti, non righe: un codice ripetuto nel file conta una volta (vale l'ultima riga).
    costs_written, prices_written = set(), set()
    costs_kept, prices_kept, costs_by_purchases = set(), set(), set()   # diversi dal file, lasciati com'erano (senza la spunta "sovrascrivi")
    cost_seen, cost_conflicts = {}, {}   # variante → costo della riga precedente; prezzi diversi per la stessa
    # Immagini incollate nel foglio (2026-11-24): quella della riga del modello vale per le righe sotto.
    sheet_images, current_image, imaged, images_written = options.get('sheet_images') or {}, None, set(), 0
    seen, texts_written, spec_writes, dims_written, spec_found = set(), {}, 0, 0, {}
    other_listing = {}   # variante → codice: codice e etichetta di un altro listino, lasciati (2026-12-22)
    eans_completed, eans_taken = set(), {}   # EAN senza zeri iniziali completati; EAN completo già di un altro
    name_lines, renamed = lines_by('name'), {}   # variante → (codice, nome): articoli che avevano il codice come nome
    names = {}   # template → nomi commerciali delle sue righe (famiglie: la parte comune)
    families = {}   # variante → [codice famiglia, nome, abbinata per codice, ambigua]
    # Ultima riga del file con un costo / un prezzo di vendita per ogni variante: è quella che vale.
    # Articoli riconosciuti per codice in qualche riga del file (2026-11-27): un'altra riga non li prende solo per
    # EAN. Listino Fonderia: "AMZPALLI12-25" (palline, non in Odoo) aveva l'EAN di "AMZ30.2-50" e ne prendeva il
    # prezzo (91,875 € invece di 3,224) e il codice fornitore.
    code_claimed = set()
    for row in rows:
        if junk_code(row):
            continue
        raw, ids, row_by_code = match(row)
        if raw and ids and row_by_code:
            code_claimed.update(ids)
    ean_conflicts = []   # (codice del file, codice Odoo dell'articolo già preso per codice)

    def own_ids(ids, row_by_code):
        """Le varianti della riga: per EAN solo quelle che nessun'altra riga del file riconosce per codice."""
        return ids if row_by_code or not ids else [vid for vid in ids if vid not in code_claimed]

    last_cost_row, last_price_row = {}, {}
    if cost_lines or price_lines:
        for n, row in enumerate(rows, 1):
            if junk_code(row):
                continue
            raw, ids, _by_code = match(row)
            ids = own_ids(ids, _by_code)
            if not raw or not ids:      # intestazione o riga non in Odoo: non scrive prezzi
                continue
            row_cost = next((c for c in (_price(_value(row, l)) for l in cost_lines) if c is not None), None)
            row_price = next((c for c in (_price(_value(row, l)) for l in price_lines) if c is not None), None)
            for vid in ids:
                if row_cost:
                    last_cost_row[vid] = n
                if row_price:
                    last_price_row[vid] = n
    for n, row in enumerate(rows, 1):
        if cancel_event and cancel_event.is_set():
            job.write({'state': 'cancelled', 'completed_at': fields.Datetime.now()})
            cr.commit()
            return
        if junk_code(row):
            junk_rows += 1
            continue
        raw, ids, by_code_match = match(row)
        code = match_key(raw)
        family = row_families.of(row, raw)
        if family is None:          # riga di intestazione (nessun codice): vale per le righe che seguono
            current_image = sheet_images.get(n)
            continue
        image = sheet_images.get(n) or current_image
        kept = own_ids(ids, by_code_match)
        if ids and not kept:
            ean_conflicts.append((raw, ', '.join(Variant.browse(ids).mapped(lambda v: v.default_code or v.display_name))))
            continue
        ids = kept
        if not ids:
            unmatched += 1
            continue
        matched += 1
        specs = {}
        for spec_code, lines in spec_lines.items():
            spec = parse_spec(spec_code, [_value(row, l) for l in lines], text_lang)
            if spec:
                specs[spec_code] = spec
                spec_found[spec_code] = spec_found.get(spec_code, 0) + 1
        text_specs.add(row, specs)
        if row_families.color:                 # dal nome della riga: vale più di quello letto dalla descrizione
            color = parse_spec('color', [row_families.color.strip().capitalize()], text_lang)
            if color:
                specs['color'] = color
                spec_found['color'] = spec_found.get('color', 0) + 1

        supplier_name = next((re.sub(r'\s+', ' ', _value(row, l)).strip() for l in lines_by('_supplier_name')
                              if _value(row, l).strip()), '')
        item_name = supplier_name or first_value(row, name_lines, _value)
        family_ref, family_name = family
        if family_ref:
            for vid in ids:
                _note_family(families, vid, family_ref, family_name, by_code_match)
        brand_name = first_value(row, brand_lines, _value) or options.get('brand_name') or ''
        cost = next((c for c in (_price(_value(row, l)) for l in cost_lines) if c is not None), None)
        gross, discount = None, 0.0
        row_packs = [(_pack(row, c_lines), next((v for v in (_value(row, l).strip() for l in e_lines) if v), ''))
                     for c_lines, e_lines in pack_pairs]
        if cost:
            pack = _pack(row, pack_lines)
            discount, ruled = discount_for(row)
            packed_rows += pack > 1
            ruled_rows += ruled
            gross = round(cost / pack, 4)                        # prezzo di listino al pezzo
            cost = round(gross * (1 - discount / 100), 4)        # netto: la stima del costo
        price = next((c for c in (_price(_value(row, l)) for l in price_lines) if c is not None), None)
        urls = [u for u in (_value(row, l).strip() for l in media_lines) if u.startswith('http')]
        for variant in Variant.browse(ids):
            tmpl = variant.product_tmpl_id
            if by_code_match and variant.id not in eans_completed and _lost_zeros(variant.barcode, row_barcode(row)):
                full = row_barcode(row)
                if _ean_taken(env, full, variant):
                    eans_taken[variant.id] = variant.default_code or variant.display_name
                else:
                    if not dry_run:
                        variant.barcode = full
                    eans_completed.add(variant.id)
            # Nome uguale al codice (2026-12-21): 767 articoli Pure Fishing senza "Master Description", creati quando il
            # preset non aveva la colonna del nome. Un nome vero non si tocca mai; le famiglie hanno il loro nome.
            if item_name and variant.id not in renamed \
                    and _named_by_code(tmpl.with_context(lang='en_US').name, variant, raw) \
                    and not _named_by_code(item_name, variant, raw) and len(tmpl.product_variant_ids) == 1:
                renamed[variant.id] = (variant.default_code or raw, item_name)
                if not dry_run:
                    _replace_code_name(tmpl, variant, item_name, raw)
            for content, pack_ean in row_packs:
                if content > 1:
                    packagings.add(variant, content, pack_ean)
            first = tmpl.id not in seen
            seen.add(tmpl.id)
            if supplier_name:
                names.setdefault(tmpl.id, []).append(supplier_name)
            if image and tmpl.id not in imaged:
                imaged.add(tmpl.id)
                if not tmpl.image_1920:   # mai sopra un'immagine che c'è già (Amazon, a mano)
                    if not dry_run:
                        tmpl.image_1920 = base64.b64encode(image)
                    images_written += 1
            # Costo del listino (2026-11-24): senza "Sovrascrivi il costo" solo dove manca o era già del
            # listino, mai sopra il costo del magazzino o scritto a mano (product_cost.py); con la spunta
            # sempre (aggiornamento dei costi in blocco, 2026-11-27). Prezzo 0 nel file = nessun prezzo.
            # Solo l'ultima riga del file con un prezzo per questa variante (vale quella): un codice ripetuto con
            # prezzi diversi non conta come modifica se alla fine il prezzo resta uguale (2026-11-27).
            final_cost = cost if cost and last_cost_row.get(variant.id) == n else None
            final_price = price if price and last_price_row.get(variant.id) == n else None
            write_cost = False
            if final_cost and abs((variant.standard_price or 0.0) - final_cost) > 0.00001:
                if variant.ke_cost_follows_purchases():   # costo medio con giacenza: mai, nemmeno con la spunta
                    costs_by_purchases.add(variant.id)
                else:
                    write_cost = overwrite_cost or variant.ke_supplier_may_write_cost()
                    (costs_written if write_cost else costs_kept).add(variant.id)
            if cost:
                if variant.id in cost_seen and abs(cost_seen[variant.id] - cost) > 0.00001:
                    cost_conflicts[variant.id] = (variant.default_code or variant.display_name, cost_seen[variant.id], cost)
                cost_seen[variant.id] = cost
            # Prezzo di vendita (2026-11-27): senza "Sovrascrivi il prezzo di vendita" solo dove è 0; con la
            # spunta sempre. Variante di una famiglia: il suo prezzo (ke_list_price), non quello della famiglia.
            write_price = False
            if final_price and abs((variant.lst_price or 0.0) - final_price) > 0.00001:
                write_price = overwrite_price or not variant.lst_price
                (prices_written if write_price else prices_kept).add(variant.id)
            seller_vals = None
            final_gross = gross if final_cost else None
            if vendor and final_cost:
                single = len(tmpl.product_variant_ids) == 1
                seller = sellers.get(variant.id) or (single and sellers.get(('tmpl', tmpl.id)))
                # Codice del fornitore solo se il file ha i suoi codici (prefisso impostato), non i codici Odoo.
                supplier_code = raw if raw and prefix_raw else None
                if seller is True:          # già creata (o da creare) da una riga precedente del file
                    pass
                elif seller:
                    seller_vals = {}
                    if abs((seller.price or 0.0) - final_gross) > 0.00001:
                        seller_vals['price'] = final_gross
                    if abs((seller.discount or 0.0) - discount) > 0.00001:
                        seller_vals['discount'] = discount
                    if supplier_code and seller.product_code != supplier_code:
                        seller_vals['product_code'] = supplier_code
                    if seller_vals:
                        sellers_updated.add(variant.id)
                else:
                    sellers_created.add(variant.id)
                    sellers[variant.id] = True   # stessa variante su due righe del file: una sola riga di listino
            # Codice di un altro listino (o scritto a mano, senza etichetta) già sulla variante: resta (2026-12-22).
            # Prima il secondo listino lo sovrascriveva e il primo, al giro dopo, non ritrovava più l'articolo. Il codice
            # di questo fornitore va nella sua riga in Acquisto (con il fornitore scelto).
            write_code = bool(raw and tag and (variant.ke_supplier_code != raw or variant.ke_supplier_tag != tag))
            if write_code and variant.ke_supplier_code and variant.ke_supplier_tag != tag and not (
                    not variant.ke_supplier_tag and variant.ke_supplier_code.strip().upper() == raw.strip().upper()):
                write_code = False
                other_listing[variant.id] = (f'{variant.default_code or variant.display_name} '
                                             f'({variant.ke_supplier_tag or "a mano"} {variant.ke_supplier_code})')
            if dry_run:
                continue
            if vendor and final_cost and seller is not True:
                if seller:
                    if seller_vals:
                        seller.write(seller_vals)
                else:
                    sellers[variant.id] = env['product.supplierinfo'].create({
                        'partner_id': vendor.id, 'product_tmpl_id': tmpl.id, 'product_id': variant.id,
                        'price': final_gross, 'discount': discount, 'min_qty': 0.0,
                        'product_code': supplier_code or False})
            variant_vals = {}
            if write_code:
                variant_vals.update(ke_supplier_code=raw, ke_supplier_tag=tag)
            if write_cost:
                variant_vals['standard_price'] = final_cost
            if write_price:
                if len(tmpl.product_variant_ids) > 1:
                    variant_vals['ke_list_price'] = final_price
                else:
                    tmpl.list_price = final_price
                    if variant.ke_list_price:   # resto di una famiglia: varrebbe al posto del prezzo
                        variant_vals['ke_list_price'] = 0.0
            if variant_vals:
                variant.with_context(ke_cost_source='supplier').write(variant_vals)
            if urls:
                media_written += env['ke.product.media']._set_source_images(
                    tmpl, variant if len(tmpl.product_variant_ids) > 1 else None, 'supplier',
                    [{'url': u, 'role': 'MAIN' if i == 0 else False} for i, u in enumerate(urls)])
            if first:
                vals = {}
                if brand_name and not tmpl.ke_brand_id:
                    if brand_name not in brands:
                        brands[brand_name] = _resolve_brand(Brand, brand_name)
                    if brands[brand_name]:
                        vals['ke_brand_id'] = brands[brand_name].id
                category = ' / '.join(v for v in (re.sub(r'\s+', ' ', _value(row, l)).strip()
                                                  for l in lines_by('_supplier_category')) if v)
                if category:
                    vals['ke_supplier_category'] = category
                ref = next((_value(row, l).strip() for l in lines_by('_supplier_ref') if _value(row, l).strip()),
                           code)
                if ref:
                    vals['ke_supplier_ref'] = ref
                if vals:
                    tmpl.write(vals)
                for lang in text_langs:
                    if lang not in site_langs and lang != 'en_US':
                        continue
                    cols = text_cols[lang]
                    copy = _value(row, cols['copy']).strip() if 'copy' in cols else ''
                    bullets = '\n'.join(_split_bullets(_value(row, cols['bullets']))) if 'bullets' in cols else ''
                    if copy or bullets:
                        tmpl.with_context(lang=lang).write(
                            {'ke_supplier_copy': copy or False, 'ke_supplier_bullets': bullets or False})
                        texts_written[lang] = texts_written.get(lang, 0) + 1
                dims_written += _write_dims(tmpl, row, dims, options, _parse_weight, _parse_linear_to_m)
            if specs:
                target = variant if len(tmpl.product_variant_ids) > 1 else None
                for lang in lang_order:
                    values = {keys[c]: _render_supplier(s, lang) for c, s in specs.items() if keys.get(c)}
                    spec_writes += tmpl._ke_set_specs({k: v for k, v in values.items() if v}, 'supplier',
                                                      lang, variant=target)
        if n % _COMMIT_EVERY == 0:
            job.write({'processed_count': n, 'updated_count': len(seen), 'skipped_count': unmatched})
            cr.commit()
            env.invalidate_all()   # cache vuota a ogni blocco: con 20.000 righe rallentava riga dopo riga

    names_written = 0
    if names and not dry_run:
        Tmpl = env['product.template'].with_context(active_test=False)
        for tmpl_id, tmpl_names in names.items():
            name = _common_name(tmpl_names)
            tmpl = Tmpl.browse(tmpl_id)
            if name and tmpl.ke_supplier_name != name:
                tmpl.ke_supplier_name = name
                names_written += 1
    if row_families.line_items:
        from .catalog_create import line_names
        names_by_line = line_names(row_families.line_items)
        for fam in families.values():
            if fam[0] in names_by_line:
                fam[1] = names_by_line[fam[0]]
    families_written = _write_families(Variant, families) if families and not dry_run else 0
    # Specifiche uguali su tutte le varianti: una riga sul prodotto (ke_product_catalog, 2026-12-01).
    specs_merged = 0
    if spec_writes and not dry_run:
        specs_merged = env['product.template'].browse(list(seen))._ke_merge_common_specs()
    if created and touched and not dry_run:
        created['names'] = apply_names(env, touched, cr)
    ambiguous = sum(1 for f in families.values() if f[3])
    labels = {c: SPEC_KEYS[c][1]['it_IT'] if c in SPEC_KEYS else c for c in spec_found}
    prefix = (options.get('code_prefix') or '').upper()
    file_codes = {match_key(next((_value(r, l) for l in code_lines), '')) for r in rows}   # senza suffisso (Tubertini "XX")
    missing = sorted(c for c in by_code if c not in file_codes)
    summary = [
        'ARRICCHIMENTO — VERIFICA (nessuna modifica scritta)' if dry_run else 'ARRICCHIMENTO ESEGUITO',
        f'Righe nel file: {len(rows)}; abbinate a prodotti Odoo: {matched}; non in Odoo: {unmatched}',
        f'Prodotti Odoo coinvolti: {len(seen)}',
    ]
    if created:
        summary += _created_summary(created, dry_run)
    if eans_completed:
        summary.append(f'EAN senza gli zeri iniziali {"da completare" if dry_run else "completati"}: {len(eans_completed)}')
    if eans_taken:
        summary.append(f'EAN da completare ma già di un altro prodotto, lasciati com\'erano: {len(eans_taken)} (es. '
                       + ', '.join(list(eans_taken.values())[:10]) + ')')
    if other_listing:
        summary.append(f'Articoli con il codice di un altro listino, lasciato com\'era: {len(other_listing)} (es. '
                       + ', '.join(list(other_listing.values())[:10]) + ')'
                       + ('' if vendor else '; scegli il fornitore del listino per salvare anche il suo codice in Acquisto'))
    if renamed:
        summary.append(f'Articoli con il codice come nome, {"da rinominare" if dry_run else "rinominati"} con il nome '
                       f'del file: {len(renamed)} (es. '
                       + '; '.join(f'{code} → {name}' for code, name in list(renamed.values())[:5]) + ')')
    verb = 'da scrivere' if dry_run else 'scritti o cambiati'
    if cost_lines:
        summary.append(f'Costi {verb} (varianti): {len(costs_written)}'
                       + (f'; {len(costs_kept - costs_written)} diversi dal file lasciati com\'erano (costo del magazzino o scritto a '
                          f'mano: spunta "Sovrascrivi il costo" per cambiarli)' if costs_kept - costs_written else '')
                       + (f'; {len(costs_by_purchases)} con giacenza a costo medio lasciati com\'erano (il costo lo '
                          f'fanno gli acquisti)' if costs_by_purchases else ''))
    if pack_lines or base_discount or discount_rules:
        summary.append(f'Prezzi del listino: {packed_rows} righe divise per i pezzi della confezione; sconto del '
                       f'fornitore {base_discount:g}%' + (f', sconto del gruppo su {ruled_rows} righe '
                       f'({len(discount_rules)} gruppi)' if discount_rules else '') + '; costo stimato = netto')
    summary += packagings.summary()
    if vendor:
        summary.append(f'Listino fornitore {vendor.name}: righe {"da creare" if dry_run else "create"} {len(sellers_created)}, '
                       f'{"da aggiornare" if dry_run else "aggiornate"} {len(sellers_updated - sellers_created)} (prezzo o codice del fornitore)')
    if price_lines:
        summary.append(f'Prezzi di vendita {verb} (varianti): {len(prices_written)}'
                       + (f'; {len(prices_kept - prices_written)} diversi dal file lasciati com\'erano (spunta "Sovrascrivi il prezzo '
                          f'di vendita" per cambiarli)' if prices_kept - prices_written else ''))
    if not dry_run:
        summary += [
            f'Immagini (indirizzi) aggiornate: {media_written}',
            'Testi del fornitore scritti per lingua: '
            + (', '.join(f'{k} {v}' for k, v in sorted(texts_written.items())) or 'nessuno'),
            f'Valori di specifiche scritti o aggiornati (tutte le lingue): {spec_writes}'
            + (f'; righe uguali su tutte le varianti spostate sul prodotto: {specs_merged}' if specs_merged else ''),
            f'Prodotti con dimensioni/peso completati: {dims_written}',
            f'Nomi commerciali del fornitore scritti: {names_written}',
        ]
    if families:
        summary.append(
            f'Famiglie del fornitore: {len({f[0] for f in families.values() if not f[3]})} famiglie per '
            f'{len(families) - ambiguous} varianti'
            + (f' ({families_written} scritte o cambiate)' if not dry_run else '')
            + (f'; {ambiguous} varianti con famiglie diverse dallo stesso EAN, lasciate com\'erano' if ambiguous else ''))
    if sheet_images:
        summary.append(f'Immagini nel foglio: {len(sheet_images)}; '
                       f'{"da mettere" if dry_run else "messe"} come immagine principale su {images_written} prodotti '
                       f'(senza immagine); {len(imaged) - images_written} prodotti l\'avevano già')
    if spec_found:
        summary.append('Specifiche trovate nelle righe abbinate: ' + ', '.join(
            f'{labels[c]} {n}' for c, n in sorted(spec_found.items(), key=lambda kv: -kv[1])))
    summary += text_specs.summary()
    if cost_conflicts:
        summary.append(f'Stesso articolo su più righe con prezzi diversi: {len(cost_conflicts)}, vale l\'ultima riga (es. '
                       + '; '.join(f'{c} {a:g} e {b:g}' for c, a, b in list(cost_conflicts.values())[:10]) + ')')
    if ean_conflicts:
        summary.append(f'Righe con l\'EAN di un articolo che un\'altra riga del file riconosce per codice, saltate: '
                       f'{len(ean_conflicts)} (es. ' + '; '.join(f'{a} → {b}' for a, b in ean_conflicts[:10]) + ')')
    if junk_rows:
        summary.append(f'Righe con un codice senza lettere né cifre (es. "-"), saltate: {junk_rows}')
    if prefix:
        summary.append(f'Codici {prefix}… in Odoo che non sono nel file: {len(missing)}'
                       + (f' (es. {", ".join(prefix + c for c in missing[:10])})' if missing else ''))
    job.write({
        'state': 'done', 'completed_at': fields.Datetime.now(), 'processed_count': len(rows),
        'updated_count': len(seen), 'skipped_count': unmatched, 'import_count': (created or {}).get('variants_created', 0),
        'error_log': '\n'.join(summary),
    })
    cr.commit()
    _logger.info('Import job %d (arricchimento): %s', job.id, ' | '.join(summary))


def _common_name(names):
    """
    Nome commerciale di un prodotto: se le sue righe ne hanno più d'uno (famiglia
    Amazon che riunisce più prodotti del fornitore, es. "Flex Pike Deadbait" e
    "Flex Zander"), la parte iniziale comune a parole intere ("Flex"); se non
    ce n'è, il più frequente.
    """
    distinct = list(dict.fromkeys(n for n in names if n))
    if len(distinct) <= 1:
        return distinct[0] if distinct else ''
    words = [n.split() for n in distinct]
    common = []
    for group in zip(*words):
        if len({w.lower() for w in group}) > 1:
            break
        common.append(group[0])
    if common:
        return ' '.join(common)
    return max(distinct, key=names.count)


def _render_supplier(spec, lang):
    """
    Valore del fornitore nella lingua. Un testo libero (colore, materiale…) il fornitore lo dà in una lingua
    sola: si scrive uguale in tutte (2026-11-20). Prima restavano, nella stessa riga, le traduzioni
    automatiche di Amazon ("Limone posteriore" per "Lemon Back", "Tigre antincendio" per "Firetiger"),
    finite anche nei nomi delle varianti.
    """
    return render(spec, lang) or render_own(spec)


def _create_missing(env, rows, options, match, match_key, row_barcode, lines_by, by_ean, dry_run, tag):
    """
    Passo prima dell'arricchimento (catalog_create.py): archiviati riattivati, articoli mancanti creati nella
    loro famiglia. Ritorna (resoconto, prodotti toccati).
    """
    report = {'revived': 0, 'variants_created': 0, 'families_new': 0, 'families_existing': 0,
              'families': 0, 'skipped_ean': 0, 'errors': [], 'names': 0, 'not_created': 0}
    # Righe da non creare né riattivare (es. Pure Fishing "Dropped", 2026-11-24): se una cella è uguale.
    skip = {v.strip().casefold() for v in (options.get('create_skip_values') or '').splitlines() if v.strip()}
    prefix = (options.get('code_prefix') or '').strip()
    arch_code, arch_raw, arch_ean = archived_index(env, prefix, code_key, ean_key)
    families = RowFamilies(lines_by, options, _value)
    name_lines = lines_by('name')
    brand_lines = lines_by('_brand')
    taken_ean = set(by_ean) | set(arch_ean)
    revive_ids, wanted, groups, seen_codes = [], {}, {}, set()
    # Articoli già in Odoo per famiglia del file (2026-11-20): il codice famiglia lo ricevono solo dopo, con
    # l'arricchimento; senza questo i nuovi articoli finivano in una famiglia nuova accanto a quella esistente
    # (259 proposte da riunire dopo gli import su zz_prodcopy). Una variante sotto più famiglie non conta.
    matched, refs_of = {}, {}
    for row in rows:
        raw, ids, _by_code = match(row)
        family = families.of(row, raw)
        if family is None or not raw:
            continue
        if ids:
            if family[0]:
                matched.setdefault(family[0], set()).update(ids)
                for vid in ids:
                    refs_of.setdefault(vid, set()).add(family[0])
            continue
        if skip and any(str(c or '').strip().casefold() in skip for c in row.values()):
            report['not_created'] += 1      # già attivo in Odoo: arricchito comunque (ramo sopra)
            continue
        key = match_key(raw)
        if key in seen_codes:          # stessa riga due volte nel file
            continue
        seen_codes.add(key)
        barcode = row_barcode(row)
        ean = ean_key(barcode)
        vid = arch_code.get(key) or arch_raw.get(key) or (arch_ean.get(ean) if ean and options.get('match_ean')
                                                          else None)
        code = f'{prefix}{key}'
        if vid:
            if vid not in wanted:
                revive_ids.append(vid)
                wanted[vid] = code
            continue
        ref, family_name = family
        vals = {'default_code': code, 'ke_supplier_code': raw, 'ke_supplier_tag': tag or False,
                'ke_supplier_family_ref': ref or False, 'ke_supplier_family_name': family_name or False}
        if ean and ean not in taken_ean:
            vals['barcode'] = barcode
            taken_ean.add(ean)
        elif ean:
            report['skipped_ean'] += 1
        item_name = first_value(row, name_lines, _value)
        name = family_name or item_name or code
        brand = first_value(row, brand_lines, _value) or options.get('brand_name') or ''
        groups.setdefault(ref or f'R:{key}', [name, [], brand])[1].append([vals, item_name or key])
    for _name, items, _brand in groups.values():
        _differing_labels(items)
    report['revived'] = len(revive_ids)
    report['families'] = len(groups)
    report['variants_created'] = sum(len(items) for _n, items, _b in groups.values())
    if dry_run:
        return report, env['product.template']
    touched = revive(env, revive_ids, wanted)
    env.cr.commit()
    matched = {ref: [v for v in ids if len(refs_of[v]) == 1] for ref, ids in matched.items()}
    report['variants_created'] = 0
    Brand = env['ke.product.brand']
    brands = {}
    by_brand = {}
    for ref, (name, items, brand) in groups.items():
        by_brand.setdefault(brand, {})[ref] = (name, items)
    for brand, brand_groups in by_brand.items():
        if brand not in brands:
            brands[brand] = _resolve_brand(Brand, brand) if brand else Brand
        touched |= create_families(env, {r: (n, [tuple(i) for i in items]) for r, (n, items) in brand_groups.items()},
                                   options, brands[brand], report, matched)
    return report, touched


def _differing_labels(items):
    """
    Nome di partenza delle varianti di una famiglia: la parte del nome dell'articolo che cambia tra le righe
    ("Marginal Carp X 1,50 Mt." / "… 1,80 Mt." → "1,50 Mt.", "1,80 Mt."). Le famiglie con specifiche del
    fornitore li ricevono poi dalle specifiche (ke_apply_supplier_names).
    """
    if len(items) < 2:
        return
    words = [re.split(r'[\s*]+', str(label).strip()) for _vals, label in items]
    common = 0
    for group in zip(*words):
        if len({w.casefold() for w in group}) > 1:
            break
        common += 1
    for item, w in zip(items, words):
        rest = ' '.join(w[common:]).strip(' -,')
        item[1] = rest or item[0].get('default_code')


def _resolve_brand(Brand, name):
    """Marca: il nome intero, se no la prima parola ("C4 SPEARFISHING" → C4), se no creata "Da verificare"."""
    brand, ignored = Brand._match(name)
    if brand or ignored:
        return brand
    first = name.split()[0] if name.split() else ''
    if first and first != name:
        brand, ignored = Brand._match(first)
        if brand or ignored:
            return brand
    return Brand.find_or_create(name)


def _created_summary(report, dry_run):
    if dry_run:
        lines = [f'CREAZIONE (verifica): {report["revived"]} prodotti archiviati da riattivare; '
                 f'{report["variants_created"]} articoli da creare in {report["families"]} famiglie '
                 f'(nuove o aggiunte a famiglie esistenti)']
    else:
        lines = [f'CREAZIONE: {report["revived"]} prodotti archiviati riattivati; {report["variants_created"]} '
                 f'articoli creati — {report["families_new"]} famiglie nuove, {report["families_existing"]} '
                 f'aggiunte a famiglie esistenti; nomi applicati a {report["names"]} prodotti']
    if report['not_created']:
        lines.append(f'Righe non create né riattivate ("Non creare né riattivare se"): {report["not_created"]}')
    if report['skipped_ean']:
        lines.append(f'Articoli creati senza EAN (EAN già usato da un altro prodotto): {report["skipped_ean"]}')
    if report['errors']:
        lines.append(f'Famiglie non create ({len(report["errors"])}): ' + ' | '.join(report['errors'][:10]))
    return lines


def _note_family(families, vid, ref, name, by_code):
    """
    Famiglia del fornitore di una variante. L'abbinamento per codice vale più di quello per EAN; due righe
    dello stesso livello con famiglie diverse (un EAN riusato) → ambigua, non si scrive.
    """
    current = families.get(vid)
    if current is None or (by_code and not current[2]):
        families[vid] = [ref, name, by_code, False]
    elif current[2] == by_code and current[0] != ref:
        if by_code:
            # Lo stesso articolo in due punti del listino (C4: pinne UP sotto "PINNE UP BLACK" e "PINNE UP"):
            # vale l'ultima riga. Ambigua solo per EAN (un EAN riusato da articoli diversi).
            families[vid] = [ref, name, by_code, False]
        else:
            current[3] = True


def _write_families(Variant, families):
    written = 0
    for vid, (ref, name, _by_code, ambiguous) in families.items():
        if ambiguous:
            continue
        variant = Variant.browse(vid)
        vals = {}
        if variant.ke_supplier_family_ref != ref:
            vals['ke_supplier_family_ref'] = ref
        if name and variant.ke_supplier_family_name != name:
            vals['ke_supplier_family_name'] = name
        if vals:
            variant.write(vals)
            written += 1
    return written


def _write_dims(tmpl, row, dims, options, parse_weight, parse_linear_to_m):
    """Peso (kg) e dimensioni (cm) della confezione, solo nei campi vuoti del prodotto."""
    vals = {}
    weight_unit = (_value(row, dims['_weight_unit']).strip().lower() if dims['_weight_unit'] else '') \
        or options.get('weight_unit') or 'g'
    dim_unit = (_value(row, dims['_dim_unit']).strip().lower() if dims['_dim_unit'] else '') \
        or options.get('volume_unit') or 'cm'
    if dims['weight'] and not tmpl.weight:
        kg = parse_weight(_value(row, dims['weight']), weight_unit)
        if 0 < kg < 500:
            vals['weight'] = round(kg, 3)
    for target, field in (('_volume_l', 'product_length'), ('_volume_w', 'product_width'),
                          ('_volume_h', 'product_height')):
        if dims[target] and field in tmpl._fields and not tmpl[field]:
            cm = parse_linear_to_m(_value(row, dims[target]), dim_unit) * 100
            if 0 < cm < 1000:
                vals[field] = round(cm, 2)
    if vals:
        tmpl.write(vals)
    return bool(vals)
