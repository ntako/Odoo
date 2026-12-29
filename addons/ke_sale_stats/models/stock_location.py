from odoo import fields, models


class StockLocation(models.Model):
    _inherit = 'stock.location'

    ke_stats_transit = fields.Boolean(
        'Merce in viaggio',
        help='Ubicazione di merce spedita ma non ancora vendibile (es. "FBA/In transito verso Amazon"): '
             'nelle statistiche di vendita la sua giacenza è "In viaggio", non giacenza del magazzino.')
