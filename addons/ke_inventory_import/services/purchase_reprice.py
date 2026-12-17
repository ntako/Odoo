"""
Ricalcolo dei prezzi di una richiesta di preventivo dal listino del fornitore
(2026-12-17, richiesta dell'utente).

Odoo copia prezzo e sconto dalla riga fornitore (product.supplierinfo) solo
quando si sceglie il prodotto o si cambia la quantità: se il listino cambia
dopo, o il prodotto non aveva ancora la riga fornitore, la riga d'ordine resta
col prezzo vecchio (anche 0). Qui si rifà lo stesso calcolo di Odoo su tutte le
righe, anche su quelle col prezzo scritto a mano.

Righe saltate: sezioni e note, già fatturate. Prodotti senza riga per questo
fornitore: il prezzo resta com'è (se è 0 si prova il costo del prodotto, come
fa Odoo).
"""


def reprice(order):
    """Ricalcola prezzo e sconto delle righe dal listino; restituisce i conteggi."""
    lines = order.order_line.filtered(lambda l: l.product_id and not l.display_type and not l.invoice_lines)
    before = {line.id: (line.price_unit, line.discount) for line in lines}
    for line in lines:
        # Odoo non ricalcola le righe col prezzo cambiato a mano (technical_price_unit diverso): si sblocca
        if line.technical_price_unit != line.price_unit:
            line.technical_price_unit = line.price_unit
    lines._compute_price_unit_and_date_planned_and_name()
    no_seller = lines.filtered(lambda l: not l.selected_seller_id)
    changed = lines.filtered(lambda l: (l.price_unit, l.discount) != before[l.id])
    return {
        'lines': len(lines),
        'changed': len(changed),
        'no_seller': no_seller.mapped(lambda l: l.product_id.default_code or l.product_id.display_name),
    }
