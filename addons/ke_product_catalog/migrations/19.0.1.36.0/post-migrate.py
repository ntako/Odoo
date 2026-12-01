import json
import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.ke_product_catalog.spec_text import _fly_class, specs_from_text

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """
    Classi da mosca lette per sbaglio con le regole del 2026-12-01 mattina (1.35): "/#04" di un'esca
    ("R. FIZ JIG C01 2.5g/#04 10bx2pcs") e "#8/9kg" (amo 8, 9 kg). Si rilegge l'etichetta della variante con le
    regole nuove: se non dà più una classe, la riga diventa la misura dell'amo (se la variante non l'ha già),
    altrimenti si toglie.
    """
    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute("""
        SELECT s.id, s.product_id, s.value,
               (SELECT string_agg(COALESCE(pav.name->>'en_US', pav.name->>'it_IT'), ' ')
                  FROM product_variant_combination c
                  JOIN product_template_attribute_value ptav ON ptav.id = c.product_template_attribute_value_id
                  JOIN product_attribute_value pav ON pav.id = ptav.product_attribute_value_id
                 WHERE c.product_product_id = s.product_id)
          FROM ke_product_spec s JOIN ke_product_spec_key k ON k.id = s.key_id
         WHERE s.source = 'supplier' AND s.product_id IS NOT NULL AND k.code = 'line_rating'
           -- solo quelle lette dalla descrizione ("#7"); Pure Fishing ha le sue colonne ("5 wt", "80 - 130 lb")
           AND (s.value->>'en_US' LIKE '#%%' OR s.value->>'it_IT' LIKE '#%%')""")
    rows = cr.fetchall()
    cr.execute("SELECT id FROM ke_product_spec_key WHERE code = 'hook_size'")
    hook_key = cr.fetchone()
    moved = dropped = 0
    for spec_id, product_id, value, text in rows:
        text = text or ''
        if not text or _fly_class(text):
            continue
        hook = specs_from_text(text, ['hook_size']).get('hook_size')
        cr.execute('SELECT 1 FROM ke_product_spec WHERE product_id = %s AND key_id = %s',
                   (product_id, hook_key[0] if hook_key else 0))
        if hook and hook_key and not cr.fetchone():
            cr.execute('UPDATE ke_product_spec SET key_id = %s, value = %s::jsonb WHERE id = %s',
                       (hook_key[0], json.dumps({lang: hook[1] for lang in (value or {})} or {'en_US': hook[1]}),
                        spec_id))
            moved += 1
        else:
            cr.execute('DELETE FROM ke_product_spec WHERE id = %s', (spec_id,))
            dropped += 1
    env.invalidate_all()
    _logger.info('Classi da mosca sbagliate: %d diventate misura amo, %d tolte (su %d)', moved, dropped, len(rows))
