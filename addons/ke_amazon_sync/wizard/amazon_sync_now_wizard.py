from odoo import SUPERUSER_ID, models
from odoo.exceptions import AccessError, UserError

from ..services.sp_api_client import SpApiClient


class AmazonSyncNow(models.TransientModel):
    """
    "Sincronizza ora" (2026-12-18, chiesto dall'utente): le sync Amazon di tutti i giorni
    anche per chi gestisce il magazzino senza essere amministratore (le Impostazioni di
    Odoo sono solo per gli amministratori). Full Import e operazioni rare restano lì.
    """
    _name = 'ke.amazon.sync.now'
    _description = 'Sincronizza ora con Amazon'

    def _log_model(self):
        """
        Registro sincronizzazioni con l'utente di sistema, come le azioni pianificate: la sync
        non dipende dai permessi (né diventa venditore degli ordini) di chi preme il pulsante.
        """
        if not self.env.user.has_group('stock.group_stock_manager'):
            raise AccessError('Solo chi è amministratore del Magazzino può avviare le sincronizzazioni.')
        try:
            SpApiClient(self.env).validate_credentials()
        except ValueError as exc:
            raise UserError(str(exc)) from exc
        return self.env['ke.amazon.sync.log'].with_user(SUPERUSER_ID)

    def action_orders(self):
        return self._log_model().action_start_import_orders(
            name_prefix=f'Import Ordini Amazon ({self.env.user.name})', incremental=True)

    def action_fba(self):
        return self._log_model().action_start_sync_fba_quantities(
            name_prefix=f'Sync Giacenze FBA ({self.env.user.name})')

    def action_fbm_qty(self):
        return self._log_model().action_start_price_qty(
            f'Quantità FBM ({self.env.user.name})', only_qty=True)
