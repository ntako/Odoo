from odoo import api, models

from ..services.stock_lookup import find_products


class ProductProduct(models.Model):
    _inherit = 'product.product'

    @api.model
    def name_search(self, name='', domain=None, operator='ilike', limit=100):
        """
        Nella schermata "Cerca merce" (contesto ke_stock_lookup) un codice letto con la fotocamera o scritto
        trova prima la variante con quel codice esatto (EAN, codici, SKU Amazon…); se no la ricerca normale.
        """
        if self.env.context.get('ke_stock_lookup') and name:
            products = find_products(self.env, name)
            if products:
                return [(p.id, p.display_name) for p in products[:limit]]
        return super().name_search(name=name, domain=domain, operator=operator, limit=limit)
