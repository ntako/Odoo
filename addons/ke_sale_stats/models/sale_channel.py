from odoo import api, fields, models


class SaleChannel(models.Model):
    """
    Canale di vendita (2026-12-29): Amazon, Sito, ... Raggruppa i team di vendita (Amazon IT, FR, ES,
    DE sono un team ciascuno, tutti nel canale Amazon). I magazzini di vendita sono quelli da cui il
    canale vende davvero (Amazon: FBA; Sito: Cavallino): la loro giacenza è la "Giacenza del canale".
    """
    _name = 'ke.sale.channel'
    _description = 'Canale di vendita'
    _order = 'sequence, id'

    name = fields.Char('Canale', required=True, translate=False)
    code = fields.Char('Codice', help="Codice breve, usato dai moduli che collegano i team (es. 'amazon', 'site').")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    team_ids = fields.One2many('crm.team', 'ke_channel_id', string='Team di vendita')
    warehouse_ids = fields.Many2many(
        'stock.warehouse', string='Magazzini di vendita',
        help='Magazzini da cui il canale vende: la loro giacenza (senza la merce in viaggio) è la '
             '"Giacenza del canale" nelle statistiche; gli altri magazzini sono "Altri magazzini".')
    has_fees = fields.Boolean(
        'Commissioni per vendita',
        help='Il canale trattiene una commissione su ogni vendita (Amazon). Senza la stima della commissione '
             'il margine di quelle righe è "non calcolabile"; per un canale senza commissioni vale zero.')
    name_hints = fields.Char(
        'Riconosci i team dal nome',
        help='Parole, separate da virgola, che nel nome di un team senza canale lo assegnano a questo '
             '(es. "amazon"). Si applicano all\'installazione e ogni sera.')

    _code_uniq = models.Constraint('unique(code)', 'Esiste già un canale con questo codice.')

    def write(self, vals):
        if 'has_fees' in vals and self.ids:
            # Commissioni accese o spente: cambia la commissione (e il margine) di tutti gli ordini del canale.
            self.env['ke.sale.stats.queue']._ke_mark_sql(
                'SELECT so.id FROM sale_order so JOIN crm_team t ON t.id = so.team_id '
                'WHERE t.ke_channel_id = ANY(%s)', [self.ids])
        return super().write(vals)

    @api.model
    def _ke_assign(self):
        """
        Team senza canale → canale dal nome (name_hints, senza distinzione di maiuscole); canali senza
        magazzini di vendita → quelli proposti da _ke_default_warehouses. Non cambia mai un canale o dei
        magazzini già impostati (a mano o prima). I moduli ponte (ke_sale_stats_amazon) lo estendono.
        """
        channels = self.search([])
        for team in self.env['crm.team'].with_context(active_test=False).search([('ke_channel_id', '=', False)]):
            name = (team.name or '').lower()
            for channel in channels:
                hints = [h.strip().lower() for h in (channel.name_hints or '').split(',') if h.strip()]
                if any(h in name for h in hints):
                    team.ke_channel_id = channel
                    break
        for channel in channels.filtered(lambda c: not c.warehouse_ids):
            warehouses = channel._ke_default_warehouses()
            if warehouses:
                channel.warehouse_ids = warehouses

    def _ke_default_warehouses(self):
        """Magazzini di vendita proposti per un canale che non ne ha: il Sito vende dal primo magazzino."""
        self.ensure_one()
        if self.code == 'site':
            return self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1)
        return self.env['stock.warehouse']
