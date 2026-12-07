"""
Migrazione 19.0.1.12.0: segna "Generica" le corrispondenze già presenti elencate in GENERIC_NAMES (2026-12-07).
Una volta sola: chi toglie la spunta da Odoo la tiene tolta. Nessun prodotto si sposta.
"""
from odoo.addons.ke_amazon_sync.models.amazon_category_map import GENERIC_KEYS


def migrate(cr, version):
    cr.execute("UPDATE ke_amazon_category_map SET generic = TRUE WHERE key IN %s", (tuple(GENERIC_KEYS),))
