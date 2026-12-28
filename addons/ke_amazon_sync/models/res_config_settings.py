import threading
import logging
from datetime import datetime

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..services.fbm_quantity import SAFETY_PARAM, safety_qty

_log = logging.getLogger(__name__)

_DEF_MARKETPLACE_ID = 'APJ6JRA9NG5V4'  # ID pubblico del marketplace IT, non un segreto


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    # --- Credenziali SP-API ---
    # Nessun default hardcoded: i parametri vengono creati vuoti all'installazione
    # (data/default_credentials.xml) e vanno compilati dall'utente in questa
    # schermata. Non inserire mai qui valori reali di refresh token/secret.
    amazon_refresh_token = fields.Char(
        string='Refresh Token',
        config_parameter='ke_amazon_sync.refresh_token',
    )
    amazon_lwa_app_id = fields.Char(
        string='LWA App ID',
        config_parameter='ke_amazon_sync.lwa_app_id',
    )
    amazon_lwa_client_secret = fields.Char(
        string='LWA Client Secret',
        config_parameter='ke_amazon_sync.lwa_client_secret',
    )
    amazon_seller_id = fields.Char(
        string='Seller ID (Merchant Token)',
        config_parameter='ke_amazon_sync.seller_id',
    )
    amazon_marketplace_id = fields.Char(
        string='Marketplace ID',
        config_parameter='ke_amazon_sync.marketplace_id',
        default=_DEF_MARKETPLACE_ID,
        help='IT=APJ6JRA9NG5V4, DE=A1PA6795UKMFR9, ES=A1RKKUPIHCS9HS, '
             'FR=A13V1IB3VIYZZH, UK=A1F83G8C2ARO7P, US=ATVPDKIKX0DER',
    )
    amazon_locale = fields.Char(
        string='Lingua catalogo',
        config_parameter='ke_amazon_sync.locale',
        default='it_IT',
        help='Codice lingua per descrizioni/bullet points: it_IT, en_GB, de_DE, fr_FR, es_ES',
    )
    amazon_product_type = fields.Selection(
        string='Tipo prodotto Odoo',
        selection=[('consu', 'Beni'), ('service', 'Servizio'), ('combo', 'Combo')],
        config_parameter='ke_amazon_sync.odoo_product_type',
        default='consu',
        help='Tipo da assegnare ai prodotti creati tramite import Amazon',
    )

    # --- Limiti import ---
    amazon_max_products = fields.Integer(
        string='Limite prodotti per import',
        config_parameter='ke_amazon_sync.max_products',
        default=0,
        help='Numero massimo di prodotti da importare durante un import completo (per test). '
             '0 = nessun limite.',
    )
    amazon_import_update_existing = fields.Boolean(
        string='Aggiorna prodotti esistenti durante import',
        config_parameter='ke_amazon_sync.import_update_existing_default',
        default=True,
        help='Se attivo, durante l\'import completo aggiorna anche i prodotti già presenti in Odoo. Spento non basta '
             'a lasciarli intatti: per quello c\'è "Non modificare i prodotti già presenti" nel Full Import.',
    )

    # --- Etichette FNSKU: stampa di rete (ZPL) al posto del PDF ---
    # Letti da ke.amazon.print.station._get_configured_station(), usato dai
    # due wizard di stampa (amazon_fba_prep_wizard, amazon_fba_standalone_
    # label_wizard). Disattivo di default: comportamento invariato (PDF dal
    # browser) finché qualcuno non attiva esplicitamente la stampa di rete
    # E sceglie una postazione — vedi TASK.md "Agente di stampa Windows".
    amazon_fnsku_label_source = fields.Selection(
        [('odoo', 'Generata in Odoo'), ('amazon', 'Scaricata da Amazon')],
        string='Etichette FNSKU (PDF)',
        config_parameter='ke_amazon_sync.fnsku_label_source',
        default='odoo',
        help="'Scaricata da Amazon': il PDF lo genera Amazon (createMarketplaceItemLabels) "
             "nel formato della sua etichetta, una chiamata per stampa, serve la connessione. "
             "'Generata in Odoo': come sempre, anche offline. Non vale per la stampa di rete "
             "(ZPL), che resta generata in Odoo.",
    )
    amazon_zpl_printing_enabled = fields.Boolean(
        string='Usa stampa di rete (ZPL)',
        config_parameter='ke_amazon_sync.zpl_printing_enabled',
        default=False,
        help="Se attivo, le etichette FNSKU (stampa autonoma e da spedizione FBA) vengono "
             "accodate per l'agente di stampa Windows sulla postazione sotto, invece di "
             "generare il PDF da stampare dal browser. Richiede l'agente collegato e "
             "funzionante sulla postazione scelta — se non c'è, le etichette resteranno "
             "in coda senza mai stamparsi.",
    )
    amazon_safe_mode = fields.Boolean(
        string='Modalità sicura',
        help='Attiva: nessuna modifica su Amazon da Odoo (prezzi, quantità, pubblicazione, piani '
             'inbound FBA); i pulsanti che scrivono sono nascosti. Le letture restano libere.',
    )
    amazon_default_categ_id = fields.Many2one(
        'product.category',
        string='Categoria predefinita',
        config_parameter='ke_amazon_sync.default_categ_id',
        help='Categoria dei prodotti la cui categoria Amazon non ha una corrispondenza (es. "Altro / Da classificare"). '
             'Vuota: "Tutti".',
    )
    amazon_zpl_default_station_id = fields.Many2one(
        'ke.amazon.print.station',
        string='Postazione di stampa predefinita',
        config_parameter='ke_amazon_sync.zpl_default_station_id',
        help='Postazione a cui vengono accodate le etichette quando "Usa stampa di rete" è attivo.',
    )

    # --- Controllo nuovi prodotti: cron + intervallo ---
    amazon_cron_check_active = fields.Boolean(
        string='Abilita controllo automatico',
        compute='_compute_cron_states',
        inverse='_set_cron_check_active',
        help='Se attivo, controlla ogni N ore se i nuovi prodotti Odoo sono presenti su Amazon.',
    )
    amazon_sync_check_interval = fields.Integer(
        string='Controllo ogni (ore)',
        config_parameter='ke_amazon_sync.check_interval_hours',
        default=24,
    )

    # --- Import dei prodotti mancanti (2026-12-21): cron + intervallo ---
    amazon_cron_missing_active = fields.Boolean(
        string='Abilita import automatico dei mancanti',
        compute='_compute_cron_states',
        inverse='_set_cron_missing_active',
        help='Se attivo, importa ogni N ore i prodotti presenti su Amazon ma non in Odoo.',
    )
    amazon_import_missing_interval = fields.Integer(
        string='Import ogni (ore)',
        config_parameter='ke_amazon_sync.import_missing_interval_hours',
        default=24,
    )

    # --- Sync prezzi/quantità: cron + intervallo ---
    amazon_cron_price_qty_active = fields.Boolean(
        string='Abilita sync automatica',
        compute='_compute_cron_states',
        inverse='_set_cron_price_qty_active',
        help='Se attivo, aggiorna prezzi e quantità su Amazon ogni N minuti.',
    )
    amazon_sync_price_qty_interval = fields.Integer(
        string='Ogni (minuti)',
        config_parameter='ke_amazon_sync.price_qty_interval_minutes',
        default=60,
    )

    # --- Solo quantità FBM: cron + intervallo (2026-12-18) ---
    amazon_cron_fbm_qty_active = fields.Boolean(
        string='Abilita invio automatico quantità FBM',
        compute='_compute_cron_states',
        inverse='_set_cron_fbm_qty_active',
        help='Se attivo, invia ad Amazon ogni N minuti le sole quantità FBM. I prezzi non '
             'vengono toccati: può stare acceso insieme alla riconciliazione automatica.',
    )
    amazon_sync_fbm_qty_interval = fields.Integer(
        string='Quantità FBM ogni (minuti)',
        config_parameter='ke_amazon_sync.fbm_qty_interval_minutes',
        default=60,
    )

    # --- Riconciliazione store: cron + intervallo ---
    amazon_cron_reconcile_active = fields.Boolean(
        string='Abilita riconciliazione automatica',
        compute='_compute_cron_states',
        inverse='_set_cron_reconcile_active',
        help='Confronta periodicamente i prodotti Odoo con i listing attivi sul tuo store Amazon.',
    )
    amazon_sync_reconcile_interval = fields.Integer(
        string='Riconciliazione ogni (ore)',
        config_parameter='ke_amazon_sync.reconcile_interval_hours',
        default=24,
    )

    # --- Giacenze FBA: cron + intervallo (2026-11-27) ---
    amazon_cron_fba_active = fields.Boolean(
        string='Abilita sync automatica giacenze FBA',
        compute='_compute_cron_states',
        inverse='_set_cron_fba_active',
        help='Se attivo, legge ogni N ore l\'inventario FBA da Amazon (sola lettura) e aggiorna '
             'il magazzino FBA, le quantità delle inserzioni FBA e l\'FBA usato.',
    )
    amazon_sync_fba_interval = fields.Integer(
        string='Giacenze FBA ogni (ore)',
        config_parameter='ke_amazon_sync.fba_interval_hours',
        default=6,
    )

    # Compute/inverse e non config_parameter: Odoo non salva lo 0 di un intero e tornerebbe il predefinito.
    amazon_fbm_safety_qty = fields.Integer(
        string='Margine di sicurezza FBM',
        compute='_compute_amazon_fbm_safety_qty', inverse='_inverse_amazon_fbm_safety_qty',
        help='Pezzi da non mettere in vendita su Amazon FBM: ad Amazon va la giacenza del magazzino FBM meno '
             'i pezzi riservati agli ordini da spedire, meno questo margine. 0 = nessun margine.')

    @api.depends()
    def _compute_amazon_fbm_safety_qty(self):
        for rec in self:
            rec.amazon_fbm_safety_qty = safety_qty(self.env)

    def _inverse_amazon_fbm_safety_qty(self):
        for rec in self:
            self.env['ir.config_parameter'].sudo().set_param(SAFETY_PARAM, str(max(rec.amazon_fbm_safety_qty, 0)))

    # --- Ordini ---
    amazon_orders_days_back = fields.Integer(
        string='Giorni da importare',
        config_parameter='ke_amazon_sync.orders_days_back',
        default=30,
        help='Numero di giorni nel passato da cui recuperare gli ordini Amazon ad ogni import.',
    )
    amazon_orders_stock_from = fields.Date(
        string='Scarica il magazzino dagli ordini dal',
        compute='_compute_amazon_orders_stock_from', inverse='_inverse_amazon_orders_stock_from',
        help='Gli ordini con data precedente si importano confermati (contano nelle analisi vendite) ma senza '
             'movimenti di magazzino: la giacenza di oggi ne tiene già conto. Vuota: tutti gli ordini muovono '
             'il magazzino.')

    def _compute_amazon_orders_stock_from(self):
        value = self.env['ir.config_parameter'].sudo().get_param('ke_amazon_sync.orders_stock_from')
        for rec in self:
            rec.amazon_orders_stock_from = value or False

    def _inverse_amazon_orders_stock_from(self):
        for rec in self:
            self.env['ir.config_parameter'].sudo().set_param('ke_amazon_sync.orders_stock_from', str(rec.amazon_orders_stock_from) if rec.amazon_orders_stock_from else '')

    amazon_default_vat_rate = fields.Float(
        string='Aliquota IVA predefinita (%)',
        config_parameter='ke_amazon_sync.default_vat_rate',
        default=22.0,
        help='Aliquota IVA usata per calcolare il prezzo netto dai prezzi lordi Amazon '
             '(IT: 22, DE: 19, FR: 20, ES: 21). '
             'Usata solo per il prezzo listino dei prodotti importati: '
             'per le righe ordine viene usata l\'imposta esatta restituita da Amazon.',
    )

    # ------------------------------------------------------------------
    # Computed: legge/scrive active dei cron direttamente
    # ------------------------------------------------------------------

    def _get_cron(self, xml_id):
        return self.env.ref(f'ke_amazon_sync.{xml_id}', raise_if_not_found=False)

    @api.depends()
    def _compute_cron_states(self):
        cron_check = self._get_cron('cron_check_new_products')
        cron_missing = self._get_cron('cron_import_missing')
        cron_pq = self._get_cron('cron_sync_prices_quantities')
        cron_fbm = self._get_cron('cron_sync_fbm_quantities')
        cron_rec = self._get_cron('cron_reconcile_store')
        cron_fba = self._get_cron('cron_sync_fba_quantities')
        for rec in self:
            rec.amazon_cron_check_active = cron_check.active if cron_check else False
            rec.amazon_cron_missing_active = cron_missing.active if cron_missing else False
            rec.amazon_cron_price_qty_active = cron_pq.active if cron_pq else False
            rec.amazon_cron_fbm_qty_active = cron_fbm.active if cron_fbm else False
            rec.amazon_cron_reconcile_active = cron_rec.active if cron_rec else False
            rec.amazon_cron_fba_active = cron_fba.active if cron_fba else False

    def _set_cron_check_active(self):
        cron = self._get_cron('cron_check_new_products')
        if cron:
            cron.sudo().active = self.amazon_cron_check_active

    def _set_cron_missing_active(self):
        cron = self._get_cron('cron_import_missing')
        if cron:
            cron.sudo().active = self.amazon_cron_missing_active

    def _set_cron_price_qty_active(self):
        cron = self._get_cron('cron_sync_prices_quantities')
        if cron:
            cron.sudo().active = self.amazon_cron_price_qty_active

    def _set_cron_fbm_qty_active(self):
        cron = self._get_cron('cron_sync_fbm_quantities')
        if cron:
            cron.sudo().active = self.amazon_cron_fbm_qty_active

    def _set_cron_reconcile_active(self):
        cron = self._get_cron('cron_reconcile_store')
        if cron:
            cron.sudo().active = self.amazon_cron_reconcile_active

    def _set_cron_fba_active(self):
        cron = self._get_cron('cron_sync_fba_quantities')
        if cron:
            cron.sudo().active = self.amazon_cron_fba_active

    # Riconciliazione e sync prezzi/quantità vanno in direzioni opposte sugli
    # stessi prezzi: la prima li legge da Amazon, la seconda li scrive su Amazon.
    # Insieme non si sa più chi comanda (2026-11-27): una sola alla volta.
    @api.onchange('amazon_cron_reconcile_active')
    def _onchange_reconcile_excludes_price_qty(self):
        if self.amazon_cron_reconcile_active and self.amazon_cron_price_qty_active:
            self.amazon_cron_price_qty_active = False
            return {'warning': {
                'title': 'Sync prezzi e quantità disattivata',
                'message': 'La riconciliazione legge prezzi e quantità da Amazon; la sync prezzi e '
                           'quantità li scrive su Amazon. Insieme si contraddirebbero: ho tolto la '
                           'spunta alla sync prezzi e quantità.',
            }}

    @api.onchange('amazon_cron_price_qty_active')
    def _onchange_price_qty_excludes_reconcile(self):
        if self.amazon_cron_price_qty_active and self.amazon_cron_reconcile_active:
            self.amazon_cron_reconcile_active = False
            return {'warning': {
                'title': 'Riconciliazione automatica disattivata',
                'message': 'La sync prezzi e quantità scrive su Amazon prezzi e quantità di Odoo; la '
                           'riconciliazione li rilegge da Amazon. Insieme si contraddirebbero: ho '
                           'tolto la spunta alla riconciliazione automatica.',
            }}

    # Gli intervalli "ogni N ore/minuti" erano salvati ma mai applicati ai
    # cron (restavano quelli del file XML): ora li scrive set_values.
    CRON_INTERVALS = (
        ('cron_check_new_products', 'amazon_sync_check_interval', 'hours'),
        ('cron_import_missing', 'amazon_import_missing_interval', 'hours'),
        ('cron_sync_prices_quantities', 'amazon_sync_price_qty_interval', 'minutes'),
        ('cron_sync_fbm_quantities', 'amazon_sync_fbm_qty_interval', 'minutes'),
        ('cron_reconcile_store', 'amazon_sync_reconcile_interval', 'hours'),
        ('cron_sync_fba_quantities', 'amazon_sync_fba_interval', 'hours'),
    )

    def _apply_cron_intervals(self):
        for xml_id, field_name, unit in self.CRON_INTERVALS:
            cron = self._get_cron(xml_id)
            number = self[field_name]
            if cron and number and number > 0 and (
                    cron.interval_number != number or cron.interval_type != unit):
                cron.sudo().write({'interval_number': number, 'interval_type': unit})

    # ------------------------------------------------------------------
    # Magazzini
    # ------------------------------------------------------------------

    def action_open_company_amazon(self):
        """Apre il form dell'azienda corrente sul tab Amazon per configurare i magazzini."""
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'res.company',
            'res_id': self.env.company.id,
            'view_mode': 'form',
            'target': 'current',
        }

    # ------------------------------------------------------------------
    # Trigger manuali
    # ------------------------------------------------------------------

    def action_run_check_new_products(self):
        """Avvia manualmente la funzione 2 in background e apre il log."""
        self._validate_credentials()
        log_rec = self.env['ke.amazon.sync.log'].create({
            'name': f'Controllo nuovi prodotti (manuale) — {datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'check_new',
            'state': 'running',
            'start_date': datetime.now(),
        })
        self.env.cr.commit()
        self._start_thread('_thread_check_new', log_rec.id)
        return self._open_log_action()

    def action_run_sync_prices_quantities(self):
        """Avvia manualmente la funzione 3 in background e apre il log."""
        self._validate_credentials()
        self.env['ke.amazon.sync.log'].action_start_price_qty('Sync prezzi/quantità (manuale)')
        return self._open_log_action()

    def action_run_sync_fbm_quantities(self):
        """Stesso invio delle sole quantità FBM di "Sincronizza ora", dalle impostazioni."""
        self._validate_credentials()
        return self.env['ke.amazon.sync.log'].action_start_price_qty(
            'Quantità FBM (manuale)', only_qty=True)

    def action_run_reconcile_store(self):
        """
        Avvia manualmente la riconciliazione store via Reports API (nessun limite di
        prodotti) e apre il log. Usa lo stesso meccanismo del cron automatico
        (report completo) invece della Listings API, limitata a ~1000 prodotti.
        """
        self._validate_credentials()
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.reconcile_state') == 'running':
            raise UserError('Una riconciliazione è già in corso. Controlla il log sincronizzazioni.')
        SyncLog = self.env['ke.amazon.sync.log']
        other = SyncLog._other_running_sync('reconcile_state')
        if other:
            raise UserError(SyncLog._busy_message('Riconciliazione non avviata', other))
        log_rec = self.env['ke.amazon.sync.log'].action_start_reconcile(
            name_prefix='Riconciliazione store (manuale)'
        )
        if not log_rec:
            raise UserError(
                'Impossibile avviare la riconciliazione: verifica le credenziali SP-API oppure '
                'attiva almeno un marketplace (Impostazioni → Amazon → "Rileva marketplace attivi").'
            )
        return {
            'type': 'ir.actions.act_window',
            'name': 'Log Riconciliazione Amazon',
            'res_model': 'ke.amazon.sync.log',
            'res_id': log_rec.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_run_sync_fba_quantities(self):
        """Stessa "Sincronizza giacenze FBA" del menu, dalle impostazioni."""
        self._validate_credentials()
        return self.env['ke.amazon.sync.log'].action_start_sync_fba_quantities(
            name_prefix='Sync Giacenze FBA (manuale)')

    def action_run_seed_fbm_stock(self):
        """
        Operazione una tantum: imposta la giacenza dei prodotti FBM nel magazzino
        FBM configurato usando x_amazon_qty (quantità dichiarata su Amazon, già
        salvata a ogni sync). Non richiede credenziali SP-API: è un'operazione
        interna, nessuna chiamata ad Amazon.
        """
        log_rec = self.env['ke.amazon.sync.log'].create({
            'name': f'Recupero Giacenza FBM da Amazon — {datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'seed_fbm_stock',
            'state': 'running',
            'start_date': datetime.now(),
        })
        self.env.cr.commit()
        self._start_thread('_thread_seed_fbm_stock', log_rec.id)
        return self._open_log_action()

    def action_assign_brands(self):
        """Marca di catalogo dalla marca Amazon per tutti i prodotti (SyncEngine.assign_brands_from_amazon)."""
        from ..services.sync_engine import SyncEngine
        updated = SyncEngine(self.env, None).assign_brands_from_amazon()
        to_review = self.env['ke.product.brand'].search_count([('to_review', '=', True)])
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'title': 'Marche', 'type': 'success', 'sticky': False,
                'message': f'Prodotti aggiornati: {updated}. Marche da verificare: {to_review} '
                           f'(Magazzino → Configurazione → Marche).',
            },
        }

    @api.model
    def get_values(self):
        from ..services.sp_api_client import amazon_writes_enabled
        res = super().get_values()
        res['amazon_safe_mode'] = not amazon_writes_enabled(self.env)
        return res

    def set_values(self):
        from ..services.sp_api_client import WRITES_ENABLED_PARAM
        if self.amazon_cron_reconcile_active and self.amazon_cron_price_qty_active:
            # L'onchange toglie già l'altra spunta; questo vale se si salva in altro modo.
            raise UserError('Riconciliazione automatica e sync automatica prezzi e quantità non '
                            'possono essere attive insieme: una legge i prezzi da Amazon, l\'altra '
                            'li scrive su Amazon. Togli una delle due spunte.')
        super().set_values()
        self._apply_cron_intervals()
        # Salvato come "scritture abilitate": un parametro assente (DB appena
        # ripristinato) vuol dire modalità sicura attiva.
        self.env['ir.config_parameter'].sudo().set_param(
            WRITES_ENABLED_PARAM, 'False' if self.amazon_safe_mode else 'True')

    def action_assign_categories(self):
        """Categoria Odoo dalla corrispondenza della categoria Amazon (services/category_map.py)."""
        from ..services.category_map import CategoryMapper
        moved = CategoryMapper(self.env).assign()
        unmapped = self.env['ke.amazon.category.map'].search_count([('categ_id', '=', False), ('generic', '=', False)])
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'title': 'Categorie', 'type': 'success', 'sticky': False,
                'message': f'Prodotti spostati: {moved}. Categorie Amazon da mappare: {unmapped} '
                           f'(Amazon → Catalogo e prezzi → Corrispondenze categorie).',
            },
        }

    def action_recompute_family_names(self):
        """
        Ricalcola il nome delle famiglie in ogni lingua dei marketplace attivi
        dai titoli Amazon delle varianti (SyncEngine.recompute_family_names).
        Nessuna chiamata Amazon, solo dati già salvati: gira subito, senza log.
        """
        from ..services.sync_engine import SyncEngine
        updated = SyncEngine(self.env, None).recompute_family_names()
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'title': 'Nomi famiglie', 'type': 'success', 'sticky': False,
                'message': f'Nomi aggiornati: {updated} (famiglia × lingua). Restano invariati '
                           f'i nomi scelti a mano.',
            },
        }

    def action_run_recover_renamed_families(self):
        """
        Operazione di recupero: rilegge l'ultimo Full Import con un log
        salvato e ripara le famiglie che Amazon ha solo rinominato (stesso
        gruppo di figli, nuovo parent ASIN) — non tocca famiglie divise o
        unite, serve una decisione reale su come ristrutturare i dati. Vedi
        SyncEngine.recover_renamed_family_parent_asin. Nessuna chiamata
        Amazon: lavora solo sul testo del log già salvato.
        """
        source_log = self.env['ke.amazon.sync.log'].search(
            [('sync_type', '=', 'full_import'), ('log_lines', '!=', False)],
            order='id desc', limit=1,
        )
        if not source_log:
            raise UserError('Nessun Full Import con un log trovato.')
        log_rec = self.env['ke.amazon.sync.log'].create({
            'name': f'Ripara famiglie rinominate — {datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'recover_renamed_families',
            'state': 'running',
            'start_date': datetime.now(),
            'parent_log_id': source_log.id,
        })
        self.env.cr.commit()
        self._start_thread('_thread_recover_renamed_families', log_rec.id)
        return self._open_log_action()

    def action_migrate_to_amazon_listings(self):
        """
        Operazione una tantum (fase 1 multi-marketplace, vedi TASK.md): crea una
        riga ke.amazon.listing per ogni prodotto con x_amazon_sku, sul marketplace
        oggi configurato (Marketplace ID qui sopra). Non tocca né rimuove i campi
        x_amazon_* originali — sync_engine.py e le viste esistenti continuano a
        usarli finché non vengono riscritti in una fase successiva. Operazione
        interna, nessuna chiamata ad Amazon, sicura da rilanciare più volte
        (salta i prodotti già migrati per quel marketplace).
        """
        mp_code = self.env['ir.config_parameter'].sudo().get_param(
            'ke_amazon_sync.marketplace_id') or _DEF_MARKETPLACE_ID
        marketplace = self.env['ke.amazon.marketplace'].search(
            [('marketplace_id', '=', mp_code)], limit=1)
        if not marketplace:
            raise UserError(
                f'Nessun marketplace configurato con Marketplace ID "{mp_code}" '
                f'(Amazon → Configurazione → Marketplace). Aggiungilo prima di migrare.'
            )

        Listing = self.env['ke.amazon.listing']
        products = self.env['product.template'].search([('x_amazon_sku', '!=', False)])
        # ke.amazon.listing.product_id è scoped per VARIANTE (vedi
        # amazon_listing.py) — questi sono tutti prodotti semplici
        # (x_amazon_sku su product.template è scritto solo per quelli, mai
        # per famiglie), quindi la variante è sempre l'unica del template.
        variant_by_tmpl_id = {p.id: p.product_variant_id.id for p in products}
        already_ids = set(Listing.search([
            ('marketplace_id', '=', marketplace.id),
            ('product_id', 'in', list(variant_by_tmpl_id.values())),
        ]).mapped('product_id').ids)

        vals_list = [
            {
                'product_id': variant_by_tmpl_id[product.id],
                'marketplace_id': marketplace.id,
                'sku': product.x_amazon_sku,
                'asin': product.x_amazon_asin,
                'fnsku': product.x_amazon_fnsku,
                'product_type': product.x_amazon_product_type,
                'status': product.x_amazon_status,
                'fulfillment': product.x_amazon_fulfillment,
                'price': product.x_amazon_price,
                'qty': product.x_amazon_qty,
                'category': product.x_amazon_category,
                'browse_node_id': product.x_amazon_browse_node_id,
                'condition': product.x_amazon_condition,
                'publish_state': product.x_amazon_publish_state,
                'publish_error': product.x_amazon_publish_error,
                'found_by_manufacturer': product.x_amazon_found_by_manufacturer,
                'sync_price': product.x_amazon_sync_price,
                'sync_qty': product.x_amazon_sync_qty,
                'last_sync': product.x_amazon_last_sync,
                'sync_error': product.x_amazon_sync_error,
            }
            for product in products if variant_by_tmpl_id[product.id] not in already_ids
        ]
        if vals_list:
            Listing.create(vals_list)
        self.env.cr.commit()

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Migrazione multi-marketplace completata',
                'message': (
                    f'{len(vals_list)} inserzioni create su "{marketplace.name}", '
                    f'{len(already_ids)} già presenti (saltate).'
                ),
                'sticky': True,
                'type': 'success',
            },
        }

    def action_set_pooled_fba_warehouse_on_marketplaces(self):
        """
        Operazione una tantum: imposta esplicitamente il Magazzino FBA
        aziendale (questa pagina) su ogni marketplace ATTIVO che ha ancora
        'Magazzino FBA' vuoto — così l'appartenenza al pool si legge dal
        magazzino condiviso stesso (vedi ke.amazon.marketplace.is_fba_pooled),
        non da una convenzione implicita "vuoto = pool EU". Non cambia il
        comportamento di oggi (get_fba_warehouse() già ricadeva sullo stesso
        valore aziendale per i marketplace vuoti): rende solo esplicito ciò
        che prima era implicito, per chiarezza futura quando un marketplace
        dovesse entrare/uscire dal pool. Salta i marketplace che hanno già un
        Magazzino FBA proprio (non li sovrascrive, potrebbero essere
        volutamente dedicati) — sicura da rilanciare più volte.
        """
        company_wh = self.env.company.amazon_fba_warehouse_id
        if not company_wh:
            raise UserError(
                'Magazzino FBA non configurato (Impostazioni → Amazon → Magazzini) — '
                'impostalo prima di eseguire questa migrazione.'
            )
        to_update = self.env['ke.amazon.marketplace'].search([
            ('active', '=', True), ('fba_warehouse_id', '=', False),
        ])
        if to_update:
            to_update.write({'fba_warehouse_id': company_wh.id})
        self.env.cr.commit()

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Magazzino FBA pooled impostato',
                'message': (
                    f'{len(to_update)} marketplace impostati esplicitamente su "{company_wh.name}" '
                    f'({", ".join(to_update.mapped("code")) or "nessuno da aggiornare"}).'
                ),
                'sticky': True,
                'type': 'success',
            },
        }

    def action_run_download_images(self):
        """Scarica le immagini mancanti dai prodotti Amazon in background."""
        self._validate_credentials()
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.download_images_state') == 'running':
            raise UserError('Un download immagini è già in corso.')
        log_rec = self.env['ke.amazon.sync.log'].create({
            'name': f'Download immagini mancanti — {datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'download_images',
            'state': 'running',
            'start_date': datetime.now(),
        })
        params.set_param('ke_amazon_sync.download_images_state', 'running')
        self.env.cr.commit()
        self._start_thread('_thread_download_images', log_rec.id)
        return self._open_log_action()

    def _recover_texts_marketplaces(self):
        """Marketplace con lingua attiva e inserzioni (anche se disattivati, es. UK: i testi servono al sito)."""
        Marketplace = self.env['ke.amazon.marketplace'].with_context(active_test=False)
        found = Marketplace.browse()
        for mp in Marketplace.search([('lang_id', '!=', False), ('lang_id.active', '=', True)], order='sequence, id'):
            if mp.lang_id in found.lang_id:
                continue
            if self.env['ke.amazon.listing'].search_count([('marketplace_id', '=', mp.id)], limit=1):
                found |= mp
        # Prima l'italiano (lingua principale del catalogo).
        return found.sorted(lambda m: (m.lang_id.code != 'it_IT', m.sequence, m.id))

    # Lavori "un marketplace alla volta" (2026-11-17): tipo → (sync_type, metodo del motore, nome).
    _PER_MARKETPLACE_JOBS = {
        'texts': ('recover_texts', 'recover_marketplace_texts', 'Recupero testi da Amazon'),
        'specs': ('import_specs', 'import_marketplace_specs', 'Specifiche tecniche da Amazon'),
    }

    def _start_per_marketplace(self, kind):
        self._validate_credentials()
        sync_type, _method, label = self._PER_MARKETPLACE_JOBS[kind]
        marketplaces = self._recover_texts_marketplaces()
        if not marketplaces:
            raise UserError('Nessun marketplace con lingua attiva e inserzioni (Amazon → Configurazione → Marketplace, campo Lingua).')
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param(f'ke_amazon_sync.{sync_type}_state') == 'running':
            raise UserError(f'{label}: un giro è già in corso.')
        if self.env.context.get('ke_specs_only_new'):
            label += ' — solo prodotti nuovi'
        log_rec = self.env['ke.amazon.sync.log'].create({
            'name': f'{label} ({", ".join(marketplaces.mapped("code"))}) — {datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': sync_type,
            'state': 'running',
            'start_date': datetime.now(),
        })
        params.set_param(f'ke_amazon_sync.{sync_type}_state', 'running')
        params.set_param(f'ke_amazon_sync.{sync_type}_marketplace_ids', ','.join(map(str, marketplaces.ids)))
        self.env.cr.commit()
        self.with_context(ke_per_marketplace_kind=kind)._start_thread('_thread_per_marketplace', log_rec.id)
        return self._open_log_action()

    def action_run_recover_texts(self):
        """Recupera nomi e descrizioni nella lingua di ogni marketplace (sola lettura Amazon), in background."""
        return self._start_per_marketplace('texts')

    def action_run_import_specs(self):
        """Specifiche tecniche dal Catalog API di ogni marketplace con lingua (sola lettura Amazon), in background."""
        return self._start_per_marketplace('specs')

    def action_clean_codes_check(self):
        return self._clean_codes(dry_run=True)

    def action_clean_codes(self):
        return self._clean_codes(dry_run=False)

    def _clean_codes(self, dry_run):
        """Codici prodotto senza "+" finali (vedi SyncEngine.clean_product_codes). Nessuna chiamata Amazon."""
        from ..services.sync_engine import SyncEngine
        start = datetime.now()
        n, lines = SyncEngine(self.env, None).clean_product_codes(dry_run=dry_run)
        log_rec = self.env['ke.amazon.sync.log'].create({
            'name': f'Pulizia codici prodotto{" — solo verifica" if dry_run else ""} — {start.strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'clean_codes', 'state': 'done', 'start_date': start, 'end_date': datetime.now(),
            'products_total': n, 'products_updated': 0 if dry_run else n, 'log_lines': '\n'.join(lines),
        })
        return {'type': 'ir.actions.act_window', 'res_model': 'ke.amazon.sync.log', 'res_id': log_rec.id,
                'view_mode': 'form', 'target': 'current'}

    def action_reactivate_listed_products(self):
        """Riattiva i prodotti archiviati con inserzioni Amazon (anche inattive). Nessuna chiamata Amazon."""
        from ..services.sync_engine import SyncEngine
        start = datetime.now()
        n_tmpl, n_var, skipped, lines = SyncEngine(self.env, None).reactivate_listed_products()
        lines.insert(0, f'Prodotti riattivati: {n_tmpl}; varianti riattivate: {n_var}; saltati: {skipped}.')
        log_rec = self.env['ke.amazon.sync.log'].create({
            'name': f'Riattivazione prodotti con inserzioni — {start.strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'reactivate_products', 'state': 'done',
            'start_date': start, 'end_date': datetime.now(),
            'products_total': n_tmpl + skipped, 'products_updated': n_tmpl, 'products_skipped': skipped,
            'log_lines': '\n'.join(lines),
        })
        return {'type': 'ir.actions.act_window', 'res_model': 'ke.amazon.sync.log', 'res_id': log_rec.id,
                'view_mode': 'form', 'target': 'current'}

    def action_run_import_specs_new(self):
        """Come action_run_import_specs, solo per le varianti che non hanno ancora specifiche Amazon."""
        return self.with_context(ke_specs_only_new=True)._start_per_marketplace('specs')

    def action_compute_sync_prices(self):
        """Ricalcola il "Prezzo con sync" degli annunci attivi (nessuna chiamata Amazon)."""
        done, errors = self.env['ke.amazon.listing'].sudo()._compute_sync_prices()
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'title': 'Prezzi con sync',
                'message': f'{done} annunci calcolati' + (f', {errors} non calcolabili (vedi "Errore prezzo con sync")' if errors else '') + '.',
                'type': 'warning' if errors else 'success', 'sticky': bool(errors),
            },
        }

    def action_run_listing_fees(self):
        """Stima le commissioni Amazon degli annunci attivi, in background."""
        self._validate_credentials()
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.listing_fees_state') == 'running':
            raise UserError('Un aggiornamento delle commissioni è già in corso.')
        log_rec = self.env['ke.amazon.sync.log'].create({
            'name': f'Commissioni Amazon — {datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'listing_fees',
            'state': 'running',
            'start_date': datetime.now(),
        })
        params.set_param('ke_amazon_sync.listing_fees_state', 'running')
        self.env.cr.commit()
        self._start_thread('_thread_listing_fees', log_rec.id)
        return self._open_log_action()

    @api.model
    def _thread_listing_fees(self, db, uid, ctx, log_id):
        from odoo import api as odoo_api
        from odoo.modules.registry import Registry as odoo_registry
        from ..services.sp_api_client import SpApiClient
        from ..services.sync_engine import SyncEngine

        with odoo_registry(db).cursor() as cr:
            env = odoo_api.Environment(cr, uid, ctx)
            log_rec = env['ke.amazon.sync.log'].browse(log_id)
            params = env['ir.config_parameter'].sudo()
            try:
                marketplaces = env['ke.amazon.marketplace'].search([('active', '=', True)])
                engine = SyncEngine(env, None)
                engine.update_listing_fees(
                    log_rec, marketplaces, lambda mp: SpApiClient(env, marketplace_id=mp.marketplace_id))
                env['ke.amazon.listing'].sudo()._compute_sync_prices()
                cr.commit()
            except Exception as exc:
                _log.error('Thread listing_fees fallito: %s', exc, exc_info=True)
                log_rec.write({'state': 'error', 'error_summary': str(exc), 'end_date': datetime.now()})
                cr.commit()
            finally:
                params.set_param('ke_amazon_sync.listing_fees_state', 'idle')
                cr.commit()

    def action_run_detect_marketplaces(self):
        """
        Chiede ad Amazon su quali marketplace il venditore è realmente attivo
        (Sellers API) e lo confronta con ke.amazon.marketplace, senza
        riaccendere quelli spenti (vedi detect_active_marketplaces) — da
        eseguire almeno una volta prima di affidarsi a qualunque sync
        multi-marketplace (import ordini incluso). In background: la
        chiamata può richiedere fino a ~60s (rate limit ufficiale
        dell'endpoint), non deve bloccare il click del pulsante.
        """
        self._validate_credentials()
        log_rec = self.env['ke.amazon.sync.log'].create({
            'name': f'Rileva marketplace attivi — {datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'detect_marketplaces',
            'state': 'running',
            'start_date': datetime.now(),
        })
        self.env.cr.commit()
        self._start_thread('_thread_detect_marketplaces', log_rec.id)
        return self._open_log_action()

    # ------------------------------------------------------------------
    # Thread workers
    # ------------------------------------------------------------------

    def _start_thread(self, method_name, log_id):
        db = self.env.cr.dbname
        uid = self.env.uid
        ctx = dict(self.env.context)
        t = threading.Thread(
            target=getattr(self, method_name),
            args=(db, uid, ctx, log_id),
            daemon=True,
        )
        t.start()

    @api.model
    def _thread_download_images(self, db, uid, ctx, log_id):
        from odoo import api as odoo_api
        from odoo.modules.registry import Registry as odoo_registry
        from ..services.sp_api_client import SpApiClient
        from ..services.sync_engine import SyncEngine

        with odoo_registry(db).cursor() as cr:
            env = odoo_api.Environment(cr, uid, ctx)
            log_rec = env['ke.amazon.sync.log'].browse(log_id)
            params = env['ir.config_parameter'].sudo()
            try:
                engine = SyncEngine(env, SpApiClient(env))
                ok, skipped, errors = engine.download_missing_images(log_rec)
                _log.info('Download immagini: %d ok, %d skip, %d errori', ok, skipped, errors)
            except Exception as exc:
                _log.error('Thread download_images fallito: %s', exc, exc_info=True)
                log_rec.write({'state': 'error', 'error_summary': str(exc),
                               'end_date': datetime.now()})
                cr.commit()
            finally:
                params.set_param('ke_amazon_sync.download_images_state', 'idle')
                cr.commit()

    @api.model
    def _thread_per_marketplace(self, db, uid, ctx, log_id):
        """Un marketplace alla volta, ciascuno col suo log di dettaglio; riepilogo nel log principale."""
        from odoo import api as odoo_api
        from odoo.modules.registry import Registry as odoo_registry
        from ..services.sp_api_client import SpApiClient
        from ..services.sync_engine import SyncEngine

        kind = ctx.get('ke_per_marketplace_kind') or 'texts'
        sync_type, method, label = self._PER_MARKETPLACE_JOBS[kind]
        with odoo_registry(db).cursor() as cr:
            env = odoo_api.Environment(cr, uid, ctx)
            Log = env['ke.amazon.sync.log']
            log_rec = Log.browse(log_id)
            params = env['ir.config_parameter'].sudo()
            summary, total = [], [0, 0, 0]
            try:
                ids = [int(i) for i in (params.get_param(f'ke_amazon_sync.{sync_type}_marketplace_ids') or '').split(',') if i]
                marketplaces = env['ke.amazon.marketplace'].with_context(active_test=False).browse(ids)
                for n, marketplace in enumerate(marketplaces):
                    child = Log.create({
                        'name': f'{label} — {marketplace.code} ({marketplace.lang_id.code})',
                        'sync_type': sync_type, 'state': 'running',
                        'start_date': datetime.now(), 'parent_log_id': log_rec.id,
                    })
                    cr.commit()
                    try:
                        engine = SyncEngine(env, SpApiClient(env, marketplace_id=marketplace.marketplace_id))
                        kwargs = {'primary': n == 0} if kind == 'specs' else {}
                        if kind == 'specs' and ctx.get('ke_specs_only_new'):
                            kwargs['missing_before'] = log_rec.start_date
                            kwargs['after_variant_id'] = ctx.get('ke_specs_after_variant_id') or 0
                        res = getattr(engine, method)(child, marketplace, **kwargs)
                        child.write({'state': 'error' if res[2] else 'done', 'end_date': datetime.now()})
                        last = (child.log_lines or '').splitlines()[-1:]
                        summary.append(f'[{marketplace.code}] {res[0]} aggiornati, {res[1]} senza dati su Amazon, '
                                       f'{res[2]} errori. ' + ' '.join(last))
                        total = [a + b for a, b in zip(total, res)]
                    except Exception as exc:
                        cr.rollback()
                        _log.error('%s %s fallito: %s', label, marketplace.code, exc, exc_info=True)
                        child.write({'state': 'error', 'error_summary': str(exc), 'end_date': datetime.now()})
                        summary.append(f'[{marketplace.code}] ERRORE: {exc}')
                        total[2] += 1
                    log_rec.write({'log_lines': '\n'.join(summary), 'products_updated': total[0],
                                   'products_skipped': total[1], 'products_error': total[2]})
                    cr.commit()
                log_rec.write({'state': 'error' if total[2] else 'done', 'end_date': datetime.now()})
                cr.commit()
            except Exception as exc:
                cr.rollback()
                _log.error('Thread %s fallito: %s', sync_type, exc, exc_info=True)
                log_rec.write({'state': 'error', 'error_summary': str(exc), 'end_date': datetime.now()})
                cr.commit()
            finally:
                params.set_param(f'ke_amazon_sync.{sync_type}_state', 'idle')
                cr.commit()

    @api.model
    def _thread_detect_marketplaces(self, db, uid, ctx, log_id):
        from odoo import api as odoo_api
        from odoo.modules.registry import Registry as odoo_registry
        from ..services.sp_api_client import SpApiClient
        from ..services.sync_engine import SyncEngine

        with odoo_registry(db).cursor() as cr:
            env = odoo_api.Environment(cr, uid, ctx)
            log_rec = env['ke.amazon.sync.log'].browse(log_id)
            try:
                engine = SyncEngine(env, SpApiClient(env))
                activated, created, not_confirmed = engine.detect_active_marketplaces(log_rec)
                _log.info(
                    'Rileva marketplace: %d attivati, %d aggiunti spenti, %d non confermati',
                    len(activated), len(created), len(not_confirmed),
                )
            except Exception as exc:
                _log.error('Thread detect_marketplaces fallito: %s', exc, exc_info=True)
                log_rec.write({'state': 'error', 'error_summary': str(exc),
                               'end_date': datetime.now()})
                cr.commit()

    @api.model
    def _thread_check_new(self, db, uid, ctx, log_id):
        from odoo import api as odoo_api
        from odoo.modules.registry import Registry as odoo_registry
        from ..services.sp_api_client import SpApiClient
        from ..services.sync_engine import SyncEngine

        with odoo_registry(db).cursor() as cr:
            env = odoo_api.Environment(cr, uid, ctx)
            log_rec = env['ke.amazon.sync.log'].browse(log_id)
            hours = int(env['ir.config_parameter'].sudo().get_param(
                'ke_amazon_sync.check_interval_hours', '24'))
            try:
                engine = SyncEngine(env, SpApiClient(env))
                engine.check_new_products(log_rec, hours_back=hours)
            except Exception as exc:
                _log.error('Thread check_new fallito: %s', exc, exc_info=True)
                log_rec.write({'state': 'error', 'error_summary': str(exc),
                               'end_date': datetime.now()})
                cr.commit()

    @api.model
    def _thread_sync_price_qty(self, db, uid, ctx, log_id):
        from odoo import api as odoo_api
        from odoo.modules.registry import Registry as odoo_registry
        from ..services.sp_api_client import SpApiClient
        from ..services.orders_before_qty import import_orders_first
        from ..services.sync_engine import SyncEngine

        with odoo_registry(db).cursor() as cr:
            env = odoo_api.Environment(cr, uid, ctx)
            log_rec = env['ke.amazon.sync.log'].browse(log_id)
            try:
                # Fase 3 multi-marketplace: un giro per ogni marketplace attivo,
                # ognuno con il proprio client SP-API (sync_prices_and_quantities
                # capisce da solo se è il marketplace primario — vedi
                # _is_primary_marketplace — e sceglie di conseguenza campi legacy
                # o ke.amazon.listing). I contatori si sommano tra i marketplace.
                product_ids = env.context.get('ke_product_ids')
                send_qty = import_orders_first(env, log_rec, product_ids)
                marketplaces = env['ke.amazon.marketplace'].search([('active', '=', True)])
                total_ok = total_errors = 0
                for marketplace in marketplaces:
                    client = SpApiClient(env, marketplace_id=marketplace.marketplace_id)
                    engine = SyncEngine(env, client)
                    ok, errors = engine.sync_prices_and_quantities(
                        log_rec, send_qty=send_qty, send_price=not env.context.get('ke_only_qty'),
                        product_ids=product_ids)
                    total_ok += ok
                    total_errors += errors
                if not send_qty:
                    log_rec.error_summary = ('Quantità FBM non inviate: import ordini Amazon non riuscito '
                                             '(vedi log). Si riprova al prossimo giro.')
                elif product_ids and not (total_ok or total_errors):
                    log_rec.error_summary = ('Niente da inviare: nessuno SKU di questo prodotto collegato ad Amazon '
                                             'con la sincronizzazione attiva.')
                log_rec.write({
                    'state': 'error' if not send_qty or (total_errors and not total_ok) else 'done',
                    'end_date': datetime.now(),
                })
                cr.commit()
            except Exception as exc:
                _log.error('Thread sync_price_qty fallito: %s', exc, exc_info=True)
                log_rec.write({'state': 'error', 'error_summary': str(exc),
                               'end_date': datetime.now()})
                cr.commit()

    @api.model
    def _thread_seed_fbm_stock(self, db, uid, ctx, log_id):
        from odoo import api as odoo_api
        from odoo.modules.registry import Registry as odoo_registry
        from ..services.sync_engine import SyncEngine

        with odoo_registry(db).cursor() as cr:
            env = odoo_api.Environment(cr, uid, ctx)
            log_rec = env['ke.amazon.sync.log'].browse(log_id)
            try:
                engine = SyncEngine(env, None)
                updated, skipped, errors = engine.seed_fbm_stock_from_amazon_qty(log_rec)
                _log.info('Recupero giacenza FBM: %d aggiornati, %d saltati, %d errori',
                          updated, skipped, errors)
            except Exception as exc:
                _log.error('Thread seed_fbm_stock fallito: %s', exc, exc_info=True)
                log_rec.write({'state': 'error', 'error_summary': str(exc),
                               'end_date': datetime.now()})
                cr.commit()

    @api.model
    def _thread_recover_renamed_families(self, db, uid, ctx, log_id):
        from odoo import api as odoo_api
        from odoo.modules.registry import Registry as odoo_registry
        from ..services.sync_engine import SyncEngine

        with odoo_registry(db).cursor() as cr:
            env = odoo_api.Environment(cr, uid, ctx)
            log_rec = env['ke.amazon.sync.log'].browse(log_id)
            try:
                engine = SyncEngine(env, None)
                fixed, skipped_other, skipped_collision = engine.recover_renamed_family_parent_asin(
                    log_rec, log_rec.parent_log_id.id,
                )
                _log.info(
                    'Ripara famiglie rinominate: %d riparate, %d divise/unite, %d collisioni',
                    fixed, skipped_other, skipped_collision,
                )
            except Exception as exc:
                _log.error('Thread recover_renamed_families fallito: %s', exc, exc_info=True)
                log_rec.write({'state': 'error', 'error_summary': str(exc),
                               'end_date': datetime.now()})
                cr.commit()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _validate_credentials(self):
        from ..services.sp_api_client import SpApiClient
        try:
            SpApiClient(self.env).validate_credentials()
        except ValueError as exc:
            raise UserError(str(exc)) from exc

    def _open_log_action(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Log sincronizzazioni Amazon',
            'res_model': 'ke.amazon.sync.log',
            'view_mode': 'list,form',
            'target': 'current',
        }
