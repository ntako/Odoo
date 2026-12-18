"""
Quantità FBM da comunicare ad Amazon (2026-12-18): giacenza del magazzino FBM,
meno i pezzi riservati agli ordini da spedire, meno il margine di sicurezza.
Unico calcolo per sync automatica, pulsante sul prodotto, pubblicazione e nuova
inserzione. Nessuna chiamata Amazon qui.
"""
SAFETY_PARAM = 'ke_amazon_sync.fbm_safety_qty'
SAFETY_DEFAULT = 1


def safety_qty(env):
    """Pezzi da non mettere in vendita su Amazon FBM (0 ammesso)."""
    value = env['ir.config_parameter'].sudo().get_param(SAFETY_PARAM)
    if not value:  # mai impostato: False (int(False) sarebbe 0); lo zero scelto è la stringa '0'
        return SAFETY_DEFAULT
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return SAFETY_DEFAULT


def fbm_qty_by_variant(env, variants):
    """
    {id variante: pezzi vendibili su Amazon FBM}, mai sotto zero. Query diretta a
    stock.quant (il contesto 'warehouse' su product.template non scorpora, vedi
    CLAUDE.md). Senza magazzino FBM configurato: tutte le ubicazioni interne.
    """
    result = dict.fromkeys(variants.ids, 0)
    if not result:
        return result
    domain = [('product_id', 'in', variants.ids), ('location_id.usage', '=', 'internal')]
    warehouse = env.company.amazon_fbm_warehouse_id
    if warehouse:
        domain.append(('location_id', 'child_of', warehouse.view_location_id.id))
    else:
        domain.append(('company_id', '=', env.company.id))
    margin = safety_qty(env)
    for product, qty, reserved in env['stock.quant']._read_group(
            domain, ['product_id'], ['quantity:sum', 'reserved_quantity:sum']):
        result[product.id] = max(int((qty or 0) - (reserved or 0)) - margin, 0)
    return result


def fbm_qty(env, variant):
    """Pezzi vendibili su Amazon FBM per una variante."""
    return fbm_qty_by_variant(env, variant).get(variant.id, 0)
