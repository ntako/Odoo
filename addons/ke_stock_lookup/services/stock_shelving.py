"""
Logica di "Sposta su scaffale" (2026-12-22): si legge l'etichetta dell'ubicazione, poi la merce che ci si mette.

"Da sistemare" = merce del magazzino fisico senza uno scaffale vero: l'ubicazione principale (CAV/Arundo, dove
arriva la merce ricevuta) e le ubicazioni interne senza codice a barre (lo schema vecchio M1-R10-S1-DX…). Le
ubicazioni nuove (S12-01-3R, BN04, ES01…) hanno tutte il codice a barre: la merce già lì non si tocca.
"""
from .stock_lookup import move_quantity, set_quantity


def stock_root(warehouse):
    return warehouse.lot_stock_id


def find_location(env, code, warehouse):
    """Ubicazione interna del magazzino con questo codice a barre (o questo nome), se c'è."""
    code = (code or '').strip()
    if not code:
        return env['stock.location']
    domain = [('usage', '=', 'internal'), ('location_id', 'child_of', stock_root(warehouse).id)]
    Location = env['stock.location']
    return Location.search(domain + [('barcode', '=ilike', code)], limit=1) \
        or Location.search(domain + ['|', ('name', '=ilike', code), ('complete_name', '=ilike', code)], limit=1)


def source_locations(env, warehouse, exclude=None, root_first=False):
    """
    Ubicazioni "da sistemare", nell'ordine in cui si svuotano: prima quelle vecchie (per nome), poi la principale.
    root_first: prima la principale (Metti a posto: la merce appena ricevuta è lì).
    """
    root = stock_root(warehouse)
    old = env['stock.location'].search([('usage', '=', 'internal'), ('location_id', 'child_of', root.id),
                                        ('id', '!=', root.id), ('barcode', '=', False)], order='complete_name')
    return ((root | old) if root_first else (old | root)) - (exclude or env['stock.location'])


def free_by_location(env, product, locations):
    """{ubicazione: pezzi liberi} del prodotto (giacenza meno i pezzi riservati per ordini), solo dove ce n'è."""
    out = {}
    for quant in env['stock.quant'].search([('product_id', '=', product.id), ('location_id', 'in', locations.ids)]):
        free = quant.quantity - quant.reserved_quantity
        if free > 0:
            out[quant.location_id] = out.get(quant.location_id, 0.0) + free
    return out


def free_to_shelve(env, product, warehouse, destination):
    return sum(free_by_location(env, product, source_locations(env, warehouse, destination)).values())


def shelve(env, product, destination, quantity, warehouse, root_first=False):
    """
    Sposta 'quantity' pezzi nella destinazione prendendoli dalle ubicazioni da sistemare, nell'ordine di
    source_locations. Restituisce (spostati, [(ubicazione di partenza, pezzi)]): se non bastano, il resto non si
    sposta e non si inventa (lo corregge un responsabile, per esempio con Cerca merce).
    """
    sources = source_locations(env, warehouse, destination, root_first)
    free = free_by_location(env, product, sources)
    left, taken = quantity, []
    for location in sources:
        if left <= 0:
            break
        qty = min(left, free.get(location, 0.0))
        if qty > 0:
            move_quantity(env, product, location, destination, qty)
            taken.append((location, qty))
            left -= qty
    return quantity - max(left, 0.0), taken


def usual_locations(env, product, warehouse, limit=2):
    """Dove sta di solito: le ubicazioni nuove (con codice a barre) dove il prodotto c'è già, prima le più piene."""
    root = stock_root(warehouse)
    quants = env['stock.quant'].search([('product_id', '=', product.id), ('quantity', '>', 0),
                                        ('location_id', 'child_of', root.id), ('location_id', '!=', root.id),
                                        ('location_id.barcode', '!=', False)])
    by_location = {}
    for quant in quants:
        by_location[quant.location_id] = by_location.get(quant.location_id, 0.0) + quant.quantity
    ordered = [loc.id for loc, _qty in sorted(by_location.items(), key=lambda r: -r[1])][:limit]
    return env['stock.location'].browse(ordered)


def received_by_product(picking):
    """{prodotto: pezzi} arrivati con il ricevimento convalidato."""
    out = {}
    for move in picking.move_ids.filtered(lambda m: m.state == 'done'):
        qty = move.product_uom._compute_quantity(move.quantity, move.product_id.uom_id, round=False)
        out[move.product_id] = out.get(move.product_id, 0.0) + qty
    return out


def taken_text(taken):
    return ', '.join(f'{loc.name} {qty:g}' for loc, qty in taken) or False


# ── Inventario a scaffale ───────────────────────────────────────────────────

def on_location(env, location):
    """{prodotto: (pezzi, riservati)} nell'ubicazione, solo dove c'è qualcosa."""
    out = {}
    for quant in env['stock.quant'].search([('location_id', '=', location.id)]):
        if quant.quantity or quant.reserved_quantity:
            qty, reserved = out.get(quant.product_id, (0.0, 0.0))
            out[quant.product_id] = (qty + quant.quantity, reserved + quant.reserved_quantity)
    return out


def apply_count(env, product, location, counted, warehouse, can_adjust):
    """
    Il ripiano contato: 'counted' pezzi del prodotto in 'location' (deciso con l'utente il 2026-12-22).
      Più pezzi di Odoo: la differenza si prende dalla merce da sistemare; il resto, se manca anche lì, diventa una
        rettifica di inventario solo per i responsabili (can_adjust), se no resta da controllare.
      Meno pezzi: la differenza torna "da sistemare" in CAV/Arundo, senza rettifica: la giacenza resta finché la merce
        salta fuori altrove o un responsabile la azzera. I pezzi riservati per ordini non si spostano.
    Restituisce {'taken': [(ubicazione, pezzi)], 'adjusted': +pezzi, 'back': pezzi tornati, 'short': pezzi non
    sistemati, 'reserved': pezzi riservati rimasti lì}.
    """
    qty, reserved = on_location(env, location).get(product, (0.0, 0.0))
    out = {'taken': [], 'adjusted': 0.0, 'back': 0.0, 'short': 0.0, 'reserved': 0.0}
    rounding = product.uom_id.rounding / 2
    if counted > qty + rounding:
        moved, out['taken'] = shelve(env, product, location, counted - qty, warehouse)
        left = counted - qty - moved
        if left > rounding:
            if can_adjust:
                set_quantity(env, product, location, counted)
                out['adjusted'] = left
            else:
                out['short'] = left
    elif counted < qty - rounding:
        back = min(qty - counted, qty - reserved)
        if back > rounding:
            move_quantity(env, product, location, stock_root(warehouse), back)
            out['back'] = back
        out['reserved'] = qty - counted - out['back']
    return out
