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


def kit_candidates(env):
    """Prodotti attivi con un codice da kit e almeno un componente già in Odoo
    (gli altri, es. SPRO-146521-1000 = codice + misura, non sono kit)."""
    codes_map = code_map(env)
    ids = []
    for code, product_ids in codes_map.items():
        parts = split_kit_code(code)
        if parts and any(len(codes_map.get(p, [])) == 1 for p in parts):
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
