from odoo import fields, models


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    ps_order_id = fields.Integer(
        string='ID Ordine PrestaShop',
        index=True,
        copy=False,
        readonly=True,
        help='ID dell\'ordine nel back-office PrestaShop.',
    )
    ps_order_state = fields.Char(
        string='Stato PS',
        readonly=True,
        copy=False,
        help='Stato dell\'ordine su PrestaShop, aggiornato a ogni import.',
    )
    ps_order_reference = fields.Char(
        string='Riferimento PS',
        readonly=True,
        copy=False,
        help='Numero di riferimento ordine PrestaShop (es. XKBKNABJK).',
    )
    ps_order_cancel_warned = fields.Boolean(copy=False, readonly=True)

    # Un ordine PS una volta sola (2026-12-09): due import contemporanei o ripetuti non lo duplicano.
    _ps_order_uniq = models.UniqueIndex('(ps_order_id) WHERE ps_order_id > 0',
                                        'Ordine PrestaShop già importato.')
