from odoo import api, fields, models
from odoo.exceptions import UserError


class AmazonOrderImportWizard(models.TransientModel):
    """Import ordini Amazon a mano (2026-12-09): nuovi e aggiornati, oppure un periodo (storico)."""
    _name = 'ke.amazon.order.import.wizard'
    _description = 'Import ordini Amazon'

    mode = fields.Selection([
        ('new', 'Nuovi e aggiornati dall\'ultimo import'),
        ('range', 'Ordini creati in un periodo'),
    ], string='Ordini', default='new', required=True)
    date_from = fields.Date('Dal giorno')
    date_to = fields.Date('Al giorno', default=fields.Date.context_today)
    cursor_info = fields.Char(compute='_compute_cursor_info')

    @api.depends('mode')
    def _compute_cursor_info(self):
        params = self.env['ir.config_parameter'].sudo()
        cursor = params.get_param('ke_amazon_sync.orders_last_updated_after')
        days = params.get_param('ke_amazon_sync.orders_days_back', '30')
        for wiz in self:
            wiz.cursor_info = (
                f'Ordini creati o cambiati su Amazon dall\'ultimo import riuscito ({cursor[:16].replace("T", " ")} UTC).'
                if cursor else f'Primo import: ordini degli ultimi {days} giorni (Impostazioni → Import Ordini).')

    def action_import(self):
        self.ensure_one()
        Log = self.env['ke.amazon.sync.log']
        if self.mode == 'new':
            return Log.action_start_import_orders(incremental=True)
        if not self.date_from or not self.date_to:
            raise UserError('Indica il primo e l\'ultimo giorno.')
        if self.date_from > self.date_to:
            raise UserError('Il primo giorno viene dopo l\'ultimo.')
        return Log.action_start_import_orders(
            name_prefix=f'Import Ordini Amazon dal {self.date_from:%d/%m/%Y} al {self.date_to:%d/%m/%Y}',
            date_from=str(self.date_from), date_to=str(self.date_to))
