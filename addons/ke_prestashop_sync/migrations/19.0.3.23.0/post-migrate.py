"""
Gruppi e valori delle combinazioni in italiano (2026-12-23): l'export li leggeva nella lingua di chi lo lanciava
(cron in inglese) e sul sito sono nati "Color" accanto a "Colore", "Scent", "Pieces per pack", "Water type",
"Variant". Le varianti già sul sito con un attributo o un valore che in inglese ha un altro nome si rimandano
(ps_options_dirty): il prossimo export le mette nei gruppi italiani. I gruppi inglesi rimasti vuoti su PrestaShop
si possono cancellare dal negozio.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        UPDATE product_product pp SET ps_options_dirty = TRUE
         WHERE COALESCE(pp.ps_combination_id, 0) != 0 AND NOT COALESCE(pp.ps_options_dirty, FALSE)
           AND EXISTS (
               SELECT 1 FROM product_variant_combination c
                 JOIN product_template_attribute_value ptav ON ptav.id = c.product_template_attribute_value_id
                 JOIN product_attribute pa ON pa.id = ptav.attribute_id
                 JOIN product_attribute_value pav ON pav.id = ptav.product_attribute_value_id
                WHERE c.product_product_id = pp.id
                  AND (COALESCE(pa.name->>'it_IT', pa.name->>'en_US') != pa.name->>'en_US'
                       OR COALESCE(pav.name->>'it_IT', pav.name->>'en_US') != pav.name->>'en_US'))""")
    _logger.info('Combinazioni da rimandare con i nomi in italiano: %s', cr.rowcount)
