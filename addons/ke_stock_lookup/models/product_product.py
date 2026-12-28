from odoo import api, models

from ..services.stock_lookup import find_products


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    def action_ke_ean_label(self):
        """"Etichetta EAN" sulla scheda del prodotto (2026-12-28)."""
        self.ensure_one()
        return self.env['ke.stock.ean.label']._open(self)


class ProductProduct(models.Model):
    _inherit = 'product.product'

    def action_ke_ean_label(self):
        """"Etichetta EAN" sulla scheda della variante (2026-12-28)."""
        self.ensure_one()
        return self.env['ke.stock.ean.label']._open(self.product_tmpl_id, self)

    @api.model
    def name_search(self, name='', domain=None, operator='ilike', limit=100):
        """
        Nella schermata "Cerca merce" (contesto ke_stock_lookup) un codice letto con la fotocamera o scritto
        trova prima la variante con quel codice esatto (EAN, codici, SKU Amazon…); se no la ricerca normale.
        Con "Cerca per" EAN o SKU (contesto ke_stock_lookup_by) si cerca solo lì, mai nel nome (2026-12-18).
        """
        if self.env.context.get('ke_stock_lookup') and name:
            by = self.env.context.get('ke_stock_lookup_by') or 'all'
            products = find_products(self.env, name, by, limit or 100)
            if products or by != 'all':
                return [(p.id, p.display_name) for p in products[:limit]]
        return super().name_search(name=name, domain=domain, operator=operator, limit=limit)

    @api.depends('barcode')
    @api.depends_context('ke_stock_lookup', 'formatted_display_name')
    def _compute_display_name(self):
        """Nell'elenco dei risultati di "Cerca merce" anche l'EAN, per distinguere prodotti simili (2026-12-18)."""
        super()._compute_display_name()
        if self.env.context.get('ke_stock_lookup') and self.env.context.get('formatted_display_name'):
            for product in self.filtered('barcode'):
                product.display_name = f'{product.display_name}\t--EAN {product.barcode}--'
