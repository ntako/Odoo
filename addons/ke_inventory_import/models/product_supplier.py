"""
Listino fornitori nella scheda della variante (2026-12-01).

Odoo nella scheda di una variante mostra l'elenco dei fornitori di TUTTO il prodotto (variant_seller_ids del
template): Namaka Ocean, 48 varianti → 48 righe Magiapesca su ogni variante, senza dire di quale variante sono.
Qui: le righe di questa variante (modificabili, le nuove nascono già sulla variante) e, a parte, quelle senza
variante, che valgono per tutte.
"""
from odoo import api, fields, models


class ProductProduct(models.Model):
    _inherit = 'product.product'

    ke_seller_ids = fields.One2many('product.supplierinfo', 'product_id', string='Fornitori di questa variante')
    ke_common_seller_ids = fields.Many2many(
        'product.supplierinfo', string='Fornitori per tutte le varianti', compute='_compute_ke_common_seller_ids')

    @api.depends('product_tmpl_id')
    def _compute_ke_common_seller_ids(self):
        Info = self.env['product.supplierinfo']
        for variant in self:
            variant.ke_common_seller_ids = Info.search([
                ('product_tmpl_id', '=', variant.product_tmpl_id.id), ('product_id', '=', False)]) \
                if variant.product_tmpl_id else Info
