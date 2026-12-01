import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """
    Spessore di guanti e mute letto come lunghezza dalla descrizione ("5mm" → Lunghezza 0,5 cm) prima delle regole
    del 2026-12-01: si toglie la lunghezza del fornitore di una variante che ha anche lo spessore del fornitore e
    vale esattamente lo spessore (mm) diviso 10. Colori letti da "Coltello" ("tello RONIN nero"): si tolgono, li
    riscrive il prossimo arricchimento.
    """
    cr.execute("""
        DELETE FROM ke_product_spec l
         USING ke_product_spec_key kl, ke_product_spec t, ke_product_spec_key kt
         WHERE kl.id = l.key_id AND kl.code = 'length' AND l.source = 'supplier' AND l.product_id IS NOT NULL
           AND t.product_id = l.product_id AND t.key_id = kt.id AND kt.code = 'thickness' AND t.source = 'supplier'
           AND replace(split_part(COALESCE(l.value->>'en_US', l.value->>'it_IT'), ' ', 1), ',', '.')::numeric * 10
             = replace(split_part(COALESCE(t.value->>'en_US', t.value->>'it_IT'), ' ', 1), ',', '.')::numeric
           AND COALESCE(l.value->>'en_US', l.value->>'it_IT') ~ '^[0-9]+([.,][0-9]+)? cm$'
           AND COALESCE(t.value->>'en_US', t.value->>'it_IT') ~ '^[0-9]+([.,][0-9]+)? mm$'""")
    lengths = cr.rowcount
    cr.execute("""
        DELETE FROM ke_product_spec s USING ke_product_spec_key k
         WHERE k.id = s.key_id AND k.code = 'color' AND s.source = 'supplier'
           AND COALESCE(s.value->>'en_US', s.value->>'it_IT') ~* '^tell[oi] '""")
    _logger.info('Spessori letti come lunghezza tolti: %d; colori da "Coltello" tolti: %d', lengths, cr.rowcount)
