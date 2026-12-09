from datetime import datetime

from odoo import api, fields, models
from odoo.exceptions import UserError


class PsOrderImportWizard(models.TransientModel):
    """Import ordini PrestaShop a mano (2026-12-09): nuovi e aggiornati, oppure un periodo (storico)."""
    _name = 'ke.ps.order.import'
    _description = 'Import ordini da PrestaShop'

    mode = fields.Selection([
        ('new', 'Nuovi e aggiornati dall\'ultimo import'),
        ('range', 'Ordini creati in un periodo'),
    ], string='Ordini', default='new', required=True)
    date_from = fields.Date('Dal giorno')
    date_to = fields.Date('Al giorno', default=fields.Date.context_today)
    cursor_info = fields.Char(compute='_compute_cursor_info')

    @api.depends('mode')
    def _compute_cursor_info(self):
        cursor = self.env['ir.config_parameter'].sudo().get_param('ke_prestashop_sync.orders_cursor')
        for wiz in self:
            wiz.cursor_info = (f'Ultimo ordine visto: modificato su PrestaShop il {cursor}.' if cursor else
                               'Primo import: ordini delle ultime ore indicate nelle Impostazioni.')

    def action_import(self):
        self.ensure_one()
        kwargs = {}
        if self.mode == 'range':
            if not self.date_from or not self.date_to:
                raise UserError('Indica il primo e l\'ultimo giorno.')
            if self.date_from > self.date_to:
                raise UserError('Il primo giorno viene dopo l\'ultimo.')
            kwargs = {'date_from': str(self.date_from), 'date_to': str(self.date_to)}
        else:
            kwargs = {'hours_back': int(self.env['ir.config_parameter'].sudo().get_param(
                'ke_prestashop_sync.orders_hours_back', '24'))}
        period = (f' dal {self.date_from:%d/%m/%Y} al {self.date_to:%d/%m/%Y}' if self.mode == 'range' else '')
        log_id = self.env['ke.prestashop.sync.log'].enqueue(
            'import_orders', 'import_orders_from_ps', validate=True,
            label=f'Import ordini da PS{period} — {datetime.now():%d/%m/%Y %H:%M}', **kwargs)
        return {
            'type': 'ir.actions.act_window', 'res_model': 'ke.prestashop.sync.log', 'res_id': log_id,
            'view_mode': 'form', 'target': 'current',
        }
