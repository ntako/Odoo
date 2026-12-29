from odoo import fields, models


class CrmTeam(models.Model):
    _inherit = 'crm.team'

    ke_channel_id = fields.Many2one(
        'ke.sale.channel', string='Canale di vendita', index=True,
        help='Canale delle statistiche di vendita (Amazon, Sito, ...). Un team senza canale compare come '
             '"Senza canale".')
