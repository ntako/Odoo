from odoo import models

from odoo.addons.ke_amazon_sync.services.orders_before_qty import wait_until
from odoo.addons.ke_prestashop_sync.services.sync_engine import SyncEngine as PsSyncEngine

_PS_WAIT_MINUTES = 10


class AmazonSyncLog(models.Model):
    _inherit = 'ke.amazon.sync.log'

    def _import_other_channel_orders(self, log_rec):
        """
        Scorta unica (sito e Amazon FBM sullo stesso magazzino): ordini PrestaShop prima
        delle quantità FBM. Passa dalla coda PS, che esegue un job alla volta, e aspetta la fine.
        Con magazzini separati non serve.
        """
        super()._import_other_channel_orders(log_rec)
        fbm = self.env.company.amazon_fbm_warehouse_id
        if not fbm or fbm != PsSyncEngine(self.env, None)._warehouse():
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
