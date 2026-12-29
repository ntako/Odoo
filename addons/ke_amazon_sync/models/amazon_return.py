from odoo import fields, models


class AmazonReturn(models.Model):
    """
    Reso cliente FBA (2026-12-29, statistiche di vendita): una riga del report
    GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA, con la quantità e la riga d'ordine
    Odoo, così i resi si contano per prodotto. Prima il reso era solo una nota
    sull'ordine e il flag "Ha resi Amazon", e rilanciare il report riscriveva la
    nota. La chiave (ordine, SKU, codice collo LPN, data) evita i doppioni: il
    report si può rilanciare, e con il pool FBA europeo lo stesso reso può
    arrivare dal report di più marketplace.
    Nessuna nota di credito: la parte contabile resta manuale.
    """
    _name = 'ke.amazon.return'
    _description = 'Reso Amazon'
    _order = 'return_date desc, id desc'
    _rec_name = 'amazon_order_id'

    key = fields.Char('Chiave', required=True, index=True, readonly=True)
    amazon_order_id = fields.Char('Ordine Amazon', required=True, index=True, readonly=True)
    order_id = fields.Many2one('sale.order', string='Ordine', index=True, readonly=True, ondelete='set null')
    sale_line_id = fields.Many2one('sale.order.line', string='Riga ordine', index=True, readonly=True,
                                   ondelete='set null')
    product_id = fields.Many2one('product.product', string='Prodotto', index=True, readonly=True,
                                 ondelete='set null')
    marketplace_id = fields.Many2one('ke.amazon.marketplace', string='Marketplace', readonly=True)
    sku = fields.Char('SKU', readonly=True)
    asin = fields.Char('ASIN', readonly=True)
    quantity = fields.Float('Quantità resa', readonly=True)
    return_date = fields.Datetime('Data reso', readonly=True)
    disposition = fields.Char('Condizione', readonly=True,
                              help='Condizione della merce resa secondo Amazon (es. SELLABLE, CUSTOMER_DAMAGED).')
    reason = fields.Char('Motivo', readonly=True)
    status = fields.Char('Stato', readonly=True)
    license_plate = fields.Char('Codice collo (LPN)', readonly=True)
    fulfillment_center = fields.Char('Centro logistico', readonly=True)
    comments = fields.Text('Commento cliente', readonly=True)

    _key_uniq = models.Constraint('unique(key)', 'Questo reso è già registrato.')
