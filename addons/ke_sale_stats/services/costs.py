"""
Costo mancante sulle righe d'ordine (2026-12-29).

sale_margin fissa il costo (purchase_price) quando la riga nasce: se allora il prodotto non aveva
costo la riga resta a 0 anche dopo, e il suo margine è "non calcolabile". Qui si riprende il costo
attuale del prodotto, con lo stesso calcolo di sale_margin (unità di misura della riga, valuta
dell'ordine alla data dell'ordine), solo per le righe confermate ancora a 0 e solo se il prodotto
ora un costo ce l'ha. Le righe che hanno già un costo non si toccano mai.
"""


def missing_cost_lines(env):
    """Righe confermate di prodotti fisici con costo 0."""
    return env['sale.order.line'].search([
        ('state', '=', 'sale'),
        ('display_type', '=', False),
        ('product_id.type', '=', 'consu'),
        ('purchase_price', '=', 0),
    ])


def _current_cost(line):
    line = line.with_company(line.company_id)
    product = line.product_id
    if product.standard_price <= 0:
        return 0.0
    cost = product.uom_id._compute_price(product.standard_price, line.product_uom_id)
    return line._convert_to_sol_currency(cost, product.cost_currency_id)


def cost_summary(env):
    """(righe che prendono il costo, righe che restano senza, prodotti ancora senza costo)."""
    lines = missing_cost_lines(env)
    fillable = lines.filtered(lambda l: l.with_company(l.company_id).product_id.standard_price > 0)
    rest = lines - fillable
    return len(fillable), len(rest), len(rest.product_id)


def fill_missing_costs(env):
    """Scrive il costo attuale sulle righe a 0. Restituisce quante righe ha aggiornato."""
    done = 0
    for line in missing_cost_lines(env):
        cost = _current_cost(line)
        if cost > 0:
            line.purchase_price = cost
            done += 1
    return done
