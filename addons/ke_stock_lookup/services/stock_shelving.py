"""
Logica di "Sposta su scaffale" (2026-12-22): si legge l'etichetta dell'ubicazione, poi la merce che ci si mette.

"Da sistemare" = merce del magazzino fisico senza uno scaffale vero: l'ubicazione principale (CAV/Arundo, dove
arriva la merce ricevuta) e le ubicazioni interne senza codice a barre (lo schema vecchio M1-R10-S1-DX…). Le
ubicazioni nuove (S12-01-3R, BN04, ES01…) hanno tutte il codice a barre: la merce già lì non si tocca.
"""
from .stock_lookup import move_quantity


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


def source_locations(env, warehouse, exclude=None):
    """Ubicazioni "da sistemare", nell'ordine in cui si svuotano: prima quelle vecchie (per nome), poi la principale."""
    root = stock_root(warehouse)
    old = env['stock.location'].search([('usage', '=', 'internal'), ('location_id', 'child_of', root.id),
                                        ('id', '!=', root.id), ('barcode', '=', False)], order='complete_name')
    return (old | root) - (exclude or env['stock.location'])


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


def shelve(env, product, destination, quantity, warehouse):
    """
    Sposta 'quantity' pezzi nella destinazione prendendoli dalle ubicazioni da sistemare, nell'ordine di
    source_locations. Restituisce (spostati, [(ubicazione di partenza, pezzi)]): se non bastano, il resto non si
    sposta e non si inventa (lo corregge un responsabile, per esempio con Cerca merce).
    """
    sources = source_locations(env, warehouse, destination)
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
