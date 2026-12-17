{
    'name': 'KE Inventory Import',
    'version': '19.0.1.32',
    'installable': True,
    'application': True,
    'summary': 'Import inventory products from CSV',
    "description": """
        This module allows importing inventory products from a CSV file.
    """,
    'category': 'Supply Chain/Inventory',
    'depends': ['stock', 'product', 'purchase', 'ke_product_catalog'],
    'data': [
        'security/ir.model.access.csv',
        'data/config_parameters.xml',
        'views/import_inventory_views.xml',
        'views/product_cost_views.xml',
        'views/product_supplier_views.xml',
        'views/purchase_order_views.xml',
        'views/purchase_report_templates.xml',
        'data/presets.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ke_inventory_import/static/src/xml/csv_upload_widget.xml',
            'ke_inventory_import/static/src/js/csv_upload_widget.js',
            'ke_inventory_import/static/src/js/auto_refresh_widget.js',
            'ke_inventory_import/static/src/js/jobs_list_view.js',
        ],
    },
    'author': 'Matteo Nuzzachi',
    'license': 'LGPL-3',
}
