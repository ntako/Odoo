import hashlib
import logging

from odoo import api, fields, models

_log = logging.getLogger(__name__)

# Fuso orario dei giorni delle statistiche: un ordine delle 00:30 di Roma è di quel giorno, non del precedente.
STATS_TZ = 'Europe/Rome'

# Un solo aggiornamento della tabella alla volta (cron, pulsanti, ricostruzione): due insieme scriverebbero
# la stessa riga d'ordine due volte.
_LOCK_KEY = 4247001
# Ordini ricalcolati per comando: abbastanza per un mese intero di import senza query enormi.
_CHUNK = 5000

_COLUMNS = (
    'sale_line_id', 'date', 'order_id', 'team_id', 'channel_id', 'company_id', 'product_id', 'product_tmpl_id',
    'categ_id', 'qty', 'revenue', 'cost', 'fee', 'returned_qty', 'margin', 'no_cost', 'no_fee',
)


class SaleStatsQueue(models.Model):
    """
    Ordini da ricalcolare nelle statistiche (2026-12-31): li segnano le modifiche a ordini, righe, team, canali,
    prodotti (e nel modulo ponte resi e commissioni stimate); li svuota _ke_refresh_pending. Si scrive solo in
    SQL (INSERT ... ON CONFLICT), così segnare un ordine non tocca l'ordine e non rallenta gli import.
    """
    _name = 'ke.sale.stats.queue'
    _description = 'Ordini da ricalcolare nelle statistiche'
    _log_access = False

    order_id = fields.Integer('Ordine', required=True)

    _order_uniq = models.Constraint('unique(order_id)', 'Ordine già in coda.')

    @api.model
    def _ke_mark(self, order_ids):
        ids = [i for i in set(order_ids or []) if i]
        if ids:
            self.env.cr.execute(
                'INSERT INTO ke_sale_stats_queue (order_id) SELECT unnest(%s::int[]) ON CONFLICT (order_id) DO NOTHING',
                [ids])

    @api.model
    def _ke_mark_sql(self, select, params):
        """Segna gli ordini restituiti da 'select' (una SELECT con una sola colonna: l'id dell'ordine)."""
        self.env.cr.execute(
            f'INSERT INTO ke_sale_stats_queue (order_id) SELECT DISTINCT q.id FROM ({select}) q(id) '
            f'WHERE q.id IS NOT NULL ON CONFLICT (order_id) DO NOTHING', params)


class SaleStatsLine(models.Model):
    """
    Una riga per riga d'ordine confermata (2026-12-29), salvata in tabella dal 2026-12-31: prima era una vista
    ricalcolata a ogni lettura e con tutto il 2026 importato (45.000 ordini Amazon) "Analisi vendite" e
    "Andamento vendite" erano diventati lenti. Le righe si ricalcolano per ordine dalla formula di _query:
    - subito, per gli ordini toccati (coda ke.sale.stats.queue), quando si apre Andamento o Analisi vendite;
    - ogni 5 minuti (cron "Statistiche: aggiorna vendite");
    - tutte ogni sera prima delle giacenze, e quando cambia la formula (aggiornamento del modulo).
    Importi nella valuta dell'azienda (diviso il tasso dell'ordine). Costo: quello salvato sulla riga al
    momento della vendita da sale_margin (gli ordini di prima dell'installazione hanno il costo di quel
    giorno); zero o mancante = "senza costo", mai un costo zero. Commissione: zero per i canali senza
    commissioni, altrimenti la stima di _ke_fee_sql (vuota qui, la dà il modulo ponte del canale); senza
    stima resta vuota. Margine operativo stimato = ricavo − costo − commissione, vuoto se manca un dato.
    Resi: _ke_returned_sql (zero qui, li dà il modulo ponte).
    Solo merci (tipo "Beni"): spedizioni e sconti, che sono servizi, non sono prodotti venduti.
    """
    _name = 'ke.sale.stats.line'
    _description = 'Analisi vendite (riga ordine)'
    _order = 'date desc, id desc'
    _rec_name = 'product_id'
    _log_access = False

    sale_line_id = fields.Many2one('sale.order.line', string='Riga ordine', readonly=True, required=True,
                                   index=True, ondelete='cascade')
    date = fields.Date('Data', readonly=True, index=True)
    order_id = fields.Many2one('sale.order', string='Ordine', readonly=True, index=True, ondelete='cascade')
    team_id = fields.Many2one('crm.team', string='Team di vendita', readonly=True, index=True, ondelete='set null')
    channel_id = fields.Many2one('ke.sale.channel', string='Canale', readonly=True, index=True,
                                 ondelete='set null')
    company_id = fields.Many2one('res.company', string='Azienda', readonly=True)
    product_id = fields.Many2one('product.product', string='Variante', readonly=True, index=True,
                                 ondelete='cascade')
    product_tmpl_id = fields.Many2one('product.template', string='Prodotto', readonly=True, index=True,
                                      ondelete='cascade')
    categ_id = fields.Many2one('product.category', string='Categoria', readonly=True, ondelete='set null')
    qty = fields.Float('Pezzi', readonly=True)
    revenue = fields.Float('Ricavo', readonly=True, help='Imponibile della riga, senza IVA, nella valuta dell\'azienda.')
    cost = fields.Float('Costo', readonly=True,
                        help='Costo al momento della vendita × pezzi. Vuoto se il prodotto non aveva un costo.')
    fee = fields.Float('Commissioni stimate', readonly=True,
                       help='Zero per i canali senza commissioni; vuoto se la stima non c\'è.')
    margin = fields.Float('Margine operativo stimato', readonly=True,
                          help='Ricavo − costo − commissioni stimate. Vuoto se manca il costo o la commissione: '
                               'nei totali queste righe non contano, guarda "Senza costo" e "Senza commissione". '
                               'Non comprende stoccaggio, pubblicità, spedizione e resi.')
    returned_qty = fields.Float('Pezzi resi', readonly=True)
    no_cost = fields.Integer('Senza costo', readonly=True, help='1 se la riga non ha il costo.')
    no_fee = fields.Integer('Senza commissione', readonly=True, help='1 se il canale ha commissioni e la stima manca.')

    _sale_line_uniq = models.Constraint('unique(sale_line_id)', 'Una sola riga di statistica per riga d\'ordine.')

    @api.model
    def _ke_fee_sql(self):
        """
        Espressione SQL della commissione stimata di una riga (alias sol = sale_order_line, so = sale_order),
        in valuta dell'azienda; NULL se non si sa. Usata solo per i canali con commissioni.
        """
        return 'NULL::numeric'

    @api.model
    def _ke_returned_sql(self):
        """Espressione SQL dei pezzi resi della riga (alias sol, so)."""
        return '0::numeric'

    def _query(self, by_order=False):
        """SELECT delle righe da salvare, colonne nell'ordine di _COLUMNS; by_order: solo gli ordini %(orders)s."""
        fee = self._ke_fee_sql()
        returned = self._ke_returned_sql()
        only = 'AND so.id = ANY(%(orders)s)' if by_order else ''
        return f"""
            SELECT line.*,
                   CASE WHEN line.cost IS NULL OR line.fee IS NULL THEN NULL
                        ELSE line.revenue - line.cost - line.fee END AS margin,
                   CASE WHEN line.cost IS NULL THEN 1 ELSE 0 END AS no_cost,
                   CASE WHEN line.fee IS NULL THEN 1 ELSE 0 END AS no_fee
              FROM (
                SELECT sol.id AS sale_line_id,
                       (so.date_order AT TIME ZONE 'UTC' AT TIME ZONE '{STATS_TZ}')::date AS date,
                       so.id AS order_id,
                       so.team_id AS team_id,
                       team.ke_channel_id AS channel_id,
                       so.company_id AS company_id,
                       sol.product_id AS product_id,
                       pp.product_tmpl_id AS product_tmpl_id,
                       pt.categ_id AS categ_id,
                       sol.product_uom_qty AS qty,
                       sol.price_subtotal / COALESCE(NULLIF(so.currency_rate, 0), 1) AS revenue,
                       CASE WHEN COALESCE(sol.purchase_price, 0) > 0
                            THEN sol.purchase_price * sol.product_uom_qty / COALESCE(NULLIF(so.currency_rate, 0), 1)
                       END AS cost,
                       CASE WHEN COALESCE(ch.has_fees, FALSE) THEN ({fee}) ELSE 0 END AS fee,
                       COALESCE(({returned}), 0) AS returned_qty
                  FROM sale_order_line sol
                  JOIN sale_order so ON so.id = sol.order_id
                  JOIN product_product pp ON pp.id = sol.product_id
                  JOIN product_template pt ON pt.id = pp.product_tmpl_id
                  LEFT JOIN crm_team team ON team.id = so.team_id
                  LEFT JOIN ke_sale_channel ch ON ch.id = team.ke_channel_id
                 WHERE so.state = 'sale'
                   AND sol.display_type IS NULL
                   AND pt.type = 'consu'
                   {only}
              ) line
        """

    def _ke_lock(self):
        self.env.cr.execute('SELECT pg_advisory_xact_lock(%s)', [_LOCK_KEY])

    def _ke_write_lines(self, order_ids=None):
        """Riscrive le righe degli ordini 'order_ids' (tutte se None). Ritorna le righe scritte."""
        cr = self.env.cr
        self.env.flush_all()
        insert = f'INSERT INTO {self._table} ({", ".join(_COLUMNS)}) '
        if order_ids is None:
            cr.execute(f'DELETE FROM {self._table}')
            cr.execute(insert + self._query())
        else:
            cr.execute(f'DELETE FROM {self._table} WHERE order_id = ANY(%s)', [list(order_ids)])
            cr.execute(insert + self._query(by_order=True), {'orders': list(order_ids)})
        written = cr.rowcount
        self.invalidate_model()
        return written

    @api.model
    def _ke_rebuild(self):
        """Tutte le righe da capo (ogni sera, e quando cambia la formula). Svuota la coda."""
        self._ke_lock()
        self.env.cr.execute('DELETE FROM ke_sale_stats_queue')
        written = self._ke_write_lines()
        _log.info('Statistiche: %s righe di vendita ricalcolate.', written)
        return written

    @api.model
    def _ke_refresh_pending(self):
        """Ricalcola gli ordini in coda. Ritorna quanti ordini ha ricalcolato."""
        self._ke_lock()
        self.env.flush_all()
        self.env.cr.execute('DELETE FROM ke_sale_stats_queue RETURNING order_id')
        order_ids = [r[0] for r in self.env.cr.fetchall()]
        for i in range(0, len(order_ids), _CHUNK):
            self._ke_write_lines(order_ids[i:i + _CHUNK])
        return len(order_ids)

    @api.model
    def _cron_refresh(self):
        done = self._ke_refresh_pending()
        if done:
            _log.info('Statistiche: %s ordini ricalcolati.', done)
        return done

    @api.model
    def _ke_open_analysis(self):
        """Voce di menu "Analisi vendite": prima gli ordini in coda, così si vedono le ultime modifiche."""
        self._ke_refresh_pending()
        return self.env['ir.actions.act_window']._for_xml_id('ke_sale_stats.action_sale_stats_line')

    def init(self):
        """
        Ricostruisce la tabella solo se la formula è cambiata (impronta di _query salvata nei parametri):
        aggiornare ke_amazon_sync, che aggiorna anche il ponte, non la rifà ogni volta.
        """
        digest = hashlib.md5(self._query().encode()).hexdigest()
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_sale_stats.line_query_hash') != digest:
            self._ke_rebuild()
            params.set_param('ke_sale_stats.line_query_hash', digest)
