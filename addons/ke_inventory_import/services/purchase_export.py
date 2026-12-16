"""
Export delle righe degli ordini a fornitore (richieste di preventivo e ordini
confermati) in Excel o CSV, da mandare al fornitore o controllare a parte
(2026-12-16, richiesta dell'utente).

Una riga per prodotto con codice interno, codice del fornitore, EAN e il
resto; le righe di sezione e le note si saltano. Più ordini insieme: stesso
file, colonna "Ordine".
"""
import csv
import io

import xlsxwriter

COLUMNS = [
    # (intestazione, chiave, tipo)
    ('Ordine', 'order', 'text'),
    ('Stato', 'state', 'text'),
    ('Fornitore', 'partner', 'text'),
    ('Codice', 'code', 'text'),
    ('Codice fornitore', 'supplier_code', 'text'),
    ('EAN', 'barcode', 'text'),
    ('Descrizione', 'name', 'text'),
    ('Quantità', 'qty', 'number'),
    ('UdM', 'uom', 'text'),
    ('Prezzo unitario', 'price_unit', 'money'),
    ('Sconto %', 'discount', 'number'),
    ('Prezzo netto', 'price_net', 'money'),
    ('Totale riga', 'subtotal', 'money'),
    ('Data prevista', 'date_planned', 'text'),
]


def _supplier_code(line):
    """Codice del prodotto presso il fornitore dell'ordine: riga del listino
    fornitore della variante, poi del modello, poi il codice fornitore della
    variante (ke_product_catalog)."""
    product = line.product_id
    partner = line.order_id.partner_id.commercial_partner_id
    sellers = product.seller_ids.filtered(
        lambda s: s.partner_id.commercial_partner_id == partner and s.product_code)
    own = sellers.filtered(lambda s: s.product_id == product) or sellers.filtered(lambda s: not s.product_id)
    if own:
        return own[0].product_code
    return getattr(product, 'ke_supplier_code', False) or ''


def order_rows(orders):
    """Righe dell'export come dizionari (vedi COLUMNS)."""
    state_labels = dict(orders._fields['state']._description_selection(orders.env))
    rows = []
    for order in orders:
        for line in order.order_line.filtered(lambda l: not l.display_type and l.product_id):
            product = line.product_id
            qty = line.product_qty
            rows.append({
                'order': order.name,
                'state': state_labels.get(order.state, order.state),
                'partner': order.partner_id.display_name,
                'code': product.default_code or '',
                'supplier_code': _supplier_code(line),
                'barcode': product.barcode or '',
                'name': product.with_context(display_default_code=False).display_name,
                'qty': qty,
                'uom': line.product_uom_id.name or '',
                'price_unit': line.price_unit,
                'discount': line.discount or 0.0,
                'price_net': round(line.price_subtotal / qty, 4) if qty else line.price_unit,
                'subtotal': line.price_subtotal,
                'date_planned': line.date_planned.strftime('%d/%m/%Y') if line.date_planned else '',
            })
    return rows


def to_xlsx(rows):
    """File Excel: codici ed EAN come testo (gli zeri iniziali e le cifre
    dell'EAN non si perdono), prezzi con due decimali, intestazione fissa."""
    buf = io.BytesIO()
    book = xlsxwriter.Workbook(buf, {'in_memory': True})
    sheet = book.add_worksheet('Righe ordine')
    bold = book.add_format({'bold': True, 'bg_color': '#EEEEEE', 'border': 1})
    text = book.add_format({'num_format': '@'})
    money = book.add_format({'num_format': '#,##0.00'})
    number = book.add_format({'num_format': '#,##0.##'})
    formats = {'text': text, 'money': money, 'number': number}
    widths = {'name': 60, 'partner': 25, 'barcode': 15, 'code': 18, 'supplier_code': 16}
    for col, (title, key, kind) in enumerate(COLUMNS):
        sheet.write(0, col, title, bold)
        sheet.set_column(col, col, widths.get(key, 12))
    for r, row in enumerate(rows, start=1):
        for col, (_title, key, kind) in enumerate(COLUMNS):
            value = row[key]
            if kind == 'text':
                sheet.write_string(r, col, str(value or ''), text)
            else:
                sheet.write_number(r, col, value or 0.0, formats[kind])
    sheet.freeze_panes(1, 0)
    sheet.autofilter(0, 0, max(len(rows), 1), len(COLUMNS) - 1)
    book.close()
    return buf.getvalue()


def to_csv(rows):
    """CSV per Excel italiano: separatore punto e virgola, virgola decimale,
    UTF-8 con BOM (accenti corretti all'apertura)."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=';', quoting=csv.QUOTE_MINIMAL)
    writer.writerow([title for title, _key, _kind in COLUMNS])
    for row in rows:
        out = []
        for _title, key, kind in COLUMNS:
            value = row[key]
            if kind == 'text':
                out.append(value or '')
            else:
                out.append(('%.2f' % (value or 0.0) if kind == 'money' else ('%g' % (value or 0.0))).replace('.', ','))
        writer.writerow(out)
    return ('﻿' + buf.getvalue()).encode('utf-8')


def file_name(orders, ext):
    """RdP P00001.xlsx, Ordine P00002.xlsx, Ordini fornitore.xlsx (più ordini)."""
    if len(orders) == 1:
        kind = 'Ordine' if orders.state in ('purchase', 'done') else 'RdP'
        return '%s %s.%s' % (kind, orders.name.replace('/', '-'), ext)
    return 'Ordini fornitore.%s' % ext
