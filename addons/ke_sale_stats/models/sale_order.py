from odoo import api, models

# Campi che cambiano le statistiche di un ordine o di una riga (2026-12-31): toccarne uno mette l'ordine in coda
# (ke.sale.stats.queue). I moduli ponte aggiungono i loro (es. marketplace e SKU Amazon). I campi calcolati
# salvati che cambiano senza write (imponibile, tasso) seguono questi; il resto lo sistema il ricalcolo serale.
ORDER_FIELDS = {'state', 'date_order', 'team_id', 'company_id', 'currency_id', 'currency_rate', 'pricelist_id'}
LINE_FIELDS = {'order_id', 'product_id', 'product_uom_qty', 'product_uom_id', 'price_unit', 'discount', 'tax_ids',
               'price_subtotal', 'purchase_price', 'display_type'}


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    @api.model
    def _ke_stats_fields(self):
        return set(ORDER_FIELDS)

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        self.env['ke.sale.stats.queue']._ke_mark(orders.ids)
        return orders

    def write(self, vals):
        if self._ke_stats_fields() & set(vals):
            self.env['ke.sale.stats.queue']._ke_mark(self.ids)
        return super().write(vals)


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    @api.model
    def _ke_stats_fields(self):
        return set(LINE_FIELDS)

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        self.env['ke.sale.stats.queue']._ke_mark(lines.order_id.ids)
        return lines

    def write(self, vals):
        if self._ke_stats_fields() & set(vals):
            ids = self.order_id.ids
            if vals.get('order_id'):
                ids.append(vals['order_id'])
            self.env['ke.sale.stats.queue']._ke_mark(ids)
        return super().write(vals)
