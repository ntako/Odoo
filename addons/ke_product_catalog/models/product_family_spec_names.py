"""
Specifiche dai nomi delle varianti (2026-12-01).

Famiglie che hanno ancora solo "Variante" (o "Taglia", "Colore" generici) e nessuna specifica del fornitore
che distingua le varianti: le informazioni stanno solo nel nome della variante ("300 MT - 0.20mm",
"Micro Barb 10bx15pz 12", "BSRD 80mm/24,5g 5pcs"). Da lì:

1. misure con unità (spec_text.specs_from_text: diametro, lunghezza, peso, grammatura, carico, pezzi…);
2. la parte che cambia tra le varianti (tolte le parole uguali in tutte), con il significato dato dalla
   categoria del sito: amo → misura amo ("12", "1/0"), mulinello → misura ("4000", "S.20"), egi → misura
   ("3,5"), minuteria → misura, abbigliamento/subacquea → taglia ("XL", "42/43"), esca artificiale → colore
   ("BSRD", "Red Head"). Solo se TUTTE le varianti della famiglia hanno una parte che rispetta la regola.

Fonte "Nome della variante" (name): sotto fornitore e manuale (non li tocca mai, e un import del fornitore la
sostituisce), sopra Amazon (Namaka Ocean: il nome diceva 5,6 kg, Amazon 0,5 kg). Si scrive solo dove la
variante non ha già un valore del fornitore o manuale. Poi le uguali vanno sul prodotto e le proposte di
attributi le usano come quelle del fornitore.
"""
import re
from collections import Counter, defaultdict

from odoo import api, models

from ..spec_rules import SPEC_KEYS, parse_spec, render, render_own
from ..spec_text import specs_from_text

_SIZE = r'(?:XXS|XS|S|M|L|XL|XXL|XXXL|[2-5]XL)'
# Misura delle egi: sempre con un decimale, come la scrivono marche e fornitori ("#3.0", "S.3,0"; 2026-12-28).
_EGI_SIZE = re.compile(r'(?:#|N\.?\s*|S\.?\s*)?(\d(?:[.,]\d)?)', re.I)
# (categoria del sito, specifica, valore ammesso per la parte che cambia, pulizia del valore)
REMAINDER_RULES = [
    (re.compile(r'/ Ami\b', re.I), 'hook_size',
     re.compile(r'(?:N\.?\s*|#\s*)?(\d{1,2}(?:/0)?)', re.I)),
    (re.compile(r'/ Mulinelli\b', re.I), 'size',
     re.compile(r'(?:S\.?\s*|SIZE\s*|MISURA\s*)?(\d{1,2}[.,]\d{3}|\d{2,5})', re.I)),
    (re.compile(r'/ Esche artificiali / Egi\b', re.I), 'size', _EGI_SIZE),
    (re.compile(r'/ Minuteria\b', re.I), 'size',
     re.compile(r'(?:N\.?\s*|#\s*|SZ\.?\s*)?(\d{1,2}(?:/0)?)', re.I)),
    (re.compile(r'Abbigliamento|Guanti|calzature|Subacquea', re.I), 'size',
     re.compile(rf'({_SIZE}(?:\s*/\s*{_SIZE})?|\d{{2}}(?:\s*[/-]\s*\d{{2}})?)', re.I)),
    (re.compile(r'/ Esche artificiali\b', re.I), 'color',
     # Niente cifre: "Gr.90", "set3", "SAV-64043" non sono colori.
     re.compile(r'(?:COL\.?\s*)?([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ /&\-\.\']{0,40})', re.I)),
]
# Taglie da abbigliamento in qualsiasi categoria (guanti, stivali, giacche non ancora classificati).
_SIZE_ANYWHERE = re.compile(rf'({_SIZE}(?:\s*/\s*{_SIZE})?)', re.I)
_TOKEN = re.compile(r'\S+')
_ROD_CATEG = re.compile(r'/ Canne\b', re.I)
_LINE_CATEG = re.compile(r'/ Fili\b', re.I)
_FEET = re.compile(r"\d\s*'")
# Set di pesi diversi ("50g-60g-75g-100g", "10 - 20 - 30 g"): almeno tre numeri, così un intervallo ("7-28 g") resta fuori.
_WEIGHT_SET = re.compile(r'(?<![\w.,])(\d+(?:[.,]\d+)?\s*(?:gr?\b\.?)?(?:\s*[-–/+]\s*\d+(?:[.,]\d+)?\s*(?:gr?\b\.?)?){2,})', re.I)


def weight_set(label):
    """"50 - 60 - 75 - 100 g" se l'etichetta elenca i pesi di un set (in ordine crescente), altrimenti None."""
    for m in _WEIGHT_SET.finditer(label or ''):
        text = m.group(1).strip()
        numbers = [n.replace('.', ',') for n in re.findall(r'\d+(?:[.,]\d+)?', text)]
        sizes = [float(n.replace(',', '.')) for n in numbers]
        if re.search(r'gr?\.?$', text, re.I) and all(a < b for a, b in zip(sizes, sizes[1:])):
            return ' - '.join(numbers) + ' g'
    return None


def remainders(labels):
    """La parte di ogni etichetta che non è uguale in tutte (parole intere, nell'ordine)."""
    tokens = [_TOKEN.findall(l or '') for l in labels]
    if not tokens:
        return []
    common = Counter(tokens[0])
    for tk in tokens[1:]:
        common &= Counter(tk)
    out = []
    for tk in tokens:
        left = Counter(common)
        rest = []
        for t in tk:
            if left[t]:
                left[t] -= 1
            else:
                rest.append(t)
        out.append(' '.join(rest).strip(' -–/|,;'))
    return out


# Galleggiamento dei Trabucco R.PRO nella parte che cambia: "HRH F", "S PRH", "BLUE SARDINE S" (2026-12-23).
_LURE_CATEG = re.compile(r'/ Esche artificiali\b', re.I)
_BUOYANCY_TOKENS = {'F': 'Floating', 'S': 'Sinking', 'SS': 'Slow sinking', 'SP': 'Suspending'}


def buoyancy_split(parts):
    """
    ([galleggiamento], [resto]) se ogni parte ha una sola sigla di galleggiamento (F, S, SS, SP, maiuscola)
    accanto ad altre parole e le sigle non sono tutte uguali; altrimenti None. Una sigla da sola resta il
    colore: "S" tra "HSP", "BLK" è il codice colore del Blaster F.
    """
    buoys, rests = [], []
    for part in parts:
        tokens = part.split()
        found = [t for t in tokens if t in _BUOYANCY_TOKENS]
        if len(found) != 1 or len(tokens) < 2:
            return None
        tokens.remove(found[0])
        buoys.append(_BUOYANCY_TOKENS[found[0]])
        rests.append(' '.join(tokens))
    return (buoys, rests) if len(set(buoys)) > 1 else None


# Anelli e perline (2026-12-28): il numero è il diametro in mm ("ANELLINE TAGL. INOX DIAM.MM" 5–10, perline
# luminose 5–12), non una misura. Solo nella minuteria, se lo dice il nome o la categoria è Perline.
_MM_NAME = re.compile(r'\bdiam\b|\bdiam\.|ø|\bperlin[ae]\b|\bbeads?\b', re.I)
_MM_VALUE = re.compile(r'(\d{1,2}(?:[.,]\d)?)\s*(?:mm)?', re.I)
_MINUTERIA = re.compile(r'/ Minuteria\b', re.I)
_PERLINE = re.compile(r'/ Perline\b', re.I)


def bead_diameter(value):
    """Spec del diametro di anelli e perline (da 1 a 30 mm): oltre il limite dei fili (3 mm)."""
    number = float(value.replace(',', '.'))
    return ('num', number, 'mm', 1) if 1 <= number <= 30 else None


def remainder_specs(categ, labels, parts=None, name=''):
    """[codice, [valore per etichetta]] della parte che cambia, se la regola vale per tutte; altrimenti None."""
    parts = remainders(labels) if parts is None else parts
    if not parts or not all(parts) or len(set(p.casefold() for p in parts)) < 2:
        return None
    # Prima le taglie (S/M/L sono anche parole: "Seika Mangianza S, M, L" non sono colori).
    rules = [('size', _SIZE_ANYWHERE)]
    if _MINUTERIA.search(categ or '') and (_PERLINE.search(categ or '') or _MM_NAME.search(name or '')):
        rules.append(('diameter', _MM_VALUE))
    rules += [(code, rx) for categ_rx, code, rx in REMAINDER_RULES if categ_rx.search(categ or '')]
    for code, rx in rules:
        values = []
        for part in parts:
            m = rx.fullmatch(part)
            if not m:
                break
            value = m.group(1).strip()
            # "01" → "1" (ami, girelle); "1/0" e "0,5" restano.
            value = value.lstrip('0') if re.fullmatch(r'0+\d+', value) else value
            if rx is _EGI_SIZE:
                # "3" → "3,0", "3.5" → "3,5": altrimenti "3" e "3,0" sono due valori nel filtro del sito.
                whole, _, dec = value.replace('.', ',').partition(',')
                value = f'{whole},{dec or 0}'
            elif code == 'diameter':
                value = re.sub(r'^(\d+)[.,]0$', r'\1', value)
            values.append(value)
        else:
            return code, values
    return None


def still_found(row, found, variants):
    """La riga "Nome della variante" è ancora letta dai nomi: sulla variante, o (riga del prodotto) su tutte."""
    code = row.key_id.code
    if row.product_id:
        return code in found.get(row.product_id, {})
    return bool(variants) and all(code in found.get(v, {}) for v in variants)


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    def _ke_variant_labels(self):
        """{variante: etichetta}: i valori degli attributi che creano varianti (come nel nome)."""
        self.ensure_one()
        out = {}
        for variant in self.product_variant_ids:
            ptavs = variant.product_template_attribute_value_ids.filtered(
                lambda p: p.attribute_id.create_variant != 'no_variant')
            out[variant] = ' '.join(n for n in ptavs.with_context(lang='it_IT').mapped('name') if n)
        return out

    def _ke_specs_from_names(self):
        """{variante: {codice: spec}} letti dalle etichette della famiglia (vedi il docstring del file)."""
        self.ensure_one()
        labels = self._ke_variant_labels()
        if len(labels) < 2:
            return {}
        categ = self.categ_id.complete_name or ''
        # Canna solo dalla categoria del sito: "Combo Off Shore 25g" è un'esca (2026-12-01, produzione).
        rod = bool(_ROD_CATEG.search(categ))
        # Fili: i kg sono il carico di rottura anche se l'etichetta non dice "filo" ("1.9kg | 4lb | 100m").
        line = ' line' if _LINE_CATEG.search(categ) else ''
        found = {}
        for variant, label in labels.items():
            specs = specs_from_text(label + line, rod=rod)
            # Set di piombi: tutti i pesi, non solo il primo ("50g-60g-75g-100g" era diventato "50 g", 2026-12-18).
            weights = weight_set(label)
            if weights and not rod:
                specs.pop('casting_weight', None)
                specs['weight'] = ('text_all', weights)
            # Grammatura di lancio solo come intervallo su una canna: un peso da solo nel nome di una canna è il
            # peso della canna (Greys, Hardy: "92 g"), su un amo "Gr. 4-10" è la misura.
            cast = specs.get('casting_weight')
            if cast and not (rod and '-' in str(cast[1])):
                del specs['casting_weight']
            # Misure in piedi e pollici ("9' 6\" #5"): "6\"" letto come 15,2 cm non è la lunghezza.
            if _FEET.search(label):
                specs.pop('length', None)
            found[variant] = specs
        extras = []
        parts = remainders(list(labels.values()))
        split = buoyancy_split(parts) if _LURE_CATEG.search(categ) else None
        if split:
            buoys, parts = split
            extras.append(('buoyancy', buoys))
        extra = remainder_specs(categ, None, parts=parts, name=self.name)
        if extra:
            extras.append(extra)
        for code, values in extras:
            for variant, value in zip(labels, values):
                if code not in found[variant]:
                    spec = bead_diameter(value) if code == 'diameter' else parse_spec(code, [value], 'en_GB')
                    if spec:
                        found[variant][code] = spec
        return {v: s for v, s in found.items() if s}

    @api.model
    def _ke_families_without_spec_attributes(self):
        """Famiglie attive con più varianti e nessun attributo delle specifiche (solo "Variante" e simili)."""
        self.env.flush_all()
        self.env.cr.execute("""
            WITH fam AS (SELECT pp.product_tmpl_id t FROM product_product pp
                           JOIN product_template pt ON pt.id = pp.product_tmpl_id
                          WHERE pp.active AND pt.active GROUP BY 1 HAVING count(*) > 1)
            SELECT t FROM fam WHERE t NOT IN (
                SELECT ptal.product_tmpl_id FROM product_template_attribute_line ptal
                  JOIN product_attribute pa ON pa.id = ptal.attribute_id
                 WHERE pa.create_variant != 'no_variant' AND COALESCE(pa.ke_spec_code, '') != '')
            ORDER BY t""")
        return self.browse([r[0] for r in self.env.cr.fetchall()])

    def ke_specs_from_variant_names(self, dry_run=False):
        """
        Scrive le specifiche lette dai nomi delle varianti (fonte "Nome della variante") dove la variante non ha
        già un valore del fornitore o manuale, e toglie quelle di questa fonte che la regola non trova più
        (2026-12-28: anelli e perline avevano ancora "Misura 5" accanto al nuovo "Diametro 5 mm"). Ritorna
        {'families', 'values', 'removed', 'by_code': {codice: n}}.
        """
        Key = self.env['ke.product.spec.key'].sudo()
        keys = {}
        langs = sorted(self.env['res.lang'].search([]).mapped('code'), key=lambda l: (l == 'en_US', l))
        self.env.flush_all()
        self.env.cr.execute("""
            SELECT s.product_tmpl_id, s.product_id, k.code FROM ke_product_spec s
              JOIN ke_product_spec_key k ON k.id = s.key_id
             WHERE s.source IN ('supplier', 'manual') AND s.product_tmpl_id = ANY(%s)""", (self.ids,))
        strong_tmpl, strong_var = set(), set()
        for tid, vid, code in self.env.cr.fetchall():
            (strong_var.add((vid, code)) if vid else strong_tmpl.add((tid, code)))
        stale = self._ke_stale_name_specs()
        families, written, removed, by_code = 0, 0, 0, Counter()
        for tmpl in self:
            found = tmpl._ke_specs_from_names()
            old = stale.get(tmpl.id)
            if old:
                drop = old.filtered(lambda r: not still_found(r, found, tmpl.product_variant_ids))
                removed += len(drop)
                if drop and not dry_run:
                    drop.unlink()
            todo = {v: {c: s for c, s in specs.items()
                        if (v.id, c) not in strong_var and (tmpl.id, c) not in strong_tmpl}
                    for v, specs in found.items()}
            todo = {v: s for v, s in todo.items() if s}
            if not todo:
                continue
            families += 1
            for variant, specs in todo.items():
                by_code.update(list(specs))
                written += len(specs)
                if dry_run:
                    continue
                for code in specs:
                    if code not in keys:
                        keys[code] = Key._ensure(code, SPEC_KEYS[code][1], SPEC_KEYS[code][0]) if code in SPEC_KEYS \
                            else Key.search([('code', '=', code)], limit=1)
                for lang in langs:
                    values = {keys[c]: render(s, lang) or render_own(s) for c, s in specs.items() if keys.get(c)}
                    tmpl._ke_set_specs({k: v for k, v in values.items() if v}, 'name', lang, variant=variant)
        if not dry_run and families:
            self._ke_merge_common_specs()
        return {'families': families, 'values': written, 'removed': removed, 'by_code': dict(by_code)}

    def _ke_stale_name_specs(self):
        """
        {id prodotto: righe "Nome della variante"} delle famiglie che hanno ancora solo attributi generici
        ("Variante"): le sole dove queste righe vengono tutte da qui. Nelle famiglie con attributi delle
        specifiche la stessa fonte la scrivono anche "Cambia attributo" e il colore dopo un'unione: non si toccano.
        """
        self.env.flush_all()
        self.env.cr.execute("""
            SELECT s.id, s.product_tmpl_id FROM ke_product_spec s
             WHERE s.source = 'name' AND s.product_tmpl_id = ANY(%s)
               AND s.product_tmpl_id NOT IN (
                   SELECT ptal.product_tmpl_id FROM product_template_attribute_line ptal
                     JOIN product_attribute pa ON pa.id = ptal.attribute_id
                    WHERE pa.create_variant != 'no_variant' AND COALESCE(pa.ke_spec_code, '') != ''
                      AND ptal.product_tmpl_id = ANY(%s))""", (self.ids, self.ids))
        rows = defaultdict(list)
        for rid, tid in self.env.cr.fetchall():
            rows[tid].append(rid)
        Spec = self.env['ke.product.spec']
        return {tid: Spec.browse(ids) for tid, ids in rows.items()}
