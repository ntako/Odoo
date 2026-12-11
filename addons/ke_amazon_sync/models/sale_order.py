from odoo import api, fields, models


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    x_amazon_order_id = fields.Char(
        'Amazon Order ID', index=True, copy=False, readonly=True,
        help='Identificatore univoco dell\'ordine su Amazon (es. 111-1234567-8901234).',
    )
    x_amazon_order_status = fields.Selection([
        ('Pending', 'In attesa'),
        ('Unshipped', 'Da spedire'),
        ('PartiallyShipped', 'Parzialmente spedito'),
        ('Shipped', 'Spedito'),
        ('Canceled', 'Annullato'),
        ('Unfulfillable', 'Non evadibile'),
        ('InvoiceUnconfirmed', 'Spedito (fattura da confermare)'),
    ], string='Stato Amazon', copy=False, readonly=True)
    x_amazon_fulfillment_channel = fields.Selection([
        ('AFN', 'FBA (Amazon Logistics)'),
        ('MFN', 'FBM (Merchant)'),
    ], string='Fulfillment Amazon', copy=False, readonly=True)
    x_amazon_marketplace_id = fields.Many2one(
        'ke.amazon.marketplace', string='Marketplace Amazon', copy=False, readonly=True,
        help='Marketplace da cui è stato importato questo ordine.',
    )
    x_amazon_purchase_date = fields.Datetime(
        'Data acquisto Amazon', copy=False, readonly=True,
    )
    x_amazon_sales_channel = fields.Char(
        'Canale vendita Amazon', copy=False, readonly=True,
    )
    x_amazon_has_return = fields.Boolean(
        'Ha resi Amazon', copy=False, readonly=True,
        help='Almeno un reso cliente è stato registrato per questo ordine (vedi note).',
    )
    x_amazon_cancel_warned = fields.Boolean(copy=False, readonly=True)
    x_amazon_invoiced_by_amazon = fields.Boolean(
        'Fatturato da Amazon', compute='_compute_invoiced_by_amazon', store=True,
        help='La fattura la emette Amazon (marketplace con "Fatture emesse da Amazon"): in Odoo l\'ordine '
             'è "Nulla da fatturare".')

    @api.depends('x_amazon_order_id', 'x_amazon_marketplace_id.invoices_by_amazon')
    def _compute_invoiced_by_amazon(self):
        for order in self:
            order.x_amazon_invoiced_by_amazon = bool(
                order.x_amazon_order_id and order.x_amazon_marketplace_id.invoices_by_amazon)

    # Un ordine Amazon una volta sola (2026-12-09): import ripetuti o contemporanei non lo duplicano.
    _amazon_order_uniq = models.UniqueIndex(
        "(x_amazon_order_id) WHERE x_amazon_order_id IS NOT NULL AND x_amazon_order_id != ''",
        'Ordine Amazon già importato.')


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    x_amazon_sku = fields.Char('Amazon SKU', copy=False, readonly=True)
    x_amazon_asin = fields.Char('Amazon ASIN', copy=False, readonly=True)
    x_amazon_order_item_id = fields.Char('Amazon Item ID', copy=False, readonly=True)

    @api.depends('order_id.x_amazon_invoiced_by_amazon')
    def _compute_qty_to_invoice(self):
        # Fatturato da Amazon: niente da fatturare in Odoo, lo stato diventa "Nulla da fatturare" (2026-12-11).
        super()._compute_qty_to_invoice()
        for line in self.filtered(lambda l: l.order_id.x_amazon_invoiced_by_amazon):
            line.qty_to_invoice = 0
