from odoo import api, models

# Ordini da ricalcolare nelle statistiche (2026-12-31, vedi ke.sale.stats.queue) per i dati Amazon che entrano
# nelle righe: marketplace dell'ordine e SKU della riga (commissione), resi registrati, stime commissioni.

_LISTING_FIELDS = {'fee_total', 'fee_date', 'fee_error', 'product_id', 'sku', 'marketplace_id', 'status'}


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    @api.model
    def _ke_stats_fields(self):
        return super()._ke_stats_fields() | {'x_amazon_marketplace_id'}


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    @api.model
    def _ke_stats_fields(self):
        return super()._ke_stats_fields() | {'x_amazon_sku'}

    def init(self):
        super().init()
        # Ricerca per SKU quando cambia la stima di un annuncio (AmazonListing._ke_mark_orders): senza indice
        # ogni stima leggerebbe tutte le righe d'ordine.
        self.env.cr.execute('CREATE INDEX IF NOT EXISTS ke_sale_order_line_amazon_sku_idx '
                            'ON sale_order_line (x_amazon_sku) WHERE x_amazon_sku IS NOT NULL')


class AmazonReturn(models.Model):
    _inherit = 'ke.amazon.return'

    def _ke_mark_orders(self):
        self.env['ke.sale.stats.queue']._ke_mark(self.sale_line_id.order_id.ids + self.order_id.ids)

    @api.model_create_multi
    def create(self, vals_list):
        returns = super().create(vals_list)
        returns._ke_mark_orders()
        return returns

    def write(self, vals):
        if {'sale_line_id', 'order_id', 'quantity'} & set(vals):
            self._ke_mark_orders()
            result = super().write(vals)
            self._ke_mark_orders()
            return result
        return super().write(vals)

    def unlink(self):
        self._ke_mark_orders()
        return super().unlink()


class AmazonListing(models.Model):
    _inherit = 'ke.amazon.listing'

    def _ke_mark_orders(self):
        """Ordini del marketplace dell'annuncio con righe della sua variante o del suo SKU."""
        if not self.ids:
            return
        self.flush_model(['product_id', 'sku', 'marketplace_id'])
        self.env['ke.sale.stats.queue']._ke_mark_sql("""
            SELECT so.id FROM ke_amazon_listing l
              JOIN sale_order so ON so.x_amazon_marketplace_id = l.marketplace_id
              JOIN sale_order_line sol ON sol.order_id = so.id AND sol.product_id = l.product_id
             WHERE l.id = ANY(%(ids)s)
            UNION
            SELECT so.id FROM ke_amazon_listing l
              JOIN sale_order_line sol ON sol.x_amazon_sku = l.sku
              JOIN sale_order so ON so.id = sol.order_id AND so.x_amazon_marketplace_id = l.marketplace_id
             WHERE l.id = ANY(%(ids)s)
        """, {'ids': self.ids})

    @api.model_create_multi
    def create(self, vals_list):
        listings = super().create(vals_list)
        listings.filtered(lambda l: l.fee_date)._ke_mark_orders()
        return listings

    def write(self, vals):
        if _LISTING_FIELDS & set(vals):
            moved = {'product_id', 'sku', 'marketplace_id'} & set(vals)
            if moved:
                self._ke_mark_orders()  # anche gli ordini che l'annuncio lascia
            result = super().write(vals)
            self._ke_mark_orders()
            return result
        return super().write(vals)

    def unlink(self):
        self._ke_mark_orders()
        return super().unlink()
