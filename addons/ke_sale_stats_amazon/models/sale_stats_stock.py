from odoo import api, models


class SaleStatsStock(models.Model):
    _inherit = 'ke.sale.stats.stock'

    @api.model
    def _ke_stock_source(self, warehouse):
        """La giacenza dei magazzini FBA arriva da Amazon (sync giacenze FBA), non da movimenti veri."""
        marketplaces = self.env['ke.amazon.marketplace'].with_context(active_test=False).search([])
        fba = {m.get_fba_warehouse().id for m in marketplaces} | {self.env.company.amazon_fba_warehouse_id.id}
        return 'external' if warehouse.id in fba else super()._ke_stock_source(warehouse)
