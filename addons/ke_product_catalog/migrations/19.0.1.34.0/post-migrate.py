import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Specifiche uguali su tutte le varianti già salvate: una riga sul prodotto (2026-12-01)."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute("""SELECT product_tmpl_id FROM product_product WHERE active
                   GROUP BY product_tmpl_id HAVING count(*) > 1""")
    templates = env['product.template'].browse([r[0] for r in cr.fetchall()])
    removed = templates._ke_merge_common_specs()
    _logger.info('Specifiche uguali su tutte le varianti spostate sul prodotto: %d righe in meno (%d famiglie)',
                 removed, len(templates))
