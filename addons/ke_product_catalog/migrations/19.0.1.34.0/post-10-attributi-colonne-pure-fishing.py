"""
Attributi-colonna dell'import Pure Fishing dell'8/3/2026 (2026-12-01).

Quell'import ha creato 148 attributi dai nomi delle colonne del file ("Brand", "Series", "EDC Storage (6401)",
"UK Copy", "Case Dimension - Width", "Rod Action"…), tutti "nessuna variante", con un valore per prodotto: circa
1 milione di righe su ~20.000 prodotti (3.020 attivi), mai usati da altri prodotti. Non creano varianti: toglierli
non tocca nessuna variante. SQL: dall'interfaccia sarebbero ore.

Si ferma senza toccare niente se uno di quegli attributi crea varianti, ha più di un valore su un prodotto, sta in
una combinazione di varianti o in una riga d'ordine.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""SELECT id FROM product_attribute WHERE create_date::date = '2026-03-08'""")
    ids = [r[0] for r in cr.fetchall()]
    if not ids:
        return
    checks = {
        'crea varianti': "SELECT count(*) FROM product_attribute WHERE id = ANY(%s) AND create_variant != 'no_variant'",
        'più valori su un prodotto': """
            SELECT count(*) FROM product_template_attribute_line l WHERE l.attribute_id = ANY(%s)
               AND (SELECT count(*) FROM product_attribute_value_product_template_attribute_line_rel r
                     WHERE r.product_template_attribute_line_id = l.id) > 1""",
        'in combinazioni di varianti': """
            SELECT count(*) FROM product_variant_combination c
              JOIN product_template_attribute_value v ON v.id = c.product_template_attribute_value_id
             WHERE v.attribute_id = ANY(%s)""",
    }
    cr.execute("SELECT to_regclass('product_template_attribute_value_sale_order_line_rel')")
    if cr.fetchone()[0]:
        checks['in righe d\'ordine'] = """
            SELECT count(*) FROM product_template_attribute_value_sale_order_line_rel r
              JOIN product_template_attribute_value v ON v.id = r.product_template_attribute_value_id
             WHERE v.attribute_id = ANY(%s)"""
    for label, query in checks.items():
        cr.execute(query, (ids,))
        found = cr.fetchone()[0]
        if found:
            _logger.warning('Attributi dell\'8/3/2026 NON tolti: %d %s', found, label)
            return
    cr.execute("""DELETE FROM product_attribute_value_product_template_attribute_line_rel
                   WHERE product_template_attribute_line_id IN (
                         SELECT id FROM product_template_attribute_line WHERE attribute_id = ANY(%s))""", (ids,))
    cr.execute('DELETE FROM product_template_attribute_value WHERE attribute_id = ANY(%s)', (ids,))
    cr.execute('DELETE FROM product_template_attribute_line WHERE attribute_id = ANY(%s)', (ids,))
    lines = cr.rowcount
    cr.execute('DELETE FROM product_attribute_value WHERE attribute_id = ANY(%s)', (ids,))
    cr.execute('DELETE FROM product_attribute WHERE id = ANY(%s)', (ids,))
    _logger.info('Attributi-colonna dell\'import Pure Fishing dell\'8/3/2026 tolti: %d attributi, %d righe sui prodotti',
                 len(ids), lines)
