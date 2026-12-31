from odoo import fields, models


class CrmTeam(models.Model):
    _inherit = 'crm.team'

    ke_channel_id = fields.Many2one(
        'ke.sale.channel', string='Canale di vendita', index=True,
        help='Canale delle statistiche di vendita (Amazon, Sito, ...). Un team senza canale compare come '
             '"Senza canale".')

    def write(self, vals):
        if 'ke_channel_id' in vals and self.ids:
            # Canale cambiato: gli ordini del team vanno ricalcolati nelle statistiche.
            self.env['ke.sale.stats.queue']._ke_mark_sql(
                'SELECT id FROM sale_order WHERE team_id = ANY(%s)', [self.ids])
        return super().write(vals)
