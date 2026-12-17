from odoo import _, models
from odoo.exceptions import UserError

from ..services import purchase_reprice


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    def action_ke_export_lines(self, fmt='xlsx'):
        """Scarica le righe degli ordini selezionati in Excel o CSV
        (services/purchase_export.py, scaricato dal controller)."""
        if not self:
            raise UserError(_('Nessun ordine selezionato.'))
        return {
            'type': 'ir.actions.act_url',
            'url': '/ke_inventory_import/purchase_export?ids=%s&fmt=%s' % (
                ','.join(str(i) for i in self.ids), 'csv' if fmt == 'csv' else 'xlsx'),
            'target': 'download',
        }

    def action_ke_reprice(self):
        """Ricalcola prezzi e sconti dal listino del fornitore (services/purchase_reprice.py). Dalla scheda Odoo
        salva prima la richiesta, quindi funziona anche su una richiesta appena creata."""
        self.ensure_one()
        if self.state not in ('draft', 'sent', 'to approve'):
            raise UserError(_('Si possono ricalcolare solo le richieste di preventivo, non gli ordini confermati.'))
        result = purchase_reprice.reprice(self)
        message = _('%(changed)s righe su %(lines)s aggiornate dal listino.', changed=result['changed'], lines=result['lines'])
        if result['no_seller']:
            codes = result['no_seller']
            message += ' ' + _('Senza listino di questo fornitore (prezzo lasciato com\'era): %(codes)s',
                               codes=', '.join(codes[:10]) + (' …' if len(codes) > 10 else ''))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Prezzi ricalcolati'),
                'message': message,
                'type': 'warning' if result['no_seller'] else 'success',
                'sticky': bool(result['no_seller']),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }
