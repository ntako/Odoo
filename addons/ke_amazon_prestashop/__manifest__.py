{
    'name': 'KE Amazon ↔ PrestaShop',
    'version': '19.0.1.4.0',
    'category': 'Inventory/Configuration',
    'summary': 'Categoria PrestaShop per categoria Amazon (modulo ponte)',
    'description': """
Modulo ponte tra ke_amazon_sync e ke_prestashop_sync, installato da solo
quando ci sono entrambi: colonna "Categoria PrestaShop" nelle corrispondenze
delle categorie Amazon e nel file di import; il prodotto con una categoria
Amazon mappata va in quella categoria PS, altrimenti vale la mappatura della
categoria Odoo. Con scorta unica (stesso magazzino per Amazon FBM e per il sito)
gli ordini PrestaShop si importano prima di inviare le quantità ad Amazon, e
dopo un import ordini Amazon con ordini nuovi parte subito la sync quantità del sito.
Scheda PrestaShop subito dopo la scheda Amazon, su prodotto e variante.
""",
    'author': 'KE',
    'depends': ['ke_amazon_sync', 'ke_prestashop_sync'],
    'data': [
        'views/amazon_category_map_views.xml',
        'views/product_template_views.xml',
    ],
    'auto_install': True,
    'installable': True,
    'license': 'LGPL-3',
}
