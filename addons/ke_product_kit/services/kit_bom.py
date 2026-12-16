"""
Distinte base dei kit lette dal codice prodotto.

Un kit ha come codice il prefisso del fornitore seguito dai numeri dei
componenti: SUDP-538126-538122-538125 → SUDP-538126, SUDP-538122, SUDP-538125.
La distinta creata è NORMALE (assemblaggio): il kit ha giacenza propria
(kit confezionati in FBA e a Cavallino), vedi __manifest__.
"""
import re

# Prefisso + almeno due parti: "SUDP-538126-538122". Le parti sono codici
# alfanumerici (SACAR-34911-50303B).
KIT_CODE_RE = re.compile(r'^([A-Z]+)((?:-[0-9A-Z]+){2,})$')


def split_kit_code(code):
    """Codici dei componenti di un codice kit, nell'ordine; [] se non è un kit.
    Un componente ripetuto compare più volte (quantità 2)."""
    match = KIT_CODE_RE.match((code or '').strip().upper())
    if not match:
        return []
    prefix = match.group(1)
    return ['%s-%s' % (prefix, part) for part in match.group(2).strip('-').split('-')]


def code_map(env):
    """{CODICE: [id, …]} di tutti i prodotti attivi con un codice interno, letto
    una volta sola (decine di migliaia di prodotti: una ricerca per codice
    sarebbe troppo lenta)."""
    result = {}
    for row in env['product.product'].search_read([('default_code', '!=', False)], ['default_code']):
        result.setdefault(row['default_code'].strip().upper(), []).append(row['id'])
    return result


def find_components(env, codes, codes_map=None):
    """{codice: product.product attivo} per i codici trovati (codice interno
    esatto, maiuscole/minuscole ignorate). Un codice usato da più prodotti
    attivi resta fuori: non si sa quale sia."""
    found = {}
    if not codes:
        return found
    if codes_map is None:
        codes_map = {}
        for product in env['product.product'].search(
                ['|'] * (len(set(codes)) - 1) + [('default_code', '=ilike', c) for c in set(codes)]):
            codes_map.setdefault(product.default_code.strip().upper(), []).append(product.id)
    for code in set(codes):
        ids = codes_map.get(code.upper(), [])
        if len(ids) == 1:
            found[code] = env['product.product'].browse(ids[0])
    return found


def has_bom(env, product):
    """Il kit (o il suo modello, per una distinta valida per tutte le varianti)
    ha già una distinta base attiva."""
    return bool(env['mrp.bom'].search_count([
        '|', ('product_id', '=', product.id),
        '&', ('product_id', '=', False), ('product_tmpl_id', '=', product.product_tmpl_id.id),
    ]))


def _looks_like_kit(parts):
    """Codice da kit anche senza componenti in Odoo: tutte le parti sono codici
    della stessa lunghezza, almeno 5 caratteri con almeno una cifra
    (TUB-4571301-4571304-4571306). Esclude codice + misura (SPRO-146521-1000,
    SPRO-6203-4540), codice + confezione (MGP-T10704-2) e SKU Amazon generati
    (CM-TGLA-HWPJ)."""
    rests = [p.split('-', 1)[1] for p in parts]
    return (len({len(r) for r in rests}) == 1 and len(rests[0]) >= 5
            and all(any(ch.isdigit() for ch in r) for r in rests))


def kit_candidates(env):
    """Prodotti attivi con un codice da kit: almeno un componente già in Odoo,
    oppure parti tutte della stessa forma (kit con tutti i componenti da creare)."""
    codes_map = code_map(env)
    ids = []
    for code, product_ids in codes_map.items():
        parts = split_kit_code(code)
        if parts and (any(len(codes_map.get(p, [])) == 1 for p in parts) or _looks_like_kit(parts)):
            ids += product_ids
    return env['product.product'].browse(ids)


def create_kit_bom(env, product, components):
    """Crea la distinta normale del kit: 1 kit = 1 pezzo di ogni componente
    (un codice ripetuto vale 2). `components`: lista di product.product
    nell'ordine del codice."""
    qty_by_product = {}
    for component in components:
        qty_by_product[component] = qty_by_product.get(component, 0) + 1
    tmpl = product.product_tmpl_id
    return env['mrp.bom'].create({
        'product_tmpl_id': tmpl.id,
        # Distinta della sola variante se il modello ne ha più di una.
        'product_id': product.id if len(tmpl.product_variant_ids) > 1 else False,
        'product_qty': 1.0,
        'type': 'normal',
        'bom_line_ids': [(0, 0, {
            'product_id': component.id,
            'product_qty': qty,
        }) for component, qty in qty_by_product.items()],
    })


# Parole da kit da togliere dal nome proposto per un componente:
# "KIT 2/3/4 Pezzi", "Set da 4 pezzi", "Kit da 3pz", "KIT 3 o 4 Pezzi".
_KIT_WORDS_RE = re.compile(
    r'\s*\b(?:kit|set)\b(?:\s+da)?(?:\s+\d+(?:\s*(?:/|,|o)\s*\d+)*)?\s*(?:pezzi|pz|pcs)?\b\.?',
    re.IGNORECASE,
)


def component_code_problem(code):
    """Motivo per cui un codice ricavato dal kit non va creato come prodotto,
    oppure '' se va bene. MGP-T10704-2 o SUDP-10643-Y non sono kit: l'ultima
    parte è una confezione o una misura, non un codice."""
    part = code.split('-', 1)[1] if '-' in code else code
    if len(part) < 4:
        return 'codice troppo corto, non sembra un articolo'
    return ''


def propose_component_name(kit, code):
    """Nome proposto per un componente: il nome del kit senza le parole da
    kit, più il codice del componente (da correggere a mano: colore e misura
    del singolo pezzo non si ricavano dal kit)."""
    base = _KIT_WORDS_RE.sub(' ', kit.product_tmpl_id.name or '')
    base = re.sub(r'\s+', ' ', base).strip(' -–|,')
    base = re.sub(r'([–-])\s*([–-])', r'\1', base)
    return '%s – %s' % (base, code) if base else code


def create_component(env, code, name, kit):
    """Crea il componente mancante copiando dal kit categoria, marca, imposte,
    unità di misura e se è venduto/acquistato. Niente EAN, prezzo e costo: non
    si ricavano dal kit."""
    tmpl = kit.product_tmpl_id
    vals = {
        'name': name,
        'default_code': code,
        'type': tmpl.type,
        'is_storable': tmpl.is_storable,
        'categ_id': tmpl.categ_id.id,
        'uom_id': tmpl.uom_id.id,
        'sale_ok': tmpl.sale_ok,
        'purchase_ok': tmpl.purchase_ok,
        'taxes_id': [(6, 0, tmpl.taxes_id.ids)],
        'supplier_taxes_id': [(6, 0, tmpl.supplier_taxes_id.ids)],
        'list_price': 0.0,
    }
    if 'ke_brand_id' in tmpl._fields:
        vals['ke_brand_id'] = tmpl.ke_brand_id.id
    return env['product.product'].create(vals)
