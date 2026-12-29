from odoo import api, models


class SaleChannel(models.Model):
    _inherit = 'ke.sale.channel'

    @api.model
    def _ke_assign(self):
        """
        Prima della regola sul nome: i team dei marketplace Amazon senza canale vanno nel canale Amazon, e
        l'ubicazione "In transito verso Amazon" diventa merce in viaggio. Poi la regola generale (nome,
        magazzini di vendita mancanti).
        """
        amazon = self.search([('code', '=', 'amazon')], limit=1)
        if amazon:
            teams = self.env['ke.amazon.marketplace'].with_context(active_test=False).search([]).team_id
            teams.filtered(lambda t: not t.ke_channel_id).ke_channel_id = amazon
        transit_id = int(self.env['ir.config_parameter'].sudo().get_param('ke_amazon_sync.transit_location_id', 0) or 0)
        transit = self.env['stock.location'].browse(transit_id).exists() if transit_id else False
        if transit and not transit.ke_stats_transit:
            transit.ke_stats_transit = True
        return super()._ke_assign()

    def _ke_default_warehouses(self):
        """Amazon vende dai magazzini FBA dei marketplace attivi e dal magazzino FBM dell'azienda."""
        if self.code == 'amazon':
            marketplaces = self.env['ke.amazon.marketplace'].search([])
            warehouses = self.env['stock.warehouse'].browse(
                [m.get_fba_warehouse().id for m in marketplaces if m.get_fba_warehouse()])
            return warehouses | self.env.company.amazon_fbm_warehouse_id
        return super()._ke_default_warehouses()
