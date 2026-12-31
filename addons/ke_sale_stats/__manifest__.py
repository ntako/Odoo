{
    'name': 'KE Statistiche di vendita',
    'version': '19.0.1.2.1',
    'category': 'Sales/Sales',
    'summary': 'Prodotti più venduti a 7, 30 e 90 giorni per canale, margini stimati, resi e giacenze giornaliere',
    'description': """
Statistiche di vendita per canale (fase 1, 2026-12-29). Ogni team di vendita ha un canale
(Amazon, Sito, ...): un canale nuovo è un team con il suo canale, senza toccare il codice, e
il modulo non dipende da Amazon né da PrestaShop (i dati di Amazon, commissioni stimate e resi,
arrivano dal modulo ponte ke_sale_stats_amazon).

- Andamento vendite: per variante o per modello, ordini e pezzi a 7, 30 e 90 giorni, pezzi al
  giorno, ricavo, costo al momento della vendita (sale_margin), commissioni stimate, margine
  operativo stimato, resi, giacenza del canale, degli altri magazzini e in viaggio, e quanto
  sono completi i dati. Un margine senza costo o senza commissione è "non calcolabile", mai zero.
- Analisi vendite: una riga per riga d'ordine, in pivot e grafico (settimane, canali, prodotti).
- Giacenze giornaliere: ogni sera la giacenza di ogni prodotto seguito, per magazzino, con la
  merce in viaggio a parte. È l'unico dato che non si ricostruisce dopo: serve alle fasi 2 e 3
  (velocità sui giorni disponibili, copertura, riordino).
Le righe delle vendite sono salvate in tabella (dal 2026-12-31, prima erano una vista ricalcolata a
ogni lettura) e si ricalcolano per ordine quando un ordine cambia: subito all'apertura di Andamento e
Analisi vendite, ogni 5 minuti, e tutte ogni sera.
""",
    'author': 'KE',
    'depends': ['sale_margin', 'sale_stock'],
    'data': [
        'security/ir.model.access.csv',
        'data/sale_channel_data.xml',
        'data/ir_cron.xml',
        'views/sale_channel_views.xml',
        'views/sale_stats_line_views.xml',
        'views/sale_stats_report_views.xml',
        'views/sale_stats_stock_views.xml',
        'views/sale_stats_cost_fill_views.xml',
        'views/menu.xml',
    ],
    'post_init_hook': '_ke_sale_stats_post_init',
    'installable': True,
    'application': True,
    'license': 'LGPL-3',
}
