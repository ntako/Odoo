"""
Listino fornitori nella scheda della variante (2026-12-01).

Odoo nella scheda di una variante mostra l'elenco dei fornitori di TUTTO il prodotto (variant_seller_ids del
template): Namaka Ocean, 48 varianti → 48 righe Magiapesca su ogni variante, senza dire di quale variante sono.
Qui: le righe di questa variante (modificabili, le nuove nascono già sulla variante) e, a parte, quelle senza
variante, che valgono per tutte.
"""
from odoo import api, fields, models

from odoo.addons.ke_product_catalog.models.res_config_settings import param_on

PARAM_OWN_SELLERS = 'ke_inventory_import.variant_own_sellers'


class ProductProduct(models.Model):
    _inherit = 'product.product'

    ke_seller_ids = fields.One2many('product.supplierinfo', 'product_id', string='Fornitori di questa variante')
    ke_variant_own_sellers = fields.Boolean(compute='_compute_ke_variant_own_sellers')
    ke_common_seller_ids = fields.Many2many(
        'product.supplierinfo', string='Fornitori per tutte le varianti', compute='_compute_ke_common_seller_ids')

    @api.depends('product_tmpl_id')
    def _compute_ke_common_seller_ids(self):
        Info = self.env['product.supplierinfo']
        for variant in self:
            variant.ke_common_seller_ids = Info.search([
                ('product_tmpl_id', '=', variant.product_tmpl_id.id), ('product_id', '=', False)]) \
                if variant.product_tmpl_id else Info

    def _compute_ke_variant_own_sellers(self):
        own = param_on(self.env, PARAM_OWN_SELLERS)
        for variant in self:
            variant.ke_variant_own_sellers = own


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    ke_variant_own_sellers = fields.Boolean('Fornitori solo della variante', config_parameter=PARAM_OWN_SELLERS)
