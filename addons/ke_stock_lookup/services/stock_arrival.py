"""
Logica di "Arrivo merce" (2026-12-21): da un codice letto ai pezzi, registrazione degli EAN degli imballi e
quantità contate nel ricevimento. La giacenza è sempre in pezzi: un imballo è un'unità di Odoo (uom.uom,
"Confezione da N") con il suo EAN per prodotto (product.uom).
"""
import re

from odoo.exceptions import UserError

from .stock_lookup import _by_sku, _ean_variants, packagings_by_ean


OPEN_RECEIPTS = [('picking_type_code', '=', 'incoming'), ('state', 'in', ('confirmed', 'waiting', 'assigned'))]
MAX_TIMES = 999

# "Leggo" (2026-12-28): per l'EAN del pezzo che è anche quello della confezione, si dice prima che cosa si legge e
# vale per tutte le letture, senza "Pezzo o confezione?" ogni volta.
READ_AS = [('ask', 'Chiedi'), ('piece', 'Pezzi'), ('pack', 'Confezioni')]
NO_PACK_NOTE = ' — NON ha confezioni: contato come pezzo'

# "5x", "5 x", "5*", "5×", da solo o seguito da un EAN ("5x8716851392622"). Non davanti a un codice interno: "2x10"
# potrebbe essere uno SKU; per quelli si scrive prima "2x" e poi il codice.
_TIMES = re.compile(r'^(\d{1,4})\s*[xX*×]\s*(\d{8,14})?$')


def split_times(code):
    """Codice letto → (moltiplicatore o None, codice rimasto)."""
    match = _TIMES.match(code.strip())
    if not match:
        return None, code
    return int(match[1]), match[2] or ''


def count_message(how, product, counted, expected):
    """Riga dell'ultima lettura: verde se va bene, rossa se il prodotto è in più o non è stato ordinato."""
    text = f'{how} {product.display_name}: {counted:g} di {expected:g}'
    if not expected:
        return {'message_ok': False, 'message': f'{how} {product.display_name}: NON è in questo ricevimento'
                                                f' ({counted:g} contati)'}
    if counted > expected:
        return {'message_ok': False, 'message': f'{text} — {counted - expected:g} IN PIÙ'}
    if counted == expected:
        return {'message_ok': True, 'message': f'{text} — completo'}
    return {'message_ok': True, 'message': text}


def pieces(uom, product):
    """Pezzi (unità del prodotto) in un imballo."""
    return uom._compute_quantity(1.0, product.uom_id, round=False)


def packs_without_ean(product):
    """Imballi del prodotto senza un EAN proprio: potrebbero avere lo stesso codice del pezzo."""
    return product.uom_ids - product.product_uom_ids.uom_id


def guess_pack(product, left):
    """
    Confezione da proporre per "Pezzo o confezione?" (2026-12-28): la più grande che divide esatti i pezzi ancora da
    contare (una famiglia Tubertini può avere varianti in scatole da 5 e da 10, tutte sul modello); se nessuna, la
    più piccola.
    """
    packs = packs_without_ean(product).sorted(lambda u: pieces(u, product))
    fits = packs.filtered(lambda u: 0 < pieces(u, product) <= left and abs(left / pieces(u, product)
                                                                          - round(left / pieces(u, product))) < 1e-6)
    return (fits[-1:] or packs[:1])


def resolve(env, code, expected):
    """
    Codice letto → (tipo, prodotto, pezzi):
      'ok'      si conta;
      'pack'    EAN del pezzo, ma il prodotto ha un imballo senza EAN: pezzo o confezione? lo dice chi legge;
      'many'    più prodotti con lo stesso codice;
      'unknown' nessuno.
    I prodotti del ricevimento (expected) vincono sugli altri.
    """
    Product = env['product.product']
    packs = packagings_by_ean(env, code)
    products = Product.search([('barcode', 'in', _ean_variants(code))])
    found = products | packs.product_id or _by_sku(env, code).filtered('active')
    found = (found & expected) or found
    if not found:
        return 'unknown', Product, 0
    if len(found) > 1:
        return 'many', found, 0
    pack = packs.filtered(lambda p: p.product_id == found)[:1]
    if pack and found not in products:
        return 'ok', found, pieces(pack.uom_id, found)
    if packs_without_ean(found):
        return 'pack', found, 0
    return 'ok', found, 1.0


def get_pack_uom(env, product, number):
    """L'unità "Confezione da N" del prodotto: quella che c'è già o una nuova."""
    uoms = env['uom.uom'].search([('relative_uom_id', '=', product.uom_id.id)])
    found = uoms.filtered(lambda u: abs(u.relative_factor - number) < 1e-6)[:1]
    return found or env['uom.uom'].create({
        'name': f'Confezione da {number}', 'relative_factor': number, 'relative_uom_id': product.uom_id.id})


def register_ean(env, product, code, number):
    """Salva un EAN nuovo: del pezzo (number = 1, solo se il prodotto non ne ha) o di una confezione da 'number'."""
    if not env.user.has_group('stock.group_stock_manager'):
        raise UserError('Gli EAN nuovi li possono registrare solo i responsabili di magazzino.')
    if not code.isdigit() or len(code) not in (8, 12, 13, 14):
        raise UserError(f'"{code}" non è un EAN: servono 8, 12, 13 o 14 cifre.')
    if number < 1:
        raise UserError('I pezzi per confezione devono essere almeno 1.')
    product = product.sudo()
    if number == 1:
        if product.barcode:
            raise UserError(f'{product.display_name} ha già l\'EAN {product.barcode}. Se è una confezione, scrivi '
                            'quanti pezzi contiene; se l\'EAN è cambiato, correggilo nella scheda del prodotto.')
        product.barcode = code
        return
    uom = get_pack_uom(product.env, product, number)
    product.product_tmpl_id.uom_ids |= uom
    product.env['product.uom'].create({'product_id': product.id, 'uom_id': uom.id, 'barcode': code})


def expected_by_product(picking):
    """
    [(prodotto, pezzi attesi, pezzi già contati)] del ricevimento, un prodotto per riga. Già contati: quelli di una
    conta riportata prima ("picked"), così una seconda conta prosegue e non li cancella.
    """
    out = {}
    for move in picking.move_ids.filtered(lambda m: m.state not in ('done', 'cancel')):
        row = out.setdefault(move.product_id, [0.0, 0.0])
        row[0] += move.product_qty
        row[1] += sum(move.move_line_ids.filtered('picked').mapped('quantity_product_uom'))
    return [(product, expected, counted) for product, (expected, counted) in out.items()]


def apply_counts(picking, counts):
    """
    Scrive nel ricevimento i pezzi contati ({prodotto: pezzi}); i prodotti non contati vanno a zero e restano
    da ricevere. Non conferma il ricevimento. Restituisce i prodotti contati che non sono nell'ordine.
    """
    if picking.state in ('done', 'cancel', 'draft'):
        raise UserError(f'{picking.name}: il ricevimento non è aperto.')
    moves = picking.move_ids.filtered(lambda m: m.state not in ('done', 'cancel'))
    for product in moves.product_id:
        left = counts.get(product, 0.0)
        product_moves = moves.filtered(lambda m: m.product_id == product)
        for i, move in enumerate(product_moves):
            # Più righe dello stesso prodotto: si riempiono in ordine, l'eventuale resto va sull'ultima.
            qty = left if i == len(product_moves) - 1 else min(left, move.product_qty)
            left -= qty
            _set_move_pieces(move, qty)
    return [p for p, qty in counts.items() if qty and p not in moves.product_id]


def _set_move_pieces(move, qty):
    """
    Quantità arrivata in pezzi. Con la riga del movimento in pezzi anche se l'ordine è in confezioni: 7 pezzi di una
    confezione da 6 non sarebbero un numero esatto di confezioni.
    """
    lines = move.move_line_ids
    if lines and sum(l.quantity_product_uom for l in lines) == qty:
        lines.picked = bool(qty)
        return
    lines.unlink()
    if qty:
        vals = move._prepare_move_line_vals(quantity=0)
        vals.update(quantity=qty, product_uom_id=move.product_id.uom_id.id, picked=True)
        move.env['stock.move.line'].create(vals)._apply_putaway_strategy()
