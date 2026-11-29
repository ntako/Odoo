from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Valori degli attributi delle specifiche già creati: in ordine di grandezza (2026-11-29)."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    attrs = env['product.attribute'].search([('create_variant', '!=', 'no_variant')])
    attrs.filtered(lambda a: a._ke_code())._ke_sort_values()
