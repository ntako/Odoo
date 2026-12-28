"""
"Stampa etichetta EAN" (2026-12-28): dalla scheda del prodotto, per rimettere l'etichetta a un pezzo o a una
confezione arrivati con il codice rovinato. Si sceglie la variante, cosa stampare (il pezzo o una confezione con
il suo EAN) e quante copie; esce il PDF 40x30 da stampare sulla Zebra, come le etichette FNSKU.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError

from ..services import ean_label as svc

MAX_COPIES = 500


class StockEanLabel(models.TransientModel):
    _name = 'ke.stock.ean.label'
    _description = 'Stampa etichetta EAN'

    product_tmpl_id = fields.Many2one('product.template', 'Prodotto', readonly=True)
    product_id = fields.Many2one('product.product', 'Variante', required=True,
                                 domain="[('product_tmpl_id', '=', product_tmpl_id)]")
    variant_count = fields.Integer(related='product_tmpl_id.product_variant_count')
    copies = fields.Integer('Copie', default=1, required=True)
    preview = fields.Html('Anteprima', compute='_compute_preview', sanitize=False)
    warning = fields.Char(compute='_compute_preview')

    pack_id = fields.Many2one('product.uom', 'Confezione', domain="[('product_id', '=', product_id), ('barcode', '!=', False)]",
                              help='Una confezione del prodotto con il suo EAN (scatola, cartone). Vuoto: il pezzo.')
    pack_count = fields.Integer(compute='_compute_pack_count')

    @api.depends('product_id')
    def _compute_pack_count(self):
        for rec in self:
            rec.pack_count = len(rec.product_id.product_uom_ids.filtered('barcode'))

    @api.onchange('product_id')
    def _onchange_product_id(self):
        if self.pack_id.product_id != self.product_id:
            self.pack_id = False

    def _code(self):
        return (self.pack_id.barcode if self.pack_id else self.product_id.barcode or '').strip()

    def _problem(self):
        """Perché non si può stampare, o False."""
        if not self.product_id:
            return 'Scegli la variante.'
        code = self._code()
        if not code:
            return (f'{self.product_id.display_name} non ha un EAN: aggiungilo nella scheda del prodotto (o leggilo '
                    'in "Arrivo merce") e poi stampa l\'etichetta.')
        if not svc.symbology(code):
            return f'L\'EAN {code} ha la cifra di controllo sbagliata: il lettore non lo riconoscerebbe. Correggilo prima.'
        return False

    @api.depends('product_id', 'pack_id')
    def _compute_preview(self):
        for rec in self:
            rec.warning = rec._problem()
            if rec.warning:
                rec.preview = False
                continue
            values = svc.label_values(rec.product_id, rec._code(), rec.pack_id.uom_id)
            rec.preview = self.env['ir.qweb']._render('ke_stock_lookup.ean_label_body', {'label': values})

    def _labels(self):
        self.ensure_one()
        problem = self._problem()
        if problem:
            raise UserError(problem)
        if not 1 <= self.copies <= MAX_COPIES:
            raise UserError(f'Copie da 1 a {MAX_COPIES}.')
        return [svc.label_values(self.product_id, self._code(), self.pack_id.uom_id)] * self.copies

    @api.model
    def _open(self, template, product=None):
        """Finestra di stampa per il prodotto (la variante, se una sola o scelta)."""
        wizard = self.create({'product_tmpl_id': template.id,
                              'product_id': (product or template.product_variant_ids[:1]).id})
        return {'type': 'ir.actions.act_window', 'name': 'Stampa etichetta EAN', 'res_model': self._name,
                'res_id': wizard.id, 'view_mode': 'form', 'views': [(False, 'form')], 'target': 'new'}

    def action_print(self):
        self._labels()
        return self.env.ref('ke_stock_lookup.action_report_ean_label').report_action(self, config=False)
