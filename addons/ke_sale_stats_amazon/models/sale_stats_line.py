from odoo import api, models


class SaleStatsLine(models.Model):
    _inherit = 'ke.sale.stats.line'

    @api.model
    def _ke_fee_sql(self):
        """
        Commissione stimata Amazon della riga: fee_total dell'annuncio con lo stesso SKU sul marketplace
        dell'ordine, altrimenti di un altro annuncio della stessa variante sullo stesso marketplace (lo SKU
        con o senza "+"), × pezzi, dalla valuta del marketplace (quella dell'ordine) a quella dell'azienda.
        Stima valida come nell'Analisi prezzi: calcolata (fee_date) e senza errore. Righe non Amazon: NULL.
        """
        valid = "l.fee_date IS NOT NULL AND COALESCE(l.fee_error, '') = '' AND l.fee_total > 0"
        return f"""
            CASE WHEN so.x_amazon_marketplace_id IS NULL THEN NULL ELSE
                COALESCE(
                    (SELECT l.fee_total FROM ke_amazon_listing l
                      WHERE l.marketplace_id = so.x_amazon_marketplace_id AND l.sku = sol.x_amazon_sku AND {valid}
                      LIMIT 1),
                    (SELECT l.fee_total FROM ke_amazon_listing l
                      WHERE l.marketplace_id = so.x_amazon_marketplace_id AND l.product_id = sol.product_id
                        AND {valid}
                      ORDER BY l.status = 'active' DESC, l.fee_date DESC LIMIT 1)
                )::numeric * sol.product_uom_qty / COALESCE(NULLIF(so.currency_rate, 0), 1)
            END
        """

    @api.model
    def _ke_returned_sql(self):
        return "(SELECT SUM(r.quantity) FROM ke_amazon_return r WHERE r.sale_line_id = sol.id)"
