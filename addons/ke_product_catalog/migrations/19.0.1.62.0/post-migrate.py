"""
Colore senza codice del fornitore (2026-12-23, deciso con l'utente su Lineaeffe Genzai Jig: "codice colore non
serve"): "500 WHITE STAR" → "WHITE STAR", "C726 MIR.GR.SIL" → "MIR.GR.SIL", "ORANGE HEAD##" → "ORANGE HEAD",
in ogni lingua. Gli import nuovi lo
tolgono già (spec_rules.parse_spec). Solo le specifiche: i valori degli attributi li rifà "Proposte di attributi".
"""
import json
import logging

from odoo.addons.ke_product_catalog.spec_rules import strip_color_code

_logger = logging.getLogger(__name__)


def strip_codes(cr):
    cr.execute("""
        SELECT s.id, s.value FROM ke_product_spec s
          JOIN ke_product_spec_key k ON k.id = s.key_id
         WHERE k.code = 'color' AND s.value IS NOT NULL""")
    changed = 0
    for spec_id, value in cr.fetchall():
        value = value or {}
        new = {lang: strip_color_code(text) or text for lang, text in value.items()}
        if new != value:
            cr.execute('UPDATE ke_product_spec SET value = %s::jsonb WHERE id = %s', [json.dumps(new), spec_id])
            changed += 1
    return changed


def migrate(cr, version):
    _logger.info('Colori senza codice del fornitore: %s specifiche', strip_codes(cr))
