"""
Foto delle famiglie (2026-12-22, deciso con l'utente): finora non si associavano mai alle combinazioni (PS 8 non
restituisce l'ID dell'immagine caricata, vedi PsApiClient.upload_product_image) e sul sito ogni variante mostrava
tutte le foto. Le famiglie già sul sito si segnano da rifare: la sync immagini, a turni, toglie le loro foto e
ricarica quelle di Odoo, associate alle combinazioni. I prodotti singoli non si toccano.
"""
import logging

_log = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        UPDATE product_template t
           SET ps_image_synced = FALSE, ps_image_changed = TRUE
         WHERE t.ps_product_id > 0
           AND t.active
           AND EXISTS (SELECT 1 FROM product_product p
                        WHERE p.product_tmpl_id = t.id AND p.active AND p.ps_combination_id > 0)
    """)
    _log.info('Foto delle famiglie da rifare sul sito: %s prodotti', cr.rowcount)
