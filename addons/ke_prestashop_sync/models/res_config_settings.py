import logging

from odoo import api, fields, models
from odoo.exceptions import UserError

_log = logging.getLogger(__name__)


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    # --- Connessione ---
    ps_url = fields.Char(
        string='URL PrestaShop',
        config_parameter='ke_prestashop_sync.url',
        help='URL base del negozio (es: https://myshop.com). Senza slash finale.',
    )
    ps_api_key = fields.Char(
        string='API Key WebService',
        config_parameter='ke_prestashop_sync.api_key',
        help='Chiave generata in PrestaShop → Parametri Avanzati → WebService.',
    )
    ps_default_lang_id = fields.Integer(
        string='ID Lingua PS',
        config_parameter='ke_prestashop_sync.lang_id',
        default=1,
        help='ID della lingua di default in PrestaShop (normalmente 1).',
    )
    ps_shop_id = fields.Integer(
        string='ID Shop PS',
        config_parameter='ke_prestashop_sync.shop_id',
        default=1,
        help='ID dello shop PrestaShop usato per lo stock (multistore: 1 di default).',
    )
    ps_category_id = fields.Integer(
        string='Categoria PS di default',
        config_parameter='ke_prestashop_sync.category_id',
        default=2,
        help='ID categoria PrestaShop assegnata ai prodotti creati dall\'export.',
    )
    ps_tax_rules_group_id = fields.Integer(
        string='Gruppo regole IVA PS',
        config_parameter='ke_prestashop_sync.tax_rules_group_id',
        default=1,
        help='ID id_tax_rules_group assegnato ai prodotti creati dall\'export.',
    )

    # --- Magazzino sorgente per la sync stock ---
    ps_warehouse_id = fields.Many2one(
        'stock.warehouse',
        string='Magazzino PrestaShop',
        compute='_compute_ps_warehouse',
        inverse='_set_ps_warehouse',
        help='Magazzino Odoo da cui leggere le quantità da inviare a PS e '
             'assegnato agli ordini importati da PrestaShop.',
    )
    # Deciso con l'utente il 2026-11-05: di default si esportano solo i
    # prodotti con quantità > 0 nel magazzino selezionato. Sostituisce il
    # vecchio "filter_by_warehouse", che limitava anche la sync giacenze (un
    # prodotto andato a zero non veniva mai azzerato su PS).
    ps_export_all = fields.Boolean(
        string='Esporta anche i prodotti senza giacenza',
        config_parameter='ke_prestashop_sync.export_all',
        help='Spento (default): l\'export crea su PS solo i prodotti con disponibilità > 0 '
             'nel magazzino selezionato. Acceso: tutti i prodotti con "Sync PS attiva". '
             'Le sync di giacenze e prezzi riguardano sempre tutti i prodotti già su PS.',
    )
    # 2026-11-10: l'albero PS del negozio è più dettagliato di quello Odoo;
    # sostituire la categoria a ogni aggiornamento rimetteva i prodotti già
    # classificati sul sito in una categoria più generica.
    ps_force_category = fields.Boolean(
        string='Aggiorna la categoria dei prodotti già su PrestaShop',
        config_parameter='ke_prestashop_sync.force_category',
        help='Spento (default): la categoria si imposta sui prodotti nuovi e su quelli che su PS '
             'sono solo nella categoria predefinita; quella scelta sul sito non si tocca. '
             'Acceso: a ogni aggiornamento la categoria PS è quella della mappatura.',
    )
    ps_force_texts = fields.Boolean(
        string='Aggiorna i testi dei prodotti già su PrestaShop',
        config_parameter='ke_prestashop_sync.force_texts',
        help='Spento (default): nome, descrizioni, meta title, meta description e URL si scrivono solo '
             'quando il prodotto viene creato su PS; quelli dei prodotti già sul sito non si toccano. '
             'Acceso: a ogni aggiornamento i testi vengono da Odoo (scheda Sito web del prodotto).',
    )
    ps_family_mode = fields.Selection([
        ('combinations', 'Un prodotto per famiglia, con le combinazioni'),
        ('separate', 'Un prodotto separato per ogni variante (come il negozio oggi)'),
    ], string='Famiglie di varianti su PrestaShop', default='combinations',
        config_parameter='ke_prestashop_sync.family_mode',
        help='Come pubblicare un prodotto Odoo con varianti. Combinazioni: un prodotto PS con una '
             'combinazione per variante (i vecchi prodotti separati delle varianti si disattivano con '
             'redirect 301, salvo l\'opzione qui sotto). Prodotti separati: ogni variante è un prodotto '
             'semplice ("nome della famiglia – valori della variante"), abbinato a quello già sul '
             'negozio per riferimento o EAN.')
    ps_keep_legacy_products = fields.Boolean(
        string='Non sostituire i prodotti separati delle varianti',
        config_parameter='ke_prestashop_sync.keep_legacy_products',
        help='Spento (default): quando una famiglia viene pubblicata con le combinazioni, i prodotti PS '
             'che corrispondevano alle singole varianti (stesso riferimento o EAN) vengono disattivati '
             'con redirect 301 alla famiglia. Acceso: restano come sono (rischio di doppioni sul sito).',
    )
    ps_pricelist_id = fields.Many2one(
        'product.pricelist', string='Listino PrestaShop',
        config_parameter='ke_prestashop_sync.pricelist_id',
        help='Prezzo per il sito (IVA esclusa). Vuoto: prezzo di vendita Odoo, con il prezzo '
             'della variante dove c\'è.',
    )

    # --- Cron: sync stock ---
    ps_cron_sync_stock_active = fields.Boolean(
        string='Abilita sync automatica stock',
        compute='_compute_cron_states',
        inverse='_set_cron_sync_stock_active',
    )
    ps_sync_stock_interval = fields.Integer(
        string='Sync stock ogni (minuti)',
        compute='_compute_cron_states',
        inverse='_set_sync_stock_interval',
    )

    # --- Cron: sync prezzi ---
    ps_cron_sync_prices_active = fields.Boolean(
        string='Abilita sync automatica prezzi',
        compute='_compute_cron_states',
        inverse='_set_cron_sync_prices_active',
    )
    ps_sync_prices_interval = fields.Integer(
        string='Sync prezzi ogni (minuti)',
        compute='_compute_cron_states',
        inverse='_set_sync_prices_interval',
    )

    # --- Cron: import ordini ---
    ps_cron_import_orders_active = fields.Boolean(
        string='Abilita import automatico ordini',
        compute='_compute_cron_states',
        inverse='_set_cron_import_orders_active',
    )
    ps_import_orders_interval = fields.Integer(
        string='Import ordini ogni (minuti)',
        compute='_compute_cron_states',
        inverse='_set_import_orders_interval',
    )
    ps_import_orders_hours_back = fields.Integer(
        string='Importa ordini ultime N ore',
        config_parameter='ke_prestashop_sync.orders_hours_back',
        default=24,
    )

    ps_orders_stock_from = fields.Date(
        string='PrestaShop: scarica il magazzino dagli ordini dal',
        compute='_compute_ps_orders_stock_from', inverse='_inverse_ps_orders_stock_from',
        help='Gli ordini con data precedente si importano confermati (contano nelle analisi vendite) ma senza '
             'movimenti di magazzino: la giacenza di oggi ne tiene già conto. Vuota: tutti gli ordini muovono '
             'il magazzino.')

    def _compute_ps_orders_stock_from(self):
        value = self.env['ir.config_parameter'].sudo().get_param('ke_prestashop_sync.orders_stock_from')
        for rec in self:
            rec.ps_orders_stock_from = value or False

    def _inverse_ps_orders_stock_from(self):
        for rec in self:
            self.env['ir.config_parameter'].sudo().set_param('ke_prestashop_sync.orders_stock_from', str(rec.ps_orders_stock_from) if rec.ps_orders_stock_from else '')

    # --- Cron: sync immagini ---
    ps_cron_sync_images_active = fields.Boolean(
        string='Abilita sync automatica immagini',
        compute='_compute_cron_states',
        inverse='_set_cron_sync_images_active',
    )
    ps_sync_images_interval = fields.Integer(
        string='Sync immagini ogni (minuti)',
        compute='_compute_cron_states',
        inverse='_set_sync_images_interval',
    )

    # --- Opzioni import prodotti ---
    ps_import_update_existing = fields.Boolean(
        string='PrestaShop: aggiorna prodotti esistenti durante import',
        config_parameter='ke_prestashop_sync.import_update_existing',
        default=True,
    )
    ps_import_product_type = fields.Selection(
        string='PrestaShop: tipo prodotto Odoo',
        selection=[('consu', 'Beni'), ('service', 'Servizio')],
        config_parameter='ke_prestashop_sync.odoo_product_type',
        default='consu',
    )

    # ------------------------------------------------------------------
    # Magazzino: compute/inverse
    # ------------------------------------------------------------------

    def _compute_ps_warehouse(self):
        param = self.env['ir.config_parameter'].sudo().get_param(
            'ke_prestashop_sync.warehouse_id', '')
        warehouse = self.env['stock.warehouse'].browse(int(param)) if param else \
            self.env['stock.warehouse'].search([], limit=1)
        for rec in self:
            rec.ps_warehouse_id = warehouse

    def _set_ps_warehouse(self):
        self.env['ir.config_parameter'].sudo().set_param(
            'ke_prestashop_sync.warehouse_id',
            str(self.ps_warehouse_id.id) if self.ps_warehouse_id else '',
        )

    # ------------------------------------------------------------------
    # Cron: compute/inverse
    # ------------------------------------------------------------------

    def _get_cron(self, xml_id):
        return self.env.ref(f'ke_prestashop_sync.{xml_id}', raise_if_not_found=False)

    @api.depends()
    def _compute_cron_states(self):
        cron_stock = self._get_cron('cron_sync_stock')
        cron_prices = self._get_cron('cron_sync_prices')
        cron_orders = self._get_cron('cron_import_orders')
        cron_images = self._get_cron('cron_sync_images')
        for rec in self:
            rec.ps_cron_sync_stock_active = bool(cron_stock and cron_stock.active)
            rec.ps_cron_sync_prices_active = bool(cron_prices and cron_prices.active)
            rec.ps_cron_import_orders_active = bool(cron_orders and cron_orders.active)
            rec.ps_cron_sync_images_active = bool(cron_images and cron_images.active)
            rec.ps_sync_stock_interval = cron_stock.interval_number if cron_stock else 30
            rec.ps_sync_prices_interval = cron_prices.interval_number if cron_prices else 60
            rec.ps_import_orders_interval = cron_orders.interval_number if cron_orders else 15
            rec.ps_sync_images_interval = cron_images.interval_number if cron_images else 360

    def _set_cron_active(self, xml_id, active):
        cron = self._get_cron(xml_id)
        if cron:
            cron.sudo().active = bool(active)

    def _set_cron_interval(self, xml_id, minutes):
        cron = self._get_cron(xml_id)
        if cron and minutes and minutes > 0:
            cron.sudo().write({'interval_number': minutes, 'interval_type': 'minutes'})

    def _set_cron_sync_stock_active(self):
        self._set_cron_active('cron_sync_stock', self.ps_cron_sync_stock_active)

    def _set_cron_sync_prices_active(self):
        self._set_cron_active('cron_sync_prices', self.ps_cron_sync_prices_active)

    def _set_cron_import_orders_active(self):
        self._set_cron_active('cron_import_orders', self.ps_cron_import_orders_active)

    def _set_cron_sync_images_active(self):
        self._set_cron_active('cron_sync_images', self.ps_cron_sync_images_active)

    def _set_sync_stock_interval(self):
        self._set_cron_interval('cron_sync_stock', self.ps_sync_stock_interval)

    def _set_sync_prices_interval(self):
        self._set_cron_interval('cron_sync_prices', self.ps_sync_prices_interval)

    def _set_import_orders_interval(self):
        self._set_cron_interval('cron_import_orders', self.ps_import_orders_interval)

    def _set_sync_images_interval(self):
        self._set_cron_interval('cron_sync_images', self.ps_sync_images_interval)

    # ------------------------------------------------------------------
    # Bottoni manuali (esecuzione asincrona in thread dedicato)
    # ------------------------------------------------------------------

    def _run(self, sync_type, engine_method, label=None, **kwargs):
        log_id = self.env['ke.prestashop.sync.log'].enqueue(
            sync_type, engine_method, label=label, validate=True, **kwargs)
        return self._open_log_record(log_id)

    def action_test_connection(self):
        self._validate_credentials()
        raise UserError('Connessione a PrestaShop riuscita!')

    def action_run_sync_stock(self):
        """Come il cron: prima l'import ordini PS, poi le quantità (vedi enqueue_stock_sync)."""
        return self._open_log_record(self.env['ke.prestashop.sync.log'].enqueue_stock_sync(validate=True))

    def action_run_sync_prices(self):
        return self._run('sync_prices', 'sync_prices_to_prestashop')


    def action_run_sync_categories(self):
        """Albero categorie Odoo → PrestaShop (rami "Pubblica sul sito", 2026-11-17)."""
        return self._run('sync_categories', 'sync_category_tree')

    def action_run_sync_images(self):
        return self._run('sync_images', 'sync_images_to_prestashop')

    def action_run_sync_images_force(self):
        label = (f'Sync immagini → PS (re-upload) — '
                 f'{fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}')
        return self._run('sync_images', 'sync_images_to_prestashop',
                         label=label, force=True)

    def action_run_check_images(self):
        """Ripara immagini mancanti: foto registrate su PS ma senza file."""
        label = (f'Ripara immagini mancanti su PS — '
                 f'{fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}')
        return self._run('sync_images', 'sync_images_to_prestashop', label=label, check=True)

    def action_diagnose_ps_links(self):
        self.env.cr.execute("""
            SELECT ps_product_id, COUNT(*) AS n, array_agg(id ORDER BY id) AS odoo_ids
            FROM product_template
            WHERE ps_product_id > 0
            GROUP BY ps_product_id
            HAVING COUNT(*) > 1
            ORDER BY n DESC, ps_product_id
        """)
        rows = self.env.cr.fetchall()
        total_with_id = self.env['product.template'].search_count([('ps_product_id', '>', 0)])
        total_without_id = self.env['product.template'].search_count([('ps_product_id', '=', 0)])
        if not rows:
            msg = (
                f'Nessun ps_product_id duplicato trovato.\n'
                f'Prodotti con ps_product_id > 0: {total_with_id}\n'
                f'Prodotti con ps_product_id = 0 (da esportare): {total_without_id}'
            )
        else:
            dup_count = sum(r[1] - 1 for r in rows)
            lines = [
                f'ps_id={r[0]}  ({r[1]} prodotti Odoo → IDs: {r[2]})'
                for r in rows[:30]
            ]
            msg = (
                f'{len(rows)} ps_product_id condivisi, {dup_count} prodotti Odoo "extra".\n'
                f'Prodotti con ps_product_id > 0: {total_with_id}\n'
                f'Prodotti con ps_product_id = 0: {total_without_id}\n\n'
                + '\n'.join(lines)
                + ('\n...' if len(rows) > 30 else '')
            )
        raise UserError(msg)

    def action_reset_orphaned_ps_links(self):
        from ..services.ps_api_client import PsApiClient
        from ..services.sync_engine import SyncEngine
        self._validate_credentials()
        count = SyncEngine(self.env, PsApiClient(self.env)).reset_orphaned_ps_links()
        raise UserError(
            f'{count} prodott{"o" if count == 1 else "i"} resettati: '
            f'ps_product_id azzerato perché il prodotto non esiste più su PS. '
            f'Riesegui l\'export per ricrearli.'
        ) if count else UserError('Nessun link orfano trovato: tutti i ps_product_id sono validi.')

    def action_reset_all_ps_links(self):
        from ..services.ps_api_client import PsApiClient
        from ..services.sync_engine import SyncEngine
        n_t, n_v = SyncEngine(self.env, PsApiClient(self.env)).reset_all_ps_links()
        raise UserError(
            f'Collegamenti PrestaShop azzerati: {n_t} prodotti, {n_v} varianti.\n'
            f'Nessuna chiamata a PrestaShop è stata fatta. Esegui un export per '
            f'ricreare il catalogo.'
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _validate_credentials(self):
        from ..services.ps_api_client import PsApiClient
        try:
            PsApiClient(self.env).validate_credentials()
        except Exception as exc:
            raise UserError(str(exc)) from exc

    def _open_log_record(self, log_id):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Log sincronizzazione PrestaShop',
            'res_model': 'ke.prestashop.sync.log',
            'res_id': log_id,
            'view_mode': 'form',
            'target': 'current',
        }
