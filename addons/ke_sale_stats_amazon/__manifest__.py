{
    'name': 'KE Statistiche di vendita ↔ Amazon',
    'version': '19.0.1.0.0',
    'category': 'Sales/Sales',
    'summary': 'Commissioni stimate, resi, team e magazzini Amazon nelle statistiche di vendita (modulo ponte)',
    'description': """
Modulo ponte tra ke_sale_stats e ke_amazon_sync, installato da solo quando ci sono entrambi
(2026-12-29):

- commissione stimata di ogni riga d'ordine Amazon: la stima dell'annuncio (stesso SKU e marketplace,
  altrimenti un altro annuncio della stessa variante sul marketplace) × pezzi, nella valuta
  dell'ordine; senza stima valida la riga resta "senza commissione";
- pezzi resi della riga, dai resi Amazon registrati (ke.amazon.return);
- i team dei marketplace nel canale Amazon, i magazzini FBA (e FBM) come magazzini di vendita del
  canale, l'ubicazione "In transito verso Amazon" come merce in viaggio, la giacenza FBA
  "sincronizzata dal canale".
""",
    'author': 'KE',
    'depends': ['ke_sale_stats', 'ke_amazon_sync'],
    'data': [],
    'post_init_hook': '_ke_sale_stats_amazon_post_init',
    'auto_install': True,
    'installable': True,
    'license': 'LGPL-3',
}
