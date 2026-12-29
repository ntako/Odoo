from odoo import api, fields, models, tools

# Fuso orario dei giorni delle statistiche: un ordine delle 00:30 di Roma è di quel giorno, non del precedente.
STATS_TZ = 'Europe/Rome'


class SaleStatsLine(models.Model):
    """
    Una riga per riga d'ordine confermata (2026-12-29), calcolata dal database a ogni lettura: le vendite
    non si copiano, così una riga corretta (prodotto, prezzo) cambia subito anche le statistiche.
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
    _auto = False
    _order = 'date desc, id desc'
    _rec_name = 'product_id'

    date = fields.Date('Data', readonly=True)
    order_id = fields.Many2one('sale.order', string='Ordine', readonly=True)
    team_id = fields.Many2one('crm.team', string='Team di vendita', readonly=True)
    channel_id = fields.Many2one('ke.sale.channel', string='Canale', readonly=True)
    company_id = fields.Many2one('res.company', string='Azienda', readonly=True)
    product_id = fields.Many2one('product.product', string='Variante', readonly=True)
    product_tmpl_id = fields.Many2one('product.template', string='Prodotto', readonly=True)
    categ_id = fields.Many2one('product.category', string='Categoria', readonly=True)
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

    def _query(self):
        fee = self._ke_fee_sql()
        returned = self._ke_returned_sql()
        return f"""
            SELECT line.*,
                   CASE WHEN line.cost IS NULL OR line.fee IS NULL THEN NULL
                        ELSE line.revenue - line.cost - line.fee END AS margin,
                   CASE WHEN line.cost IS NULL THEN 1 ELSE 0 END AS no_cost,
                   CASE WHEN line.fee IS NULL THEN 1 ELSE 0 END AS no_fee
              FROM (
                SELECT sol.id AS id,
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
              ) line
        """

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(f'CREATE OR REPLACE VIEW {self._table} AS ({self._query()})')
