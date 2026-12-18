{
    'name': 'KE Cerca merce',
    'version': '19.0.1.2.0',
    'category': 'Inventory/Inventory',
    'summary': 'Dal telefono: codice a barre con la fotocamera, dove sta la merce, giacenza e prezzo',
    'description': """
Schermata "Cerca merce" pensata per il telefono (2026-12-16): si inquadra il
codice a barre con la fotocamera (o si scrive il codice) e compaiono il
prodotto, le ubicazioni del magazzino fisico con la quantità, le giacenze
degli altri magazzini (FBA, FBM: solo lettura) e il prezzo di vendita.

Da qui si può correggere la quantità di un'ubicazione (rettifica di
inventario), spostare pezzi in un'altra ubicazione e cambiare il prezzo.

Il codice si cerca tra EAN (anche con o senza lo zero iniziale), codice
interno, codice fornitore della variante, codici dei listini fornitore e,
se c'è ke_amazon_sync, SKU, FNSKU e ASIN delle inserzioni Amazon.

La fotocamera funziona solo sul telefono, con il sito in https.
""",
    'author': 'KE',
    'depends': ['stock', 'ke_product_catalog'],
    'data': [
        'security/ir.model.access.csv',
        'views/stock_lookup_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ke_stock_lookup/static/src/js/stock_lookup_lines.js',
        ],
    },
    'installable': True,
    'application': True,
    'license': 'LGPL-3',
}
