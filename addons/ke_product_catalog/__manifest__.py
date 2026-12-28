{
    'name': 'KE Product Catalog',
    'version': '19.0.1.66.0',
    'category': 'Sales/Sales',
    'summary': 'Catalogo prodotti comune: marca con nomi alternativi, galleria immagini come indirizzi',
    'description': """
Dati di catalogo condivisi da tutti i canali (Amazon, import fornitori,
PrestaShop), indipendenti da ciascuno di essi — come ke_product_dimensions.

Galleria immagini: per ogni prodotto/variante l'elenco degli indirizzi delle
immagini, con fonte (Amazon, fornitore, manuale), ruolo (es. MAIN, PT01,
SWCH per Amazon), dimensioni e ordine. Le immagini NON vengono scaricate in
Odoo: in Odoo resta solo l'immagine principale (image_1920 /
image_variant_1920); le altre si scaricano al momento della pubblicazione
(es. verso PrestaShop) partendo da questi indirizzi.

Marca: un solo nome in Odoo per ogni marca, più i nomi alternativi con cui
arriva da Amazon, dai fornitori o dalle fatture (confronto senza maiuscole,
spazi, punteggiatura e ragione sociale). Gli import la riconoscono o la
creano "Da verificare"; unione di marche e import della tabella delle
corrispondenze (nome trovato → marca).

Prezzo di vendita per variante: se compilato vale al posto del prezzo della
famiglia (lst_price, listini, ordini, canali).

Famiglie del fornitore: codice e nome della famiglia per variante (dal catalogo
del fornitore) e proposte per unire o separare le famiglie nate da Amazon.
""",
    'author': 'KE',
    'depends': ['product', 'stock'],
    'data': [
        'security/ir.model.access.csv',
        'data/config_parameters.xml',
        'views/menu.xml',
        'views/product_media_views.xml',
        'views/product_brand_views.xml',
        'views/product_price_views.xml',
        'views/product_website_views.xml',
        'views/product_classification_views.xml',
        'views/product_spec_views.xml',
        'views/product_supplier_views.xml',
        'views/product_category_rule_views.xml',
        'views/product_category_views.xml',
        'views/product_family_views.xml',
        'views/product_attribute_proposal_views.xml',
        'views/res_config_settings_views.xml',
    ],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
