"""
Motore delle statistiche di vendita (2026-12-29): l'unico posto dove stanno le formule, usato dalla
schermata "Andamento vendite", dal salvataggio serale delle giacenze e, nelle fasi successive, da
velocità, copertura e riordino. Le vendite si leggono dalla tabella ke_sale_stats_line (prima di leggerla
si ricalcolano gli ordini in coda, vedi ke.sale.stats.line), la giacenza dai quant (ubicazioni interne
del magazzino; quelle "Merce in viaggio" a parte).
"""
from datetime import datetime, timedelta

import pytz

from ..models.sale_stats_line import STATS_TZ

WINDOWS = (7, 30, 90)

# Livello dei dati di un prodotto secondo gli ordini degli ultimi 90 giorni (deciso il 2026-12-29):
# meno di 5 insufficienti, da 5 a 9 indicativi, 10 o più analizzabili.
LEVELS = (('insufficient', 'Insufficienti'), ('indicative', 'Indicativi'), ('ok', 'Analizzabili'))


def local_today(env):
    return datetime.now(pytz.timezone(STATS_TZ)).date()


def data_level(orders):
    if orders >= 10:
        return 'ok'
    if orders >= 5:
        return 'indicative'
    return 'insufficient'


def sales_summary(env, date_to, period=30, channel_ids=None, team_ids=None, level='variant'):
    """
    Vendite per variante (level='variant') o per modello ('template') negli ultimi 90 giorni fino a
    date_to compreso: {chiave: valori}. Le finestre sono "ultimi N giorni" con date_to (oggi compreso:
    7 giorni = da date_to−6 a date_to). Ricavo, costo, commissioni, margine, resi e righe incomplete
    sono quelli degli ultimi 'period' giorni. Il margine si somma solo se TUTTE le righe del periodo
    hanno costo e commissione: altrimenti è None ("non calcolabile"), mai una somma parziale.
    """
    key = 'product_id' if level == 'variant' else 'product_tmpl_id'
    start = {n: date_to - timedelta(days=n - 1) for n in WINDOWS + (period,)}
    where = ['date >= %(s90)s', 'date <= %(to)s']
    params = {'to': date_to, 'sp': start[period], **{f's{n}': start[n] for n in WINDOWS}}
    if channel_ids:
        where.append('channel_id = ANY(%(channels)s)')
        params['channels'] = list(channel_ids)
    if team_ids:
        where.append('team_id = ANY(%(teams)s)')
        params['teams'] = list(team_ids)
    windows = ', '.join(
        f"COUNT(DISTINCT order_id) FILTER (WHERE date >= %(s{n})s) AS orders_{n}, "
        f"COALESCE(SUM(qty) FILTER (WHERE date >= %(s{n})s), 0) AS qty_{n}"
        for n in WINDOWS)
    env['ke.sale.stats.line']._ke_refresh_pending()
    env.cr.execute(f"""
        SELECT {key} AS key, product_tmpl_id, {windows},
               COALESCE(SUM(revenue) FILTER (WHERE date >= %(sp)s), 0) AS revenue,
               COALESCE(SUM(cost) FILTER (WHERE date >= %(sp)s), 0) AS cost,
               COALESCE(SUM(fee) FILTER (WHERE date >= %(sp)s), 0) AS fee,
               COALESCE(SUM(margin) FILTER (WHERE date >= %(sp)s), 0) AS margin,
               COALESCE(SUM(returned_qty) FILTER (WHERE date >= %(sp)s), 0) AS returned,
               COALESCE(SUM(qty) FILTER (WHERE date >= %(sp)s), 0) AS qty_period,
               COUNT(*) FILTER (WHERE date >= %(sp)s AND no_cost = 1) AS lines_no_cost,
               COUNT(*) FILTER (WHERE date >= %(sp)s AND no_fee = 1) AS lines_no_fee
          FROM ke_sale_stats_line
         WHERE {' AND '.join(where)}
         GROUP BY {key}, product_tmpl_id
    """, params)
    result = {}
    for row in env.cr.dictfetchall():
        complete = not row['lines_no_cost'] and not row['lines_no_fee']
        row['margin'] = row['margin'] if complete else None
        row['qty_day'] = row['qty_30'] / 30.0
        row['level'] = data_level(row['orders_90'])
        result[row['key']] = row
    return result


def stock_by_warehouse(env, product_ids=None):
    """{(variante, magazzino): [giacenza, in viaggio]} dalle ubicazioni interne di ogni magazzino."""
    env.flush_all()
    query = """
        SELECT q.product_id, l.warehouse_id, COALESCE(l.ke_stats_transit, FALSE), SUM(q.quantity)
          FROM stock_quant q
          JOIN stock_location l ON l.id = q.location_id
         WHERE l.usage = 'internal' AND l.warehouse_id IS NOT NULL
    """
    params = []
    if product_ids is not None:
        query += ' AND q.product_id = ANY(%s)'
        params.append(list(product_ids))
    env.cr.execute(query + ' GROUP BY 1, 2, 3', params)
    stock = {}
    for product_id, warehouse_id, transit, qty in env.cr.fetchall():
        values = stock.setdefault((product_id, warehouse_id), [0.0, 0.0])
        values[1 if transit else 0] += qty or 0.0
    return stock


def sale_warehouse_ids(env, channel_ids=None):
    """Magazzini di vendita dei canali scelti (tutti i canali attivi se nessuno)."""
    Channel = env['ke.sale.channel']
    channels = Channel.browse(channel_ids) if channel_ids else Channel.search([])
    return set(channels.warehouse_ids.ids)


def stock_split(env, product_ids, warehouse_ids, level='variant'):
    """
    {chiave: (giacenza nei magazzini di vendita, giacenza negli altri, in viaggio)} per varianti o modelli.
    La merce in viaggio non è mai giacenza vendibile (es. spedita ad Amazon, non ancora ricevuta).
    """
    variants = env['product.product'].with_context(active_test=False).browse(product_ids)
    if level == 'template':
        variants = env['product.product'].with_context(active_test=False).search(
            [('product_tmpl_id', 'in', variants.product_tmpl_id.ids)])
    tmpl_of = {v.id: v.product_tmpl_id.id for v in variants}
    split = {}
    for (product_id, warehouse_id), (qty, transit) in stock_by_warehouse(env, variants.ids).items():
        key = product_id if level == 'variant' else tmpl_of[product_id]
        values = split.setdefault(key, [0.0, 0.0, 0.0])
        values[0 if warehouse_id in warehouse_ids else 1] += qty
        values[2] += transit
    return split


def followed_product_ids(env, day):
    """Varianti vendute negli ultimi 90 giorni fino a 'day' compreso."""
    env['ke.sale.stats.line']._ke_refresh_pending()
    env.cr.execute("SELECT DISTINCT product_id FROM ke_sale_stats_line WHERE date > %s AND date <= %s",
                   (day - timedelta(days=90), day))
    return {r[0] for r in env.cr.fetchall()}


def write_snapshot(env, day):
    """
    Giacenze di fine giornata di 'day' (ke.sale.stats.stock), sostituendo quelle già salvate per quel giorno:
    - ogni variante con giacenza o merce in viaggio diversa da zero, per magazzino;
    - a zero, le varianti vendute negli ultimi 90 giorni nei magazzini di vendita dei canali dove non c'è niente;
    - a zero, le coppie variante-magazzino che nell'ultimo giorno salvato avevano qualcosa e ora no.
    Ritorna il numero di righe scritte.
    """
    Stock = env['ke.sale.stats.stock'].sudo()
    stock = {k: v for k, v in stock_by_warehouse(env).items() if v[0] or v[1]}
    rows = dict(stock)
    for product_id in followed_product_ids(env, day):
        for warehouse_id in sale_warehouse_ids(env):
            rows.setdefault((product_id, warehouse_id), [0.0, 0.0])
    previous = Stock.search([('date', '<', day)], order='date desc', limit=1).date
    if previous:
        env.cr.execute("""SELECT product_id, warehouse_id FROM ke_sale_stats_stock
                           WHERE date = %s AND (qty <> 0 OR qty_transit <> 0)""", (previous,))
        for key in env.cr.fetchall():
            rows.setdefault(tuple(key), [0.0, 0.0])
    # Solo varianti e magazzini che esistono ancora (un quant orfano non deve fermare il salvataggio).
    products = set(env['product.product'].with_context(active_test=False).browse({k[0] for k in rows}).exists().ids)
    warehouses = env['stock.warehouse'].with_context(active_test=False).browse({k[1] for k in rows}).exists()
    source = {w.id: Stock._ke_stock_source(w) for w in warehouses}
    Stock.search([('date', '=', day)]).unlink()
    vals = [{
        'date': day, 'product_id': p, 'warehouse_id': w, 'qty': q, 'qty_transit': t, 'source': source[w],
    } for (p, w), (q, t) in rows.items() if p in products and w in source]
    for i in range(0, len(vals), 1000):
        Stock.create(vals[i:i + 1000])
    return len(vals)
