import logging

from odoo import api, fields, models

from ..services import stats

_log = logging.getLogger(__name__)


class SaleStatsStock(models.Model):
    """
    Giacenza di fine giornata (2026-12-29), per prodotto e magazzino: l'unico dato delle statistiche che
    non si ricostruisce dopo (i movimenti FBA arrivano da Amazon come rettifiche, non come storia vera).
    Servirà a calcolare la velocità sui soli giorni in cui il prodotto era disponibile e a vedere gli
    esaurimenti. Si salva ogni sera (cron "Statistiche: giacenze del giorno") per i prodotti seguiti:
    con giacenza da qualche parte, venduti negli ultimi 90 giorni, o con giacenza il giorno prima; anche a
    zero nei magazzini di vendita dei canali, perché lo zero è proprio l'esaurimento. Rilanciato lo stesso
    giorno, sostituisce le righe di quel giorno.
    """
    _name = 'ke.sale.stats.stock'
    _description = 'Giacenza giornaliera'
    _order = 'date desc, product_id, warehouse_id'
    _rec_name = 'product_id'

    date = fields.Date('Data', required=True, index=True, readonly=True)
    product_id = fields.Many2one('product.product', string='Variante', required=True, index=True,
                                 readonly=True, ondelete='cascade')
    product_tmpl_id = fields.Many2one(related='product_id.product_tmpl_id', string='Prodotto', store=True,
                                      index=True)
    warehouse_id = fields.Many2one('stock.warehouse', string='Magazzino', required=True, index=True,
                                   readonly=True, ondelete='cascade')
    qty = fields.Float('Giacenza', readonly=True, help='Giacenza del magazzino, senza la merce in viaggio.')
    qty_transit = fields.Float('In viaggio', readonly=True,
                               help='Merce nelle ubicazioni "Merce in viaggio" del magazzino (es. verso Amazon).')
    source = fields.Selection([
        ('odoo', 'Movimenti di Odoo'),
        ('external', 'Sincronizzata dal canale'),
    ], string='Provenienza', readonly=True, default='odoo',
        help='Movimenti di Odoo: la giacenza registrata in Odoo. Sincronizzata dal canale: Odoo la riceve dal '
             'canale (FBA da Amazon), quindi è affidabile quanto l\'ultima sincronizzazione.')

    _day_uniq = models.Constraint('unique(date, product_id, warehouse_id)',
                                  'Una sola giacenza per prodotto, magazzino e giorno.')

    @api.model
    def _ke_stock_source(self, warehouse):
        """Provenienza della giacenza di un magazzino; i moduli ponte la cambiano per i loro magazzini."""
        return 'odoo'

    @api.model
    def _cron_snapshot(self):
        """
        Cron serale: canali dei team nuovi, tutte le righe delle statistiche da capo (raccoglie ciò che la coda
        non vede, es. un imponibile ricalcolato senza write), poi la giacenza di oggi.
        """
        self.env['ke.sale.channel']._ke_assign()
        self.env['ke.sale.stats.line']._ke_rebuild()
        day = stats.local_today(self.env)
        written = stats.write_snapshot(self.env, day)
        _log.info('Statistiche: giacenze del %s salvate (%s righe).', day, written)
        return written
