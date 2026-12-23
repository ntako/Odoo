import json

from odoo import models

from odoo.addons.ke_amazon_sync.services.orders_before_qty import wait_until
from odoo.addons.ke_prestashop_sync.services.sync_engine import SyncEngine as PsSyncEngine

_PS_WAIT_MINUTES = 10


class AmazonSyncLog(models.Model):
    _inherit = 'ke.amazon.sync.log'

    def _single_stock(self):
        """Scorta unica: il magazzino Amazon FBM è quello del sito."""
        fbm = self.env.company.amazon_fbm_warehouse_id
        return bool(fbm) and fbm == PsSyncEngine(self.env, None)._warehouse()

    def _after_orders_imported(self, log_rec):
        """
        Vendite FBM sul sito subito (2026-12-23, chiesto dall'utente): un ordine Amazon nuovo
        riserva la merce in Odoo, ma il sito la vedeva solo alla sync quantità dopo (fino a 30
        minuti): l'ultimo pezzo si poteva vendere due volte. Con ordini creati e scorta unica si
        accoda subito una sync quantità del sito (dopo l'import ordini PS, come il cron). Non se
        una sync completa è già in coda: partirà dopo questo import e leggerà le quantità nuove.
        """
        super()._after_orders_imported(log_rec)
        if not log_rec.products_created or not self._single_stock():
            return
        PsLog = self.env['ke.prestashop.sync.log'].sudo()
        if not PsLog._get_client(raise_on_error=False):
            return
        waiting = PsLog.search([('sync_type', '=', 'sync_stock'), ('state', '=', 'queued')])
        if waiting.filtered(lambda j: 'product_ids' not in json.loads(j.job_kwargs or '{}')):
            message = 'Sync quantità del sito già in coda: leggerà le quantità dopo questi ordini.'
        else:
            PsLog.enqueue_stock_sync()
            message = 'Accodata la sync quantità del sito (ordini nuovi).'
        self._append_log_line(log_rec, message)

    def _import_other_channel_orders(self, log_rec):
        """
        Scorta unica (sito e Amazon FBM sullo stesso magazzino): ordini PrestaShop prima
        delle quantità FBM. Passa dalla coda PS, che esegue un job alla volta, e aspetta la fine.
        Con magazzini separati non serve.
        """
        super()._import_other_channel_orders(log_rec)
        if not self._single_stock():
            return
        PsLog = self.env['ke.prestashop.sync.log'].sudo()
        if not PsLog._get_client(raise_on_error=False):
            return
        PsLog._cron_import_orders()
        finished = wait_until(self.env, lambda: not PsLog.search_count(
            [('sync_type', '=', 'import_orders'), ('state', 'in', ('queued', 'running'))], limit=1),
            max_minutes=_PS_WAIT_MINUTES)
        last = PsLog.search([('sync_type', '=', 'import_orders')], order='id desc', limit=1)
        if finished and last.state == 'done':
            message = 'Ordini PrestaShop importati.'
        else:
            message = 'ATTENZIONE: ordini PrestaShop non importati, le quantità partono lo stesso.'
        self._append_log_line(log_rec, message)
