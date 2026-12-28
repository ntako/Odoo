"""
Fattura del fornitore in bozza dal controllo (2026-12-28). Righe come nel file: quantità, prezzo e sconto della
fattura (non dell'ordine). Le righe dell'ordine si collegano con il metodo di Odoo (_prepare_account_move_line),
così le quantità fatturate sull'ordine si aggiornano come con "Crea fattura".

In fondo, come sul piede della fattura: "Sconto finanziario N%" in negativo e le spese di trasporto, con l'IVA delle
righe (deciso con l'utente: una riga di sconto, non lo sconto aggiunto a ogni riga, così il totale è quello del
documento). Gli omaggi entrano a 0, senza IVA (in fattura "S15").
"""
from collections import Counter

from odoo.exceptions import UserError

from .check import allocate


def build_bill(check):
    order = check.purchase_id
    bill = check.bill_id
    lines, taxes_used = [], Counter()
    for row in check.line_ids.filtered(lambda l: l.kind == 'invoice').sorted('sequence'):
        if row.purchase_line_ids and not row.free:
            for pol, qty in allocate(row.purchase_line_ids.sorted('id'), row.qty_invoice, bill):
                vals = pol._prepare_account_move_line()
                vals.update(quantity=qty, price_unit=row.price_invoice, discount=row.discount_invoice)
                vals.pop('display_type', None)
                lines.append(vals)
                taxes_used[tuple(pol.tax_ids.ids)] += 1
            continue
        product = row.product_id
        if row.free:
            taxes = []
        else:
            taxes = product.supplier_taxes_id.filtered(lambda t: t.company_id == order.company_id)
            taxes = order.fiscal_position_id.map_tax(taxes).ids if taxes else None
        vals = {
            'product_id': product.id or False, 'name': f'{row.code} {row.description}'.strip(),
            'quantity': row.qty_invoice, 'price_unit': 0.0 if row.free else row.price_invoice,
            'discount': 0.0 if row.free else row.discount_invoice,
        }
        if product.uom_id:
            vals['product_uom_id'] = product.uom_id.id
        if taxes is not None:
            vals['tax_ids'] = [(6, 0, taxes)]
        lines.append(vals)
    main_tax = taxes_used.most_common(1)[0][0] if taxes_used else ()
    for row_vals in lines:
        if 'tax_ids' not in row_vals:
            row_vals['tax_ids'] = [(6, 0, list(main_tax))]
    if check.financial_discount:
        lines.append({'name': f'Sconto finanziario {check.financial_discount_pct:g}%', 'quantity': 1,
                      'price_unit': -check.financial_discount, 'tax_ids': [(6, 0, list(main_tax))]})
    if check.transport_cost:
        lines.append({'name': 'Spese di trasporto', 'quantity': 1, 'price_unit': check.transport_cost,
                      'tax_ids': [(6, 0, list(main_tax))]})
    if not lines:
        raise UserError('Nessuna riga da mettere in fattura.')
    Move = check.env['account.move'].with_context(default_move_type='in_invoice')
    if bill:
        if bill.state != 'draft':
            raise UserError(f'La fattura {bill.name} non è più in bozza: non si rifà da qui.')
        bill.write({'ref': check.invoice_ref, 'invoice_date': check.invoice_date,
                    'invoice_line_ids': [(5, 0, 0)] + [(0, 0, v) for v in lines]})
        return bill
    vals = order._prepare_invoice()
    vals.update(ref=check.invoice_ref, invoice_date=check.invoice_date,
                invoice_line_ids=[(0, 0, v) for v in lines])
    return Move.create(vals)
