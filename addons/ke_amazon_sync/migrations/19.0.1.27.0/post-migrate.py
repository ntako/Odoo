"""
Vecchi cron a turni (2026-12-22): import completo, ordini, riconciliazione, resi e FNSKU girano su
thread di background da tempo. Prima i loro record ir.cron si cancellavano con <delete> in
data/ir_cron.xml, che a ogni aggiornamento scriveva un avviso con traceback perché non c'erano più.
Qui si cancellano solo se ci sono ancora, in silenzio.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

OLD_CRONS = (
    'cron_full_import_chunk',
    'cron_import_orders_chunk',
    'cron_reconcile_chunk',
    'cron_returns_chunk',
    'cron_fnsku_import_chunk',
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for name in OLD_CRONS:
        cron = env.ref(f'ke_amazon_sync.{name}', raise_if_not_found=False)
        if cron:
            cron.unlink()
            _logger.info("Cancellato il vecchio cron %s", name)
