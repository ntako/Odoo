"""
Controllo fattura ↔ ordine d'acquisto (2026-12-28): ogni riga della fattura abbinata al prodotto e alle righe
dell'ordine, con l'esito; poi le righe dell'ordine che la fattura non nomina (arrivate ma non fatturate, o ancora
da arrivare).

Abbinamento: EAN → codice (prefisso del formato + codice senza il suffisso: "24218XX" → TUB-24218) → codice del
fornitore nella scheda Acquisti. Prima tra i prodotti dell'ordine, poi tra tutti.

"Arrivati" per una riga dell'ordine = ricevuti − già fatturati su altre fatture (la bozza di questo controllo non
conta, così si può rifare).
"""
from collections import defaultdict

from odoo.tools import float_compare, float_round

# Ordine degli esiti nell'elenco: prima quello che va guardato.
STATUSES = [
    ('unknown', 'Prodotto non trovato'),
    ('missing', 'Fatturati, non arrivati'),
    ('extra', 'Arrivati, non fatturati'),
    ('not_ordered', 'Non ordinato'),
    ('price', 'Prezzo o sconto diverso'),
    ('free', 'Omaggio'),
    ('pending', 'Da arrivare'),
    ('ok', 'Ok'),
]
PRIORITY = {key: i for i, (key, _label) in enumerate(STATUSES)}


def code_key(code, suffix=''):
    code = (code or '').strip().upper()
    suffix = (suffix or '').upper()
    return code[:-len(suffix)] if suffix and code.endswith(suffix) and len(code) > len(suffix) else code


def odoo_key(code, prefix, suffix):
    """Codice di Odoo → codice del fornitore: "TUB-24851xx" → "24851"."""
    code = (code or '').strip().upper()
    prefix = (prefix or '').upper()
    if prefix and code.startswith(prefix):
        code = code[len(prefix):]
    return code_key(code, suffix)


def ean_variants(ean):
    ean = (ean or '').strip()
    if not ean.isdigit():
        return [ean] if ean else []
    return list({ean, ean.lstrip('0'), ean.zfill(13), ean.zfill(14)} - {''})


class Matcher:
    def __init__(self, env, order, prefix, suffix):
        self.env, self.order, self.prefix, self.suffix = env, order, prefix, suffix
        self.lines = order.order_line.filtered(lambda l: l.product_id and not l.display_type)
        self.products = self.lines.product_id
        self.by_ean, self.by_code = {}, {}
        for product in self.products:
            if product.barcode:
                for ean in ean_variants(product.barcode):
                    self.by_ean.setdefault(ean, product)
            self.by_code.setdefault(odoo_key(product.default_code, prefix, suffix), product)
            for seller in product.seller_ids.filtered(lambda s: s.partner_id.commercial_partner_id
                                                       == order.partner_id.commercial_partner_id and s.product_code):
                self.by_code.setdefault(code_key(seller.product_code, suffix), product)
        self.by_code.pop('', None)

    def product(self, row):
        """(prodotto, come è stato trovato)."""
        Product = self.env['product.product']
        for ean in ean_variants(row.ean):
            if ean in self.by_ean:
                return self.by_ean[ean], 'EAN'
        key = code_key(row.code, self.suffix)
        if key in self.by_code:
            return self.by_code[key], 'codice'
        if row.ean:
            found = Product.search([('barcode', 'in', ean_variants(row.ean))], limit=1)
            if found:
                return found, 'EAN'
        if key:
            codes = [self.prefix + key, self.prefix + key + self.suffix] if self.prefix else [key]
            found = Product.search(['|'] * (len(codes) - 1) + [('default_code', '=ilike', c) for c in codes], limit=1)
            if found:
                return found, 'codice'
            seller = self.env['product.supplierinfo'].search([
                ('partner_id', 'child_of', self.order.partner_id.commercial_partner_id.id),
                ('product_code', '=ilike', row.code)], limit=1)
            found = seller.product_id or seller.product_tmpl_id.product_variant_ids[:1]
            if found:
                return found, 'codice fornitore'
        return Product, ''


def billed_elsewhere(line, bill):
    """Quantità della riga d'ordine già su fatture (non annullate) diverse dalla bozza di questo controllo."""
    total = 0.0
    for inv_line in line.invoice_lines:
        move = inv_line.move_id
        if move == bill or move.state == 'cancel':
            continue
        qty = inv_line.product_uom_id._compute_quantity(inv_line.quantity, line.product_uom_id)
        total += -qty if move.move_type == 'in_refund' else qty
    return total


def arrived(line, bill):
    return line.qty_received - billed_elsewhere(line, bill)


def allocate(lines, qty, bill):
    """
    Pezzi fatturati distribuiti sulle righe dell'ordine dello stesso prodotto: prima dove sono arrivati e non
    ancora fatturati; quello che avanza sull'ultima. [(riga, pezzi)].
    """
    out, left = [], qty
    for line in lines:
        if left <= 0:
            break
        take = min(left, max(arrived(line, bill), 0.0))
        if take > 0:
            out.append([line, take])
            left -= take
    if left > 0 and lines:
        if out and out[-1][0] == lines[-1]:
            out[-1][1] += left
        else:
            out.append([lines[-1], left])
    return [(line, q) for line, q in out]


def line_amount(qty, price, pct, digits=2):
    return float_round(qty * price * (1 - pct / 100), precision_digits=digits)


def build(env, check, rows):
    """Valori delle righe del controllo (one2many, comandi di creazione)."""
    matcher = Matcher(env, check.purchase_id, check.code_prefix or '', check.code_suffix or '')
    bill = check.bill_id
    used = env['purchase.order.line']
    out = []
    for row in rows:
        product, how = matcher.product(row)
        pol = matcher.lines.filtered(lambda l: l.product_id == product) if product else used.browse()
        used |= pol
        vals = {
            'sequence': row.sequence, 'kind': 'invoice', 'code': row.code, 'description': row.description,
            'ean': row.ean, 'product_id': product.id, 'match': how, 'purchase_line_ids': [(6, 0, pol.ids)],
            'qty_invoice': row.qty, 'price_invoice': row.price, 'discount_text': row.discount_text,
            'discount_invoice': 0.0 if row.free else row.discount, 'amount_invoice': row.amount, 'free': row.free,
        }
        notes = []
        if pol:
            first = pol[0]
            vals.update(qty_ordered=sum(pol.mapped('product_qty')), qty_arrived=sum(arrived(l, bill) for l in pol),
                        price_order=first.price_unit, discount_order=first.discount)
        status = _invoice_status(row, product, pol, vals, notes)
        still = sum(max(l.product_qty - l.qty_received, 0.0) for l in pol)
        if still > 0:
            notes.append(f'{still:g} ordinati ancora da arrivare')
        expected = 0.0 if row.free else line_amount(row.qty, row.price, row.discount)
        if float_compare(expected, row.amount, precision_digits=2):
            notes.append(f'importo nel file {row.amount:.2f}, calcolato {expected:.2f}')
        vals.update(status=status, note='; '.join(notes))
        out.append(vals)
    seq = len(rows)
    for product, pol in _group(matcher.lines - used):
        got = sum(arrived(l, bill) for l in pol)
        ordered = sum(pol.mapped('product_qty'))
        still = sum(max(l.product_qty - l.qty_received, 0.0) for l in pol)
        if got <= 0 and still <= 0:
            continue      # già tutto fatturato, o riga a zero: niente da dire
        seq += 1
        first = pol[0]
        status = 'extra' if got > 0 else 'pending'
        note = (f'{got:g} arrivati e non fatturati' if got > 0 else '') + \
               ('; ' if got > 0 and still > 0 else '') + (f'{still:g} ancora da arrivare' if still > 0 else '')
        out.append({
            'sequence': seq, 'kind': 'order', 'code': first.product_id.default_code or '',
            'description': first.product_id.display_name, 'ean': first.product_id.barcode or '',
            'product_id': product.id, 'purchase_line_ids': [(6, 0, pol.ids)], 'qty_ordered': ordered,
            'qty_arrived': got, 'price_order': first.price_unit, 'discount_order': first.discount,
            'status': status, 'note': note})
    return out


def _group(lines):
    groups = defaultdict(lambda: lines.browse())
    for line in lines:
        groups[line.product_id] |= line
    return list(groups.items())


def _invoice_status(row, product, pol, vals, notes):
    if row.free:
        # Omaggio: in fattura a 0 e senza IVA anche se il prodotto non è in Odoo (Pile Flash della 8317).
        if not product:
            notes.append('omaggio, prodotto non in Odoo: entra in fattura come testo, a 0')
        elif not pol:
            notes.append('omaggio, non nell\'ordine: entra in fattura a 0, senza IVA')
        return 'free'
    if not product:
        notes.append('nessun prodotto in Odoo con questo EAN o codice')
        return 'unknown'
    if not pol:
        notes.append('il prodotto c\'è, ma non in questo ordine')
        return 'not_ordered'
    got = vals['qty_arrived']
    status = 'ok'
    if float_compare(row.qty, got, precision_digits=3) > 0:
        notes.append(f'fatturati {row.qty:g}, arrivati {got:g}: ne mancano {row.qty - got:g}')
        status = 'missing'
    elif float_compare(row.qty, got, precision_digits=3) < 0:
        notes.append(f'fatturati {row.qty:g}, arrivati {got:g}: {got - row.qty:g} in più non fatturati')
        status = 'extra'
    if float_compare(row.price, vals['price_order'], precision_digits=4) or \
            float_compare(row.discount, vals['discount_order'], precision_digits=2):
        notes.append(f'fattura {row.price:g} sconto {row.discount_text or 0} ({row.discount:g}%), '
                     f'ordine {vals["price_order"]:g} sconto {vals["discount_order"]:g}%')
        if status == 'ok':
            status = 'price'
    return status
