import json
import logging
import re

from odoo import SUPERUSER_ID, api

from odoo.addons.ke_product_catalog.spec_rules import SPEC_KEYS
from odoo.addons.ke_product_catalog.spec_text import _fly_class, specs_from_text

_logger = logging.getLogger(__name__)

# "Lb 200 Pz.3", "Size 10-20 Pz.15": il numero prima di "Pz." era stato preso per i pezzi.
_PIECES_BEFORE_PZ = re.compile(r'\d\s*(?:PCS|PZ|PC)\.\s*\d', re.I)


def migrate(cr, version):
    """
    Specifiche del fornitore lette male dalla descrizione, prima delle regole di spec_text del 2026-12-01:
    - canne e mulinelli da mosca ("9'#8", "12'0/#7\"", "#2/3"): era la misura dell'amo, è la classe della
      coda → Libbraggio (line_rating) con "#8", "#7/8";
    - "Lb 200 Pz.3": pezzi 200 → 3.
    Testo: i valori degli attributi della variante (l'etichetta dal file del fornitore). Poi le specifiche
    diventate uguali su tutte le varianti vanno sul prodotto.
    """
    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute("""
        SELECT s.id, s.product_tmpl_id, s.product_id, k.code, s.value,
               (SELECT string_agg(COALESCE(pav.name->>'en_US', pav.name->>'it_IT'), ' ')
                  FROM product_variant_combination c
                  JOIN product_template_attribute_value ptav ON ptav.id = c.product_template_attribute_value_id
                  JOIN product_attribute_value pav ON pav.id = ptav.product_attribute_value_id
                 WHERE c.product_product_id = s.product_id)
          FROM ke_product_spec s JOIN ke_product_spec_key k ON k.id = s.key_id
         WHERE s.source = 'supplier' AND s.product_id IS NOT NULL AND k.code IN ('hook_size', 'pieces')""")
    rows = cr.fetchall()
    rating_key = env['ke.product.spec.key']._ensure('line_rating', SPEC_KEYS['line_rating'][1],
                                                    SPEC_KEYS['line_rating'][0])
    templates, fly, pieces = set(), 0, 0
    for spec_id, tmpl_id, product_id, code, value, text in rows:
        text = text or ''
        value = value or {}
        if code == 'hook_size':
            found = _fly_class(text)
            if not found:
                continue
            rating = '#' + found[0]
            cr.execute('SELECT 1 FROM ke_product_spec WHERE product_id = %s AND key_id = %s',
                       (product_id, rating_key.id))
            if cr.fetchone():
                cr.execute('DELETE FROM ke_product_spec WHERE id = %s', (spec_id,))
            else:
                cr.execute('UPDATE ke_product_spec SET key_id = %s, value = %s::jsonb WHERE id = %s',
                           (rating_key.id, json.dumps({lang: rating for lang in value} or {'en_US': rating}),
                            spec_id))
            fly += 1
        elif _PIECES_BEFORE_PZ.search(text):
            right = specs_from_text(text, ['pieces']).get('pieces')
            if not right or any(v == right[1] for v in value.values()):
                continue
            cr.execute('UPDATE ke_product_spec SET value = %s::jsonb WHERE id = %s',
                       (json.dumps({lang: right[1] for lang in value} or {'en_US': right[1]}), spec_id))
            pieces += 1
        else:
            continue
        templates.add(tmpl_id)
    env.invalidate_all()
    merged = env['product.template'].browse(sorted(templates))._ke_merge_common_specs() if templates else 0
    _logger.info('Specifiche dalla descrizione corrette: %d classi da mosca (erano misura amo), %d pezzi; '
                 '%d famiglie, %d righe in meno spostando sul prodotto le uguali', fly, pieces, len(templates), merged)
