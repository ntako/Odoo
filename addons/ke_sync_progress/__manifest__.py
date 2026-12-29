{
    'name': 'KE Avanzamento sincronizzazioni',
    'version': '19.0.1.0.0',
    'category': 'Hidden',
    'summary': 'Avanzamento dei log di sincronizzazione e schermata "Attività in corso"',
    'description': 'Mixin per i log delle sincronizzazioni (elaborati/totale, fase, stima della fine) '
                   'e schermata comune "Attività in corso". Vedi README.md nel modulo.',
    'author': 'KE',
    # Solo base: i moduli di sincronizzazione (Amazon, PrestaShop, ...) dipendono da questo,
    # non tra loro.
    'depends': ['base', 'web'],
    'data': [
        'views/sync_activity_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ke_sync_progress/static/src/js/sync_activity.js',
            'ke_sync_progress/static/src/xml/sync_activity.xml',
        ],
    },
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
