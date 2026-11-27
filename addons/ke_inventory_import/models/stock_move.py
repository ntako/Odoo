"""
Prima valorizzazione al primo acquisto (2026-11-27).

Con il costo medio, un prodotto con giacenza ma costo 0 (751 in produzione al passaggio: pezzi a Cavallino dal
file del magazzino senza prezzo, pezzi FBA da Amazon) annacquerebbe la media al primo ricevimento: 5 pz a 0 +
10 pz a 8 € = 5,33 €. Prima di completare un ricevimento dal fornitore, a quei prodotti diamo il prezzo
dell'acquisto (netto dello sconto della riga d'ordine): la giacenza che c'era vale quel prezzo e la media parte
da lì (8 €). È una rivalutazione da 0 al prezzo, datata prima del ricevimento: un costo di sbarco aggiunto
dopo al ricevimento si somma come sempre.
"""
from datetime import timedelta

from odoo import fields, models


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _action_done(self, cancel_backorder=False):
        self._ke_value_zero_cost_stock()
        return super()._action_done(cancel_backorder=cancel_backorder)

    def _ke_value_zero_cost_stock(self):
        if 'cost_method' not in self.env['product.product']._fields:
            return
        prices = {}
        for move in self:
            product = move.product_id.with_company(move.company_id)
            if (product.id in prices or move.location_id.usage != 'supplier'
                    or move.location_dest_id.usage != 'internal' or product.cost_method != 'average'
                    or product.standard_price or product.qty_available <= 0):
                continue
            line = move.purchase_line_id if 'purchase_line_id' in move._fields else None
            price = line._get_stock_move_price_unit() if line else move.price_unit
            if price and price > 0:
                prices[product.id] = (product, price)
        # Un secondo prima del ricevimento: alla stessa data (i campi data sono al secondo) il ricalcolo della media
        # dopo un costo di sbarco metterebbe la rivalutazione dopo il ricevimento e ne cancellerebbe il trasporto.
        before = fields.Datetime.now() - timedelta(seconds=1)
        for product, price in prices.values():
            product.with_context(ke_cost_source='purchase', valuation_date=before).standard_price = price
