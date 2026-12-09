from odoo import models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def _send_confirmation_email(self):
        """Niente email di spedizione per le consegne degli ordini importati (vedi SyncEngine._NO_CUSTOMER_MESSAGES)."""
        if self.env.context.get('ke_no_delivery_mail'):
            return
        return super()._send_confirmation_email()
