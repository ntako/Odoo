"""
Fonti del costo separate (2026-11-29). I costi "Manuale / magazzino" di prima si dividono:
- "Scritto a mano": l'ultima modifica del costo è isolata (meno di 20 modifiche nello stesso minuto: un import ne
  scrive centinaia) e dal 24/11/2026 in poi, quando la fonte è nata;
- "File del magazzino": tutti gli altri. Fino a oggi l'unico import che scriveva "Manuale" era il file "Giacenze e
  costi", che segnava così anche i costi uguali al suo (confermati): anche quelli copiati dal Full Import Amazon il
  10/11 e quelli già presenti prima dello storico.
Costi senza fonte copiati dal Full Import Amazon (messaggio "Costo d'acquisto copiato" sul doppione archiviato, con
lo stesso costo della variante): "Full Import Amazon".
"""
import logging
import re

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        WITH last AS (
            SELECT DISTINCT ON (product_id) product_id, date
              FROM product_value WHERE move_id IS NULL AND date >= '2000-01-01'
             ORDER BY product_id, date DESC, id DESC),
        minute AS (
            SELECT date_trunc('minute', date) AS m, count(*) AS n FROM product_value WHERE move_id IS NULL GROUP BY 1)
        UPDATE product_product pp SET ke_cost_source = 'manual'
          FROM last JOIN minute ON minute.m = date_trunc('minute', last.date)
         WHERE last.product_id = pp.id AND pp.ke_cost_source = 'manual'
           AND minute.n < 20 AND last.date >= '2026-11-24'
     RETURNING pp.id""")
    hand = {r[0] for r in cr.fetchall()}
    cr.execute("UPDATE product_product SET ke_cost_source = 'warehouse' WHERE ke_cost_source = 'manual' AND NOT (id = ANY(%s))",
               (list(hand) or [0],))
    warehouse = cr.rowcount
    amazon = 0
    cr.execute("SELECT body FROM mail_message WHERE body ILIKE %s", ("%Costo d'acquisto copiato%",))
    for (body,) in cr.fetchall():
        text = re.sub(r'<[^>]+>', '', body or '')
        code = re.search(r'unito nella variante (\S+) della famiglia', text)
        cost = re.search(r"Costo d'acquisto copiato: (\d+(?:\.\d+)?)", text)   # "3.5." a fine frase
        if not (code and cost):
            continue
        cr.execute("""UPDATE product_product SET ke_cost_source = 'amazon'
                       WHERE default_code = %s AND ke_cost_source IS NULL
                         AND abs(COALESCE((standard_price->>'1')::numeric, 0) - %s) < 0.0001""",
                   (code.group(1), float(cost.group(1))))
        amazon += cr.rowcount
    _logger.info('Fonti del costo separate: %d scritti a mano, %d file del magazzino, %d Full Import Amazon',
                 len(hand), warehouse, amazon)
