from odoo import _, models
from odoo.exceptions import UserError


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
