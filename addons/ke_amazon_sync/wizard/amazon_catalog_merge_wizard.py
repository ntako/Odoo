"""
Doppioni di catalogo (2026-12-19): prodotti creati da un import Amazon che esistono già come variante di una
famiglia del catalogo fornitore (stesso codice senza "+", o stesso EAN). L'elenco si controlla prima di
unire; la logica è in services/catalog_merge.py.
"""
from markupsafe import Markup

from odoo import api, fields, models

from ..services.catalog_merge import CatalogVariantIndex, amazon_ids, merge_blocker, merge_into_catalog


class AmazonCatalogMergeLine(models.TransientModel):
    _name = 'ke.amazon.catalog.merge.line'
    _description = 'Doppione da unire alla variante di catalogo'
    _order = 'note, sku'

    wizard_id = fields.Many2one('ke.amazon.catalog.merge', required=True, ondelete='cascade')
    selected = fields.Boolean('Unisci')
    sku = fields.Char('SKU Amazon', readonly=True)
    asin = fields.Char('ASIN', readonly=True)
    double_id = fields.Many2one('product.product', string='Doppione (si archivia)', readonly=True)
    target_id = fields.Many2one('product.product', string='Variante di catalogo (resta)', readonly=True)
    qty = fields.Float('Giacenza', readonly=True)
    listing_count = fields.Integer('Inserzioni', readonly=True)
    note = fields.Char('Da guardare', readonly=True)


class AmazonCatalogMerge(models.TransientModel):
    _name = 'ke.amazon.catalog.merge'
    _description = 'Doppioni di catalogo creati dagli import Amazon'

    created_from = fields.Datetime('Creati dal', required=True, default=lambda self: self._default_created_from())
    line_ids = fields.One2many('ke.amazon.catalog.merge.line', 'wizard_id', string='Doppioni')
    line_count = fields.Integer('Trovati', compute='_compute_counts')
    selected_count = fields.Integer('Selezionati', compute='_compute_counts')
    result = fields.Html('Esito', readonly=True)
    done = fields.Boolean()

    @api.model
    def _default_created_from(self):
        log = self.env['ke.amazon.sync.log'].search(
            [('sync_type', '=', 'full_import')], order='start_date desc', limit=1)
        return log.start_date or fields.Datetime.now()

    @api.depends('line_ids.selected')
    def _compute_counts(self):
        for wizard in self:
            wizard.line_count = len(wizard.line_ids)
            wizard.selected_count = len(wizard.line_ids.filtered('selected'))

    @api.model
    def _candidates(self, created_from):
        """Valori delle righe: un doppione e la sua variante di catalogo, con il motivo se è un caso dubbio."""
        Listing = self.env['ke.amazon.listing'].sudo()
        index = CatalogVariantIndex(self.env)
        products = self.env['product.product'].search([('create_date', '>=', created_from)], order='id')
        found, used = [], {}
        for product in products:
            sku, asin = amazon_ids(product)
            if not sku:
                continue
            target, note = index.find(sku, product.barcode)
            if not target:
                # "X." è un altro ASIN di "X" (decisione del 2026-11-11): solo proposto, mai preselezionato.
                target, _doubt = index.find(sku.rstrip('+').rstrip('.-'))
                note = 'SKU con "." o "-": forse un altro articolo' if target else note
            if not target or target.product_tmpl_id == product.product_tmpl_id:
                continue
            note = merge_blocker(product, target) or note
            if target.id in used:
                note = note or f'stessa variante di {used[target.id]}'
            used.setdefault(target.id, sku)
            found.append({
                'sku': sku, 'asin': asin, 'double_id': product.id, 'target_id': target.id,
                'qty': sum(self.env['stock.quant'].sudo().search([
                    ('product_id', '=', product.id), ('location_id.usage', 'in', ('internal', 'transit')),
                ]).mapped('quantity')),
                'listing_count': Listing.search_count([('product_id', '=', product.id)]),
                'note': note or False, 'selected': not note,
            })
        return found

    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'name': 'Doppioni di catalogo', 'res_model': self._name,
                'res_id': self.id, 'view_mode': 'form', 'target': 'new'}

    def action_search(self):
        self.ensure_one()
        self.line_ids.unlink()
        self.write({'line_ids': [(0, 0, vals) for vals in self._candidates(self.created_from)],
                    'result': False, 'done': False})
        return self._reopen()

    def action_merge(self):
        self.ensure_one()
        merged, failed = [], []
        totals = {'listings': 0, 'qty': 0.0, 'order_lines': 0, 'kept_lines': 0}
        for line in self.line_ids.filtered('selected'):
            try:
                with self.env.cr.savepoint():
                    res = merge_into_catalog(line.double_id, line.target_id)
            except Exception as exc:   # un caso non ferma gli altri: resta com'era, nell'esito
                self.env.invalidate_all()
                failed.append((line.sku, str(exc)))
                continue
            merged.append(line.sku)
            for key in totals:
                totals[key] += res[key]
        parts = [Markup('<p>Doppioni uniti e archiviati: <b>{}</b>. Inserzioni spostate: <b>{}</b>. Giacenza '
                        'spostata: <b>{}</b>. Righe ordine spostate: <b>{}</b>.</p>').format(
            len(merged), totals['listings'], f"{totals['qty']:g}", totals['order_lines'])]
        if totals['kept_lines']:
            parts.append(Markup('<p>Righe ordine rimaste sul doppione (consegnate, fatturate o annullate): '
                                '<b>{}</b>.</p>').format(totals['kept_lines']))
        if failed:
            parts.append(Markup('<p>Non uniti:</p><ul>{}</ul>').format(
                Markup('').join(Markup('<li>{}: {}</li>').format(sku, why) for sku, why in failed)))
        self.write({'result': Markup('').join(parts), 'done': True})
        return self._reopen()
