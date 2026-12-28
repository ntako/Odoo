"""
"Controllo fattura fornitore" (2026-12-28): si carica il file della fattura, si confronta con l'ordine d'acquisto e
con quello che è arrivato, poi se ne fa la fattura in bozza. Un record per fattura: resta, si può rifare.
"""
import base64

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_round

from ..services import check as svc
from ..services import invoice_file
from ..services.bill import build_bill


class PurchaseInvoiceCheck(models.Model):
    _name = 'ke.purchase.check'
    _description = 'Controllo fattura fornitore'
    _inherit = ['mail.thread']
    _order = 'id desc'

    name = fields.Char('Controllo', compute='_compute_name', store=True)
    purchase_id = fields.Many2one('purchase.order', 'Ordine d\'acquisto', required=True, index=True,
                                  domain="[('state', 'in', ('purchase', 'done'))]", tracking=True)
    partner_id = fields.Many2one(related='purchase_id.partner_id', string='Fornitore', store=True)
    company_id = fields.Many2one(related='purchase_id.company_id', store=True)
    currency_id = fields.Many2one(related='purchase_id.currency_id')
    file_format = fields.Selection([(k, v['label']) for k, v in invoice_file.FORMATS.items()], 'Formato del file',
                                   required=True, default='tubertini_csv')
    file = fields.Binary('File della fattura', attachment=True)
    file_name = fields.Char('Nome del file')
    code_prefix = fields.Char('Prefisso codici in Odoo', default='TUB-',
                              help='Davanti al codice del fornitore nei codici di Odoo: "24218XX" → TUB-24218.')
    code_suffix = fields.Char('Suffisso nel file', default='XX',
                              help='In fondo al codice del file e non in Odoo (Tubertini: "XX").')
    invoice_ref = fields.Char('Numero fattura', tracking=True)
    invoice_date = fields.Date('Data fattura', tracking=True)
    state = fields.Selection([('draft', 'Da controllare'), ('checked', 'Controllata'), ('billed', 'Fattura in bozza')],
                             'Stato', default='draft', readonly=True, tracking=True)
    line_ids = fields.One2many('ke.purchase.check.line', 'check_id', 'Righe')

    # Piede della fattura: nel CSV non c'è, si copia dal PDF.
    amount_lines = fields.Monetary('Totale righe', compute='_compute_amounts', store=True,
                                   help='Somma degli importi delle righe del file ("Totale lordo" in fattura).')
    financial_discount_pct = fields.Float('Sconto finanziario %', default=5.0, digits=(5, 2))
    financial_discount = fields.Monetary(
        'Sconto finanziario', compute='_compute_financial_discount', store=True, readonly=False,
        help='Calcolato dalla percentuale; correggilo se in fattura è diverso.')
    transport_cost = fields.Monetary('Spese di trasporto')
    amount_untaxed_expected = fields.Monetary('Imponibile atteso', compute='_compute_amounts', store=True)
    document_untaxed = fields.Monetary(
        'Imponibile documento', tracking=True,
        help='Il "Totale imponibile" della fattura. Se la bozza differisce di pochi centesimi (arrotondamenti del '
             'fornitore), la riga dello sconto finanziario si corregge da sola.')
    document_total = fields.Monetary('Totale documento', tracking=True,
                                     help='Il "Totale documento" della fattura: la bozza deve dare lo stesso.')

    bill_id = fields.Many2one('account.move', 'Fattura in bozza', readonly=True, copy=False)
    bill_state = fields.Selection(related='bill_id.state', string='Stato fattura')
    bill_untaxed = fields.Monetary(related='bill_id.amount_untaxed', string='Imponibile in Odoo')
    bill_total = fields.Monetary(related='bill_id.amount_total', string='Totale in Odoo')
    total_difference = fields.Monetary('Differenza', compute='_compute_difference')

    summary = fields.Text('Esito', readonly=True)
    problem_count = fields.Integer('Da guardare', compute='_compute_counts')

    @api.depends('partner_id', 'invoice_ref', 'purchase_id')
    def _compute_name(self):
        for rec in self:
            ref = f'fattura {rec.invoice_ref}' if rec.invoice_ref else 'fattura'
            rec.name = f'{rec.partner_id.name or ""} {ref} — {rec.purchase_id.name or ""}'.strip()

    @api.depends('line_ids.amount_invoice', 'financial_discount', 'transport_cost')
    def _compute_amounts(self):
        for rec in self:
            rec.amount_lines = sum(rec.line_ids.mapped('amount_invoice'))
            rec.amount_untaxed_expected = rec.amount_lines - rec.financial_discount + rec.transport_cost

    @api.depends('amount_lines', 'financial_discount_pct')
    def _compute_financial_discount(self):
        for rec in self:
            rec.financial_discount = float_round(rec.amount_lines * rec.financial_discount_pct / 100,
                                                 precision_digits=2)

    @api.depends('bill_id.amount_total', 'document_total')
    def _compute_difference(self):
        for rec in self:
            rec.total_difference = rec.document_total - rec.bill_total if rec.bill_id and rec.document_total else 0

    @api.depends('line_ids.status')
    def _compute_counts(self):
        for rec in self:
            rec.problem_count = len(rec.line_ids.filtered(lambda l: l.status not in ('ok', 'free', 'pending')))

    @api.onchange('file_format')
    def _onchange_file_format(self):
        conf = invoice_file.FORMATS.get(self.file_format) or {}
        self.code_prefix = conf.get('prefix', '')
        self.code_suffix = conf.get('suffix', '')
        self.financial_discount_pct = conf.get('financial_discount', 0.0)

    @api.onchange('file_name')
    def _onchange_file_name(self):
        if self.file_name and not self.invoice_ref:
            self.invoice_ref = invoice_file.ref_from_filename(self.file_name)

    # ── Azioni ───────────────────────────────────────────────────────────────

    def action_check(self):
        """Legge il file e rifà il confronto (le righe di prima si sostituiscono)."""
        self.ensure_one()
        if not self.file:
            raise UserError('Carica il file della fattura.')
        if self.bill_id and self.bill_id.state != 'draft':
            raise UserError(f'La fattura {self.bill_id.name} è già registrata: il controllo non si rifà.')
        rows = invoice_file.parse(self.file_format, base64.b64decode(self.file))
        if not self.invoice_ref:
            self.invoice_ref = invoice_file.ref_from_filename(self.file_name)
        self.line_ids = [(5, 0, 0)] + [(0, 0, v) for v in svc.build(self.env, self, rows)]
        self.write({'state': 'billed' if self.bill_id else 'checked', 'summary': self._summary()})
        self.message_post(body=f'Controllo fatto: {self.summary}')
        return True

    def _summary(self):
        labels = dict(svc.STATUSES)
        counts = {}
        for line in self.line_ids:
            counts[line.status] = counts.get(line.status, 0) + 1
        parts = [f'{labels[k]}: {counts[k]}' for k, _l in svc.STATUSES if counts.get(k)]
        invoice = self.line_ids.filtered(lambda l: l.kind == 'invoice')
        return f'{len(invoice)} righe in fattura, {sum(invoice.mapped("qty_invoice")):g} pezzi. ' + ' · '.join(parts)

    def action_create_bill(self):
        """Fattura del fornitore in bozza (o la rifà, se è ancora in bozza)."""
        self.ensure_one()
        if self.state == 'draft':
            raise UserError('Prima fai il controllo.')
        if not self.invoice_ref or not self.invoice_date:
            raise UserError('Scrivi numero e data della fattura.')
        if not self.bill_id:
            dup = self.env['account.move'].search([
                ('move_type', '=', 'in_invoice'), ('state', '!=', 'cancel'), ('ref', '=', self.invoice_ref),
                ('partner_id.commercial_partner_id', '=', self.partner_id.commercial_partner_id.id)], limit=1)
            if dup:
                raise UserError(f'C\'è già la fattura {dup.name} del fornitore con numero {self.invoice_ref}.')
        self.bill_id = build_bill(self)
        self.state = 'billed'
        self._align_untaxed()
        diff = self.total_difference
        note = (f' Il totale non torna: documento {self.document_total:.2f}, Odoo {self.bill_total:.2f} '
                f'(differenza {diff:.2f}). Correggi lo sconto finanziario o il trasporto e rifai la bozza.'
                if self.document_total and abs(diff) >= 0.005 else '')
        self.message_post(body=f'Fattura in bozza {self.bill_id.display_name}: totale {self.bill_total:.2f}.{note}')
        return self.action_open_bill()

    def _align_untaxed(self):
        """
        Imponibile della bozza uguale a quello del documento: il fornitore arrotonda a modo suo (Tubertini 8317:
        righe 2.894,87, non arrotondate 2.894,80, "Netto merce" 2.750,07 = nessuno dei due meno lo sconto) e Odoo
        somma le righe prima di arrotondare. Fino a 1 € di differenza si corregge la riga dello sconto finanziario
        (o se ne aggiunge una di arrotondamento), e lo si scrive; oltre, niente: va guardato.
        """
        if not self.document_untaxed:
            return
        diff = float_round(self.bill_untaxed - self.document_untaxed, precision_digits=2)
        if not diff or abs(diff) > 1.0:
            return
        line = self.bill_id.invoice_line_ids.filtered(lambda l: l.name and l.name.startswith('Sconto finanziario'))[:1]
        if line:
            line.price_unit -= diff
            self.financial_discount = -line.price_unit
            what = f'sconto finanziario portato a {self.financial_discount:.2f}'
        else:
            taxes = self.bill_id.invoice_line_ids.filtered('purchase_line_id')[:1].tax_ids
            self.bill_id.write({'invoice_line_ids': [(0, 0, {
                'name': 'Arrotondamento del fornitore', 'quantity': 1, 'price_unit': -diff,
                'tax_ids': [(6, 0, taxes.ids)]})]})
            what = f'riga di arrotondamento di {-diff:.2f}'
        self.message_post(body=f'Imponibile allineato al documento ({self.document_untaxed:.2f}, in Odoo era '
                               f'{self.document_untaxed + diff:.2f}): {what}.')

    def action_open_bill(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'account.move', 'res_id': self.bill_id.id,
                'view_mode': 'form', 'views': [(False, 'form')], 'target': 'current'}


class PurchaseInvoiceCheckLine(models.Model):
    _name = 'ke.purchase.check.line'
    _description = 'Controllo fattura fornitore: riga'
    _order = 'priority, sequence, id'

    check_id = fields.Many2one('ke.purchase.check', required=True, ondelete='cascade', index=True)
    currency_id = fields.Many2one(related='check_id.currency_id')
    sequence = fields.Integer()
    kind = fields.Selection([('invoice', 'In fattura'), ('order', 'Solo nell\'ordine')], 'Da', readonly=True)
    status = fields.Selection(svc.STATUSES, 'Esito', readonly=True)
    priority = fields.Integer(compute='_compute_priority', store=True)
    note = fields.Char('Dettaglio', readonly=True)
    code = fields.Char('Codice', readonly=True)
    description = fields.Char('Descrizione', readonly=True)
    ean = fields.Char('EAN', readonly=True)
    product_id = fields.Many2one('product.product', 'Prodotto', readonly=True)
    match = fields.Char('Trovato per', readonly=True)
    purchase_line_ids = fields.Many2many('purchase.order.line', string='Righe dell\'ordine', readonly=True)
    qty_invoice = fields.Float('Fatturati', digits='Product Unit', readonly=True)
    qty_ordered = fields.Float('Ordinati', digits='Product Unit', readonly=True)
    qty_arrived = fields.Float('Arrivati', digits='Product Unit', readonly=True,
                               help='Ricevuti e non ancora su altre fatture.')
    price_invoice = fields.Float('Prezzo fattura', digits='Product Price', readonly=True)
    discount_text = fields.Char('Sconto fattura', readonly=True)
    discount_invoice = fields.Float('Sconto fattura %', digits=(5, 2), readonly=True)
    amount_invoice = fields.Monetary('Importo fattura', readonly=True)
    price_order = fields.Float('Prezzo ordine', digits='Product Price', readonly=True)
    discount_order = fields.Float('Sconto ordine %', digits=(5, 2), readonly=True)
    free = fields.Boolean('Omaggio', readonly=True)

    @api.depends('status')
    def _compute_priority(self):
        for line in self:
            line.priority = svc.PRIORITY.get(line.status, 99)


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    ke_check_ids = fields.One2many('ke.purchase.check', 'purchase_id', 'Controlli fattura')
    ke_check_count = fields.Integer(compute='_compute_ke_check_count')

    def _compute_ke_check_count(self):
        for order in self:
            order.ke_check_count = len(order.ke_check_ids)

    def action_ke_invoice_check(self):
        """"Controlla fattura" sull'ordine: un controllo nuovo per questo ordine (o l'elenco, se ce ne sono già)."""
        self.ensure_one()
        if self.ke_check_ids:
            return {'type': 'ir.actions.act_window', 'name': 'Controlli fattura', 'res_model': 'ke.purchase.check',
                    'view_mode': 'list,form', 'domain': [('purchase_id', '=', self.id)],
                    'context': {'default_purchase_id': self.id}}
        return {'type': 'ir.actions.act_window', 'name': 'Controllo fattura fornitore', 'res_model': 'ke.purchase.check',
                'view_mode': 'form', 'views': [(False, 'form')], 'context': {'default_purchase_id': self.id}}
