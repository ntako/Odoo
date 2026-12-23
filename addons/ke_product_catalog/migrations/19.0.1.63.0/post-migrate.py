"""
Aroma → "Gusto" (2026-12-23, utente: per esche e pasture si dice gusto), "Sabor" in spagnolo: la specifica "scent"
e il suo attributo delle varianti. Sul sito il gruppo diventa "Gusto" al prossimo export (ke_prestashop_sync rimanda
le combinazioni con un nome diverso in inglese).
"""
import json
import logging

_logger = logging.getLogger(__name__)


def rename_scent(cr):
    names = json.dumps({'it_IT': 'Gusto', 'es_ES': 'Sabor'})
    cr.execute("UPDATE ke_product_spec_key SET name = name || %s::jsonb WHERE code = 'scent'", [names])
    cr.execute("UPDATE product_attribute SET name = name || %s::jsonb WHERE ke_spec_code = 'scent'", [names])
    return cr.rowcount


def migrate(cr, version):
    _logger.info('Aroma → Gusto: %s attributi', rename_scent(cr))
