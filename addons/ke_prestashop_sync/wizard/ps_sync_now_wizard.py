from odoo import models


class PsSyncNow(models.TransientModel):
    """
    "Sincronizza ora" (2026-12-18, chiesto dall'utente): ordini e quantità del sito anche per
    chi gestisce il magazzino senza essere amministratore. Solo accodati: li esegue la coda.
    """
    _name = 'ke.ps.sync.now'
    _description = 'Sincronizza ora con PrestaShop'

    def _open_log(self, log_id):
        action = {
            'type': 'ir.actions.act_window', 'name': 'Log sincronizzazioni PrestaShop',
            'res_model': 'ke.prestashop.sync.log', 'view_mode': 'list,form', 'target': 'current',
        }
        # 0 = ce n'era già una in coda o in corso: si apre l'elenco.
        return {**action, 'view_mode': 'form', 'res_id': log_id} if log_id else action

    def action_orders(self):
        Log = self.env['ke.prestashop.sync.log']
        Log._cron_import_orders(validate=True)
        return self._open_log(Log.search([('sync_type', '=', 'import_orders')], order='id desc', limit=1).id)

    def action_stock(self):
        return self._open_log(self.env['ke.prestashop.sync.log'].enqueue_stock_sync(
            validate=True, skip_if_pending=True))
