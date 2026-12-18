from datetime import datetime

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..services.fbm_quantity import fbm_qty, fbm_qty_by_variant


def _amazon_pricelist_items_by_priority(pricelist, product):
    """
    Ritorna le regole del listino applicabili a 'product', dalla più specifica
    alla più generica — stessa priorità che userebbe Odoo: variante → template
    → categoria (risalendo la gerarchia) → globale. Possono esserci più regole
    allo stesso livello (es. una 'fixed' e una 'formula' entrambe sulla stessa
    variante): vengono ritornate tutte, nell'ordine.
    """
    variant = product if product._name == 'product.product' else product.product_variant_id
    template = variant.product_tmpl_id if variant else product
    items = pricelist.item_ids
    result = []
    if variant:
        result += list(items.filtered(
            lambda i: i.applied_on == '0_product_variant' and i.product_id == variant
        ))
    if template:
        result += list(items.filtered(
            lambda i: i.applied_on == '1_product' and i.product_tmpl_id == template
        ))
    categ = template.categ_id if template else False
    while categ:
        result += list(items.filtered(
            lambda i: i.applied_on == '2_product_category' and i.categ_id == categ
        ))
        categ = categ.parent_id
    result += list(items.filtered(lambda i: i.applied_on == '3_global'))
    return result


def _apply_amazon_pricelist_markup(product, base_price):
    """
    Applica al prezzo base le regole del listino 'Amazon' (Vendite/Inventario →
    Configurazione → Listini prezzi) applicabili a questo prodotto specifico,
    rispettando la priorità di Odoo (variante > template > categoria > globale)
    invece di usare sempre la prima regola del listino.
    - Una regola 'fixed' più specifica sostituisce il prezzo base netto di
      partenza (non è il prezzo finale: la maggiorazione si applica comunque).
    - La prima regola 'formula'/'percentage' trovata (alla priorità più alta
      disponibile) fornisce la percentuale di maggiorazione.
    Se il listino/le regole non esistono, ritorna il prezzo base invariato.
    """
    pricelist = product.env.ref('ke_amazon_sync.pricelist_amazon', raise_if_not_found=False)
    if not pricelist or not pricelist.item_ids:
        return base_price

    applicable = _amazon_pricelist_items_by_priority(pricelist, product)

    fixed_item = next((i for i in applicable if i.compute_price == 'fixed'), None)
    price = fixed_item.fixed_price if fixed_item else base_price

    markup_item = next((i for i in applicable if i.compute_price in ('formula', 'percentage')), None)
    if markup_item:
        # Convenzione Odoo per le regole 'formula'/'percentage': uno sconto
        # negativo è una maggiorazione.
        markup_pct = -(markup_item.price_discount or 0.0)
        price = price * (1 + markup_pct / 100.0)
        if markup_item.price_round:
            price = round(price / markup_item.price_round) * markup_item.price_round
    return price


def _get_amazon_vat_info(product):
    """
    Ritorna (aliquota, price_include) dalla prima tassa di vendita configurata
    sul prodotto (product.taxes_id) — così il calcolo si adatta da solo sia
    all'aliquota reale (22%/10%/4%...) sia al fatto che quel prodotto tratti
    list_price come netto o come lordo (price_include della tassa), senza dover
    verificare a mano le impostazioni fiscali generali di Odoo.
    Se il prodotto non ha tasse di vendita assegnate, usa l'aliquota di default
    configurata in Impostazioni → Amazon e assume list_price netto.
    """
    tax = product.taxes_id.filtered(
        lambda t: t.type_tax_use == 'sale' and t.amount_type == 'percent'
    )[:1]
    if tax:
        return tax.amount, tax.price_include
    rate = float(product.env['ir.config_parameter'].sudo().get_param(
        'ke_amazon_sync.default_vat_rate', '22'
    ))
    return rate, False


def _require_currency_rate(currency, company):
    """Errore se la valuta non ha tassi di cambio: Odoo convertirebbe 1:1 senza dirlo."""
    if currency == company.currency_id:
        return
    if not currency.sudo().rate_ids:
        raise UserError(
            f'Manca il tasso di cambio {company.currency_id.name} → {currency.name}: attiva la '
            f'valuta e inserisci il tasso (Contabilità → Configurazione → Valute) prima di '
            f'calcolare prezzi in {currency.name}.')


def compute_amazon_sale_price(product, base_price, marketplace=None):
    """
    Prezzo finale IVA inclusa da comunicare ad Amazon, nella valuta del
    marketplace, a partire da base_price (list_price o lst_price del
    prodotto, nella convenzione — netta o lorda — della sua tassa di vendita).

    - Marketplace con listino (ke.amazon.marketplace.pricelist_id, 2026-11-05):
      prezzo dal motore listini di Odoo (tutte le regole: varianti, categorie,
      quantità minime, date, arrotondamenti), già nella valuta del listino,
      che deve essere quella del marketplace.
    - Senza listino (o senza marketplace): come prima, listino "Amazon"
      applicato sul netto (_apply_amazon_pricelist_markup), poi convertito
      nella valuta del marketplace se diversa da quella aziendale.
    In entrambi i casi l'IVA del prodotto viene scorporata e si ricarica
    quella del paese (marketplace.vat_rate), o di nuovo quella del prodotto
    se il marketplace non la indica. Senza tasso di cambio: errore, mai 1:1.
    """
    rate, price_include = _get_amazon_vat_info(product)
    company = product.env.company
    target = (marketplace.currency_id if marketplace else False) or company.currency_id
    pricelist = marketplace.pricelist_id if marketplace else False
    if pricelist:
        if pricelist.currency_id != target:
            raise UserError(
                f'Il listino "{pricelist.name}" è in {pricelist.currency_id.name}, ma il marketplace '
                f'{marketplace.code} vende in {target.name}: serve un listino in {target.name}.')
        _require_currency_rate(target, company)
        price = pricelist._get_product_price(product, 1.0, currency=target)
        net_price = price / (1 + rate / 100.0) if price_include else price
    else:
        net_price = base_price / (1 + rate / 100.0) if price_include else base_price
        net_price = _apply_amazon_pricelist_markup(product, net_price)
        if target != company.currency_id:
            _require_currency_rate(target, company)
            net_price = company.currency_id._convert(net_price, target, company, fields.Date.today())
    country_rate = marketplace.vat_rate if marketplace and marketplace.vat_rate else rate
    return round(net_price * (1 + country_rate / 100.0), 2)


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    # --- Famiglia varianti Amazon ---
    x_amazon_parent_asin = fields.Char(
        'Amazon Parent ASIN', index=True, copy=False,
        help='Parent ASIN della famiglia varianti. Uguale per tutti i template della stessa famiglia.',
    )

    # --- Identificatori Amazon ---
    x_amazon_asin = fields.Char(
        'Amazon ASIN', index=True, copy=False,
        help='ASIN univoco su Amazon. Compilato automaticamente durante import o ricerca.',
    )
    x_amazon_sku = fields.Char(
        'Amazon SKU', index=True, copy=False,
        help='SKU interno Amazon (può differire dal default_code Odoo).',
    )
    x_amazon_sku_previous = fields.Char(
        'SKU Amazon precedente', copy=False, readonly=True,
        help='Ultimo SKU sostituito da riconciliazione/import completo quando Amazon '
             'riassegna lo SKU (es. rifornimento \'PFS-1234\' → \'PFS-1234+\'). Solo '
             'indicazione informativa — non usato per nessun match, si aggiorna da solo '
             'ogni volta che x_amazon_sku viene riassegnato di nuovo.',
    )
    x_amazon_fnsku = fields.Char(
        'FNSKU', index=True, copy=False,
        help='Codice Amazon FNSKU: identifica la giacenza FBA di QUESTO venditore per '
             'questo SKU (a differenza di EAN/ASIN, non è condiviso con altri venditori). '
             'Va sulle etichette applicate alle unità spedite in FBA. Popolato da '
             '"Import FNSKU" (Magazzino → Amazon Sync), non dal full import standard.',
    )
    x_amazon_product_type = fields.Char(
        'Amazon Product Type', copy=False,
        help='Tipo prodotto Amazon (es. FISHING_PRODUCT). Necessario per le PATCH API.',
    )

    # --- Multi-marketplace (fase 4, sola visualizzazione) ---
    # I campi x_amazon_* sopra restano quelli del marketplace primario (vedi
    # SyncEngine._is_primary_marketplace) — questo campo aggiunge solo la
    # visibilità sulle inserzioni degli ALTRI marketplace attivi, senza
    # sostituire né duplicare i campi esistenti.
    # Non è più un One2many reale (ke.amazon.listing.product_id ora punta a
    # product.product, non più a product.template, per avere un'inserzione
    # per VARIANTE — vedi amazon_listing.py): qui si aggregano in sola
    # lettura le inserzioni di tutte le varianti del template, solo per
    # continuare a mostrare un riepilogo sulla scheda prodotto. L'editing
    # reale (sync_price/sync_qty) vive sulla vista variante.
    x_amazon_listing_ids = fields.Many2many(
        'ke.amazon.listing', string='Inserzioni per marketplace',
        compute='_compute_x_amazon_listing_ids',
    )

    @api.depends('product_variant_ids.x_amazon_listing_ids')
    def _compute_x_amazon_listing_ids(self):
        for template in self:
            template.x_amazon_listing_ids = template.product_variant_ids.x_amazon_listing_ids

    # Offerte usato (Grade & Resell) delle varianti, in sola lettura sulla
    # scheda prodotto — stessa logica di x_amazon_listing_ids.
    x_amazon_resell_offer_ids = fields.Many2many(
        'ke.amazon.resell.offer', string='Offerte usato Amazon',
        compute='_compute_x_amazon_resell_offer_ids',
    )

    @api.depends('product_variant_ids.x_amazon_resell_offer_ids')
    def _compute_x_amazon_resell_offer_ids(self):
        for template in self:
            template.x_amazon_resell_offer_ids = template.product_variant_ids.x_amazon_resell_offer_ids

    # --- Stato su Amazon ---
    x_amazon_status = fields.Selection([
        ('active', 'Attivo'),
        ('inactive', 'Inattivo'),
        ('not_listed', 'Non listato'),
        ('found_manufacturer', 'Trovato (produttore)'),
        ('pending', 'In attesa'),
        ('error', 'Errore'),
    ], string='Stato Amazon', copy=False, index=True)

    x_amazon_fulfillment = fields.Selection([
        ('fba', 'FBA (Amazon Logistics)'),
        ('fbm', 'FBM (Merchant)'),
    ], string='Fulfillment', copy=False,
       help='FBA: Amazon gestisce le spedizioni. FBM: spedisci tu.')

    x_amazon_warehouse_id = fields.Many2one(
        'stock.warehouse', string='Magazzino Amazon',
        compute='_compute_x_amazon_warehouse_id', store=True,
        help='Magazzino Odoo configurato (Impostazioni → Amazon) corrispondente al '
             'fulfillment di questo prodotto — solo indicativo, non riflette per forza '
             "dove si trova fisicamente la giacenza. Utile per filtrare/raggruppare "
             'il catalogo per magazzino Amazon.',
    )

    @api.depends('x_amazon_fulfillment')
    def _compute_x_amazon_warehouse_id(self):
        params = self.env['ir.config_parameter'].sudo()
        fba_id = int(params.get_param('ke_amazon_sync.fba_warehouse_id', 0) or 0)
        fbm_id = int(params.get_param('ke_amazon_sync.fbm_warehouse_id', 0) or 0)
        for product in self:
            if product.x_amazon_fulfillment == 'fba':
                product.x_amazon_warehouse_id = fba_id
            elif product.x_amazon_fulfillment == 'fbm':
                product.x_amazon_warehouse_id = fbm_id
            else:
                product.x_amazon_warehouse_id = False

    x_amazon_odoo_fbm_qty = fields.Float(
        'Vendibile su Amazon FBM',
        compute='_compute_x_amazon_odoo_fbm_qty', store=True,
        help='Quantità che Odoo invia ad Amazon: giacenza del magazzino FBM meno i pezzi '
             "riservati e il margine di sicurezza (Impostazioni → Amazon). Si ricalcola a "
             "ogni sync prodotti — confrontala con 'Quantità Amazon (dichiarata)' "
             'per individuare disallineamenti tra i due sistemi.',
    )
    x_amazon_qty_diff = fields.Float(
        'Differenza giacenza (Amazon - Odoo)',
        compute='_compute_x_amazon_odoo_fbm_qty', store=True,
        help='x_amazon_qty meno la quantità vendibile su Amazon FBM. Zero = allineati. '
             'Utile per ordinare/filtrare il catalogo e trovare le divergenze più grandi.',
    )

    @api.depends('x_amazon_qty', 'x_amazon_fulfillment', 'x_amazon_stock_fbm')
    def _compute_x_amazon_odoo_fbm_qty(self):
        qty_by_variant = fbm_qty_by_variant(
            self.env, self.filtered(lambda p: p.x_amazon_fulfillment == 'fbm').product_variant_ids)
        for product in self:
            if product.x_amazon_fulfillment != 'fbm':
                product.x_amazon_odoo_fbm_qty = 0.0
                product.x_amazon_qty_diff = 0.0
                continue
            odoo_qty = sum(qty_by_variant.get(vid, 0) for vid in product.product_variant_ids.ids)
            product.x_amazon_odoo_fbm_qty = odoo_qty
            product.x_amazon_qty_diff = (product.x_amazon_qty or 0) - odoo_qty

    # --- Giacenza reale per ciascuno dei 3 magazzini Amazon (Generale/FBA/FBM) ---
    # Non memorizzati: rappresentano la giacenza ATTUALE, quindi vanno sempre
    # ricalcolati al volo (a differenza di x_amazon_odoo_fbm_qty sopra, che è
    # volutamente uno snapshot aggiornato solo ad ogni sync). store=True per
    # essere ordinabili/filtrabili/esportabili in lista (in Odoo l'ordinamento
    # per colonna richiede una colonna DB vera, non un valore calcolato al
    # volo) — come contropartita non sono più istantanei: vengono aggiornati
    # dal cron _cron_refresh_inventory_view_stats (vedi ir_cron.xml), non ad
    # ogni movimento di magazzino. Interrogano direttamente stock.quant
    # (child_of ubicazione di vista del magazzino, usage='internal') invece
    # del contesto 'warehouse' su qty_available: su product.template quel
    # contesto non scorpora correttamente per magazzino e ritorna sempre il
    # totale non filtrato (bug verificato e corretto con lo stesso pattern
    # nel modulo ke_product_dimensions).
    x_amazon_stock_generale = fields.Float(
        'Giacenza magazzino Generale',
        compute='_compute_x_amazon_stock_by_warehouse', store=True,
        help='Giacenza in Odoo nel magazzino Generale (fisico) configurato. '
             'Snapshot aggiornato periodicamente, non in tempo reale.',
    )
    x_amazon_stock_fba = fields.Float(
        'Giacenza magazzino FBA',
        compute='_compute_x_amazon_stock_by_warehouse', store=True,
        help='Giacenza in Odoo nel magazzino FBA configurato. '
             'Snapshot aggiornato periodicamente, non in tempo reale.',
    )
    x_amazon_stock_fba_used = fields.Float(
        'Giacenza FBA usato',
        compute='_compute_x_amazon_stock_by_warehouse', store=True,
        help="Unità usate rivendute da Amazon (Grade & Resell) nelle ubicazioni "
             "'FBA – Usato'. Escluse da 'Giacenza magazzino FBA'. Snapshot aggiornato "
             'periodicamente, non in tempo reale.',
    )
    x_amazon_stock_fbm = fields.Float(
        'Giacenza magazzino FBM',
        compute='_compute_x_amazon_stock_by_warehouse', store=True,
        help='Giacenza in Odoo nel magazzino FBM configurato. '
             'Snapshot aggiornato periodicamente, non in tempo reale.',
    )

    @api.depends('x_amazon_qty')
    def _compute_x_amazon_stock_by_warehouse(self):
        params = self.env['ir.config_parameter'].sudo()
        default_id = int(params.get_param('ke_amazon_sync.default_warehouse_id', 0) or 0)
        fba_id = int(params.get_param('ke_amazon_sync.fba_warehouse_id', 0) or 0)
        fbm_id = int(params.get_param('ke_amazon_sync.fbm_warehouse_id', 0) or 0)
        warehouse_ids = [i for i in (default_id, fba_id, fbm_id) if i]

        # Ubicazioni "FBA – Usato" (pool sull'azienda + marketplace dedicati):
        # stanno dentro il magazzino FBA ma l'usato non è giacenza del nuovo.
        used_location_ids = set(self.env['stock.warehouse'].sudo().with_context(
            active_test=False,
        ).search([('amazon_fba_used_location_id', '!=', False)]).amazon_fba_used_location_id.ids)

        variant_ids = self.mapped('product_variant_ids').ids
        qty_by_wh_variant = {}  # {(warehouse_id, variant_id): qty}
        used_by_variant = {}
        if variant_ids and used_location_ids:
            for q in self.env['stock.quant'].search([
                ('product_id', 'in', variant_ids), ('location_id', 'in', list(used_location_ids)),
            ]):
                used_by_variant[q.product_id.id] = used_by_variant.get(q.product_id.id, 0.0) + q.quantity
        if variant_ids and warehouse_ids:
            Quant = self.env['stock.quant']
            warehouses = self.env['stock.warehouse'].browse(warehouse_ids)
            for wh in warehouses:
                quants = Quant.search([
                    ('product_id', 'in', variant_ids),
                    ('location_id', 'child_of', wh.view_location_id.id),
                    ('location_id.usage', '=', 'internal'),
                ])
                for q in quants:
                    if q.location_id.id in used_location_ids:
                        continue
                    key = (wh.id, q.product_id.id)
                    qty_by_wh_variant[key] = qty_by_wh_variant.get(key, 0.0) + q.quantity

        for product in self:
            variants = product.product_variant_ids.ids

            def _sum_for(wh_id):
                if not wh_id:
                    return 0.0
                return sum(qty_by_wh_variant.get((wh_id, vid), 0.0) for vid in variants)

            product.x_amazon_stock_generale = _sum_for(default_id)
            product.x_amazon_stock_fba = _sum_for(fba_id)
            product.x_amazon_stock_fbm = _sum_for(fbm_id)
            product.x_amazon_stock_fba_used = sum(used_by_variant.get(vid, 0.0) for vid in variants)

    # store=True per essere ordinabile/filtrabile in lista. Nessuna dipendenza
    # reale possibile: la finestra "ultimi 30 giorni" scorre col passare del
    # tempo da sola, non per una modifica a un campo — va per forza tenuto
    # aggiornato da un cron (_cron_refresh_inventory_view_stats), non da un
    # @api.depends. Calcolato una volta alla creazione, poi solo dal cron.
    x_amazon_sales_30d = fields.Float(
        'Vendite (ultimi 30gg)',
        compute='_compute_x_amazon_sales_30d', store=True,
        help='Quantità totale venduta (righe ordine confermate, tutti i canali) '
             'negli ultimi 30 giorni. Snapshot aggiornato periodicamente.',
    )

    @api.depends()
    def _compute_x_amazon_sales_30d(self):
        from datetime import timedelta
        date_from = fields.Datetime.now() - timedelta(days=30)
        variant_ids = self.mapped('product_variant_ids').ids
        sums = {}
        if variant_ids:
            groups = self.env['sale.order.line']._read_group(
                [
                    ('product_id', 'in', variant_ids),
                    ('order_id.state', 'in', ('sale', 'done')),
                    ('order_id.date_order', '>=', date_from),
                ],
                groupby=['product_id'],
                aggregates=['product_uom_qty:sum'],
            )
            for product_rec, qty_sum in groups:
                if product_rec:
                    sums[product_rec.id] = qty_sum
        for product in self:
            product.x_amazon_sales_30d = sum(
                sums.get(vid, 0.0) for vid in product.product_variant_ids.ids
            )

    def _cron_refresh_inventory_view_stats(self):
        """
        Ricalcola e salva giacenza per magazzino e vendite 30gg per i prodotti
        Amazon (store=True, ma senza un trigger @api.depends affidabile per
        questi dati — vedi commenti sui campi). Schedulato periodicamente
        (ir_cron.xml): tenere l'intervallo abbastanza rado da non appesantire
        il DB con migliaia di ricalcoli, ma abbastanza frequente da restare
        utile per la Vista Inventario.
        """
        products = self.search([('x_amazon_sku', '!=', False)])
        if not products:
            return
        products._compute_x_amazon_stock_by_warehouse()
        products._compute_x_amazon_sales_30d()
        self.env.cr.commit()

    # Filtro "Candidati all'archiviazione" (2026-11-19): calcolato al momento
    # della ricerca (non dagli snapshot giacenza/vendite 30gg, aggiornati solo
    # dal cron). Regola concordata: si archivia un prodotto fuori produzione
    # solo con giacenza zero ovunque, niente in arrivo, nessuna vendita da 30
    # giorni (finestra dei resi) e inserzioni Amazon tutte inattive (da
    # chiudere anche in Seller Central). Solo prodotti con almeno
    # un'inserzione: quelli mai stati su Amazon non sono il caso.
    ke_archive_candidate = fields.Boolean(
        "Candidato all'archiviazione",
        compute='_compute_ke_archive_candidate', search='_search_ke_archive_candidate',
        help='Inserzioni Amazon tutte inattive, nessuna giacenza (anche FBA) né merce in arrivo, '
             'nessuna vendita negli ultimi 30 giorni. Prima di archiviare: chiudere le '
             'inserzioni in Seller Central.',
    )

    def _ke_archive_candidate_ids(self, tmpl_ids=None):
        only = 'AND t.id = ANY(%(ids)s)' if tmpl_ids is not None else ''
        self.env.cr.execute(f"""
            WITH listed AS (
                SELECT pp.product_tmpl_id AS tid, bool_or(l.status = 'active') AS any_active
                  FROM ke_amazon_listing l
                  JOIN product_product pp ON pp.id = l.product_id
                 WHERE COALESCE(l.sku, '') NOT LIKE %(gr)s
                 GROUP BY pp.product_tmpl_id)
            SELECT t.id FROM product_template t JOIN listed ON listed.tid = t.id
             WHERE t.active AND NOT listed.any_active {only}
               AND NOT EXISTS (
                   SELECT 1 FROM stock_quant q
                     JOIN stock_location sl ON sl.id = q.location_id
                     JOIN product_product pp ON pp.id = q.product_id
                    WHERE pp.product_tmpl_id = t.id AND sl.usage = 'internal' AND q.quantity > 0)
               AND NOT EXISTS (
                   SELECT 1 FROM stock_move m
                     JOIN stock_location src ON src.id = m.location_id
                     JOIN stock_location dst ON dst.id = m.location_dest_id
                     JOIN product_product pp ON pp.id = m.product_id
                    WHERE pp.product_tmpl_id = t.id AND m.state NOT IN ('draft', 'done', 'cancel')
                      AND dst.usage = 'internal' AND src.usage <> 'internal')
               AND NOT EXISTS (
                   SELECT 1 FROM sale_order_line sol
                     JOIN sale_order so ON so.id = sol.order_id
                     JOIN product_product pp ON pp.id = sol.product_id
                    WHERE pp.product_tmpl_id = t.id AND so.state IN ('sale', 'done')
                      AND so.date_order >= (now() at time zone 'UTC') - interval '30 days')
        """, {'gr': 'amzn.gr.%', 'ids': list(tmpl_ids or [])})
        return [r[0] for r in self.env.cr.fetchall()]

    @api.depends()
    def _compute_ke_archive_candidate(self):
        ids = set(self._ke_archive_candidate_ids(self.ids)) if self.ids else set()
        for tmpl in self:
            tmpl.ke_archive_candidate = tmpl.id in ids

    def _search_ke_archive_candidate(self, operator, value):
        # Odoo 19 normalizza "= True" in "in [True]": gestire entrambe le forme.
        if operator in ('in', 'not in'):
            wanted = any(bool(v) for v in (value if isinstance(value, (list, tuple, set)) else [value]))
            positive = wanted if operator == 'in' else not wanted
        else:
            positive = bool(value) if operator in ('=', '==') else not bool(value)
        return [('id', 'in' if positive else 'not in', self._ke_archive_candidate_ids())]

    x_amazon_found_by_manufacturer = fields.Boolean(
        'Presente su Amazon (produttore)',
        copy=False,
        help='True se il prodotto è già listato su Amazon da un altro venditore/produttore.',
    )

    # --- Sincronizzazione ---
    x_amazon_sync_price = fields.Boolean(
        'Sync prezzo', default=False,
        help='Se attivo, il prezzo viene aggiornato automaticamente su Amazon.',
    )
    x_amazon_sync_qty = fields.Boolean(
        'Sync quantità', default=False,
        help='Attivo solo per FBM. Aggiorna la quantità disponibile su Amazon.',
    )
    x_amazon_last_sync = fields.Datetime('Ultima sync', copy=False, readonly=True)
    x_amazon_sync_error = fields.Text('Errore sync', copy=False, readonly=True)

    # --- Prezzi Amazon (lettura) ---
    x_amazon_price = fields.Float(
        'Prezzo Amazon (attuale)', copy=False, readonly=True,
        help='Prezzo letto da Amazon durante l\'ultimo import/sync.',
    )
    x_amazon_qty = fields.Integer(
        'Quantità Amazon (FBA)', copy=False, readonly=True,
        help='Quantità disponibile FBA letta da Amazon.',
    )

    # --- Categoria Amazon ---
    x_amazon_category = fields.Char(
        'Categoria Amazon', copy=False,
        help='Nome categoria browse Amazon (browseClassification).',
    )
    x_amazon_browse_node_id = fields.Char(
        'Amazon Browse Node ID', copy=False,
        help='ID numerico del browse node Amazon. Usato per la pubblicazione del listing.',
    )

    # --- Pubblicazione su Amazon ---
    x_amazon_brand = fields.Char(
        'Brand Amazon', copy=False,
        help='Brand/marchio come registrato su Amazon. Obbligatorio per creare un nuovo listing.',
    )
    x_amazon_condition = fields.Selection([
        ('new_new', 'Nuovo'),
        ('used_like_new', 'Usato — Come nuovo'),
        ('used_very_good', 'Usato — Molto buono'),
        ('used_good', 'Usato — Buono'),
        ('used_acceptable', 'Usato — Accettabile'),
    ], string='Condizione Amazon', default='new_new', copy=False)
    x_amazon_publish_state = fields.Selection([
        ('not_published', 'Non pubblicato'),
        ('pending', 'In elaborazione'),
        ('published', 'Pubblicato'),
        ('error', 'Errore'),
    ], string='Stato pubblicazione', default='not_published', readonly=True, copy=False)
    x_amazon_publish_error = fields.Text(
        'Errore pubblicazione', readonly=True, copy=False,
    )

    # Le dimensioni fisiche (lunghezza/larghezza/altezza) e il volume sono
    # campi neutri forniti dal modulo condiviso ke_product_dimensions (non
    # specifici di Amazon, riutilizzabili da altre integrazioni): vedi
    # product_length/product_width/product_height, scritti durante la sync.

    # ------------------------------------------------------------------
    # Azioni manuali sul singolo prodotto
    # ------------------------------------------------------------------

    def _get_sp_client(self):
        from odoo.addons.ke_amazon_sync.services.sp_api_client import SpApiClient
        client = SpApiClient(self.env)
        try:
            client.validate_credentials()
        except ValueError as exc:
            raise UserError(str(exc)) from exc
        return client

    def get_amazon_sale_price(self, marketplace=None):
        """
        Prezzo IVA inclusa da comunicare ad Amazon sul marketplace indicato
        (listino e IVA del marketplace, vedi compute_amazon_sale_price); senza
        marketplace: listino 'Amazon' e IVA del prodotto, in euro.
        """
        self.ensure_one()
        return compute_amazon_sale_price(self, self.list_price, marketplace)

    def _amazon_client_marketplace(self, client):
        return self.env['ke.amazon.marketplace']._for_api_id(client.marketplace_id)

    def _amazon_main_variant(self, sku):
        """Variante a cui appartiene lo SKU principale; per un prodotto semplice, la sua unica variante."""
        self.ensure_one()
        variants = self.product_variant_ids
        return variants.filtered(lambda v: v.x_amazon_sku == sku)[:1] or variants[:1]

    def action_amazon_sync_price_qty(self):
        """Sincronizza prezzo e/o quantità di questo prodotto su Amazon."""
        self.ensure_one()
        if not self.x_amazon_sku:
            raise UserError('Questo prodotto non ha un Amazon SKU.')
        if not self.x_amazon_asin:
            raise UserError('Questo prodotto non ha un Amazon ASIN.')

        client = self._get_sp_client()
        sku = self.x_amazon_sku
        product_type = self.x_amazon_product_type or 'PRODUCT'
        errors = []

        if self.x_amazon_sync_price:
            try:
                client.patch_price(sku, product_type, self.env['ke.amazon.listing']._price_for(
                    self, self._amazon_client_marketplace(client), sku))
            except Exception as exc:
                errors.append(f'prezzo: {exc}')

        if self.x_amazon_sync_qty and self.x_amazon_fulfillment == 'fbm':
            try:
                qty = fbm_qty(self.env, self._amazon_main_variant(sku))
                client.patch_quantity(sku, product_type, qty)
            except Exception as exc:
                errors.append(f'quantità: {exc}')

        now = datetime.now()
        if errors:
            self.write({'x_amazon_sync_error': '; '.join(errors), 'x_amazon_last_sync': now})
            raise UserError('Sync completata con errori:\n' + '\n'.join(errors))
        self.write({'x_amazon_sync_error': False, 'x_amazon_last_sync': now})

    def action_amazon_download_image(self):
        """Scarica l'immagine da Amazon Catalog per questo prodotto."""
        self.ensure_one()
        if not self.x_amazon_asin:
            raise UserError('Questo prodotto non ha un Amazon ASIN.')
        self.write({'image_1920': self._amazon_fetch_image(self.x_amazon_asin)})

    def _amazon_fetch_image(self, asin):
        """Immagine principale (base64) di un ASIN dal Catalog Amazon."""
        from odoo.addons.ke_amazon_sync.services.sync_engine import _best_image_url, _fetch_image_b64
        client = self._get_sp_client()
        catalog = client.get_catalog_item(asin)
        url = _best_image_url(catalog)
        img = _fetch_image_b64(url) if url else None
        if not img:
            raise UserError('Nessuna immagine disponibile su Amazon per questo prodotto.')
        return img

    def action_amazon_search_browse_node(self):
        """Apre il wizard di ricerca categoria (browse node) Amazon."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'ke.amazon.browse.node.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_product_id': self.id,
                'default_keyword': self.name or '',
            },
        }

    def action_amazon_search_product_type(self):
        """Apre il wizard di ricerca tipo prodotto Amazon."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'ke.amazon.product.type.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_product_id': self.id,
                'default_keyword': self.name or '',
            },
        }

    def action_amazon_publish(self):
        """
        Pubblica questo prodotto su Amazon.
        - Se ha già un ASIN: crea/aggiorna l'offerta (prezzo, quantità, condizione).
        - Se non ha ASIN: invia un listing completo, Amazon assegnerà l'ASIN.
        """
        self.ensure_one()

        sku = self.x_amazon_sku or self.default_code
        if not sku:
            raise UserError(
                'Configura un Codice Prodotto (SKU) prima di pubblicare su Amazon.'
            )

        client = self._get_sp_client()
        marketplace_id = client.marketplace_id
        product_type = self.x_amazon_product_type or 'PRODUCT'
        condition = self.x_amazon_condition or 'new_new'
        price = self.env['ke.amazon.listing']._price_for(self, self._amazon_client_marketplace(client), sku)
        is_fba = self.x_amazon_fulfillment == 'fba'

        if self.x_amazon_asin:
            # --- Scenario A: ASIN noto → offerta su listing esistente ---
            qty = 0 if is_fba else fbm_qty(self.env, self._amazon_main_variant(sku))
            fulfillment_code = 'AMAZON_NA' if is_fba else 'DEFAULT'
            attributes = {
                'condition_type': [{'value': condition, 'marketplace_id': marketplace_id}],
                'list_price': [{'value': price, 'currency': 'EUR', 'marketplace_id': marketplace_id}],
                'fulfillment_availability': [{
                    'fulfillment_channel_code': fulfillment_code,
                    'quantity': qty,
                    'marketplace_id': marketplace_id,
                }],
            }
            requirements = 'LISTING_OFFER_ONLY'
        else:
            # --- Scenario B: nessun ASIN → listing completo ---
            # Marca da inviare: quella che Amazon ha per il prodotto, altrimenti
            # il "Nome su Amazon" della marca di catalogo (ke_product_catalog).
            amazon_brand = self.x_amazon_brand or self.ke_brand_id.amazon_name or ''
            if not amazon_brand:
                raise UserError(
                    'Inserisci il Brand Amazon (campo "Brand Amazon"), o il "Nome su Amazon" della marca, '
                    'prima di pubblicare un nuovo listing.'
                )
            qty = fbm_qty(self.env, self._amazon_main_variant(sku))
            base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
            image_url = f'{base_url}/web/image/product.template/{self.id}/image_1920' if base_url else ''

            attributes = {
                'item_name': [{'value': self.name, 'language_tag': client.locale, 'marketplace_id': marketplace_id}],
                'brand': [{'value': amazon_brand, 'marketplace_id': marketplace_id}],
                'condition_type': [{'value': condition, 'marketplace_id': marketplace_id}],
                'list_price': [{'value': price, 'currency': 'EUR', 'marketplace_id': marketplace_id}],
                'fulfillment_availability': [{
                    'fulfillment_channel_code': 'DEFAULT',
                    'quantity': qty,
                    'marketplace_id': marketplace_id,
                }],
            }
            if image_url:
                attributes['main_product_image_locator'] = [{'media_location': image_url, 'marketplace_id': marketplace_id}]
            description = self.description_sale or self.description or ''
            if description:
                attributes['product_description'] = [{'value': str(description), 'language_tag': client.locale, 'marketplace_id': marketplace_id}]
            if self.barcode:
                attributes['externally_assigned_product_identifier'] = [{'type': 'ean', 'value': self.barcode, 'marketplace_id': marketplace_id}]
            requirements = 'LISTING'

        try:
            result = client.put_listing(sku, product_type, attributes, requirements)
        except Exception as exc:
            self.write({'x_amazon_publish_state': 'error', 'x_amazon_publish_error': str(exc)})
            raise UserError(f'Errore pubblicazione Amazon: {exc}') from exc

        status = result.get('status', '')
        issues = result.get('issues', [])
        errors = [i for i in issues if i.get('severity') == 'ERROR']
        warnings = [i for i in issues if i.get('severity') == 'WARNING']

        if errors or status == 'INVALID':
            msgs = '\n'.join(f"[{i.get('code', '?')}] {i.get('message', '')}" for i in errors) or 'Risposta non valida da Amazon.'
            self.write({'x_amazon_publish_state': 'error', 'x_amazon_publish_error': msgs})
            raise UserError(f'Amazon ha rifiutato il listing:\n{msgs}')

        vals = {
            'x_amazon_publish_error': False,
            'x_amazon_last_sync': datetime.now(),
        }
        if not self.x_amazon_sku:
            vals['x_amazon_sku'] = sku

        if self.x_amazon_asin:
            vals['x_amazon_publish_state'] = 'published'
            vals['x_amazon_status'] = 'active'
        else:
            vals['x_amazon_publish_state'] = 'pending'
        self.write(vals)

        warning_text = '\n'.join(f"[{i.get('code', '?')}] {i.get('message', '')}" for i in warnings)
        if not self.x_amazon_asin:
            msg = 'Listing inviato ad Amazon. Amazon assegnerà l\'ASIN entro qualche minuto — usa "Verifica ASIN" per recuperarlo.'
            if warning_text:
                msg += f'\n\nAvvisi:\n{warning_text}'
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {'title': 'In elaborazione', 'message': msg, 'type': 'warning', 'sticky': True},
            }
        if warning_text:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {'title': 'Pubblicato con avvisi', 'message': warning_text, 'type': 'warning', 'sticky': False},
            }

    def action_amazon_get_asin(self):
        """Recupera l'ASIN assegnato da Amazon dopo l'invio del listing (Scenario B)."""
        self.ensure_one()
        sku = self.x_amazon_sku or self.default_code
        if not sku:
            raise UserError('Nessun SKU disponibile per questa ricerca.')

        client = self._get_sp_client()
        try:
            payload = client.get_listing_item(sku)
        except Exception as exc:
            raise UserError(f'Impossibile recuperare il listing da Amazon: {exc}') from exc

        summaries = payload.get('summaries', [{}])
        s0 = summaries[0] if summaries else {}
        asin = s0.get('asin', '')
        if not asin:
            raise UserError('Amazon non ha ancora assegnato un ASIN. Attendi qualche minuto e riprova.')

        self.write({
            'x_amazon_asin': asin,
            'x_amazon_status': 'active',
            'x_amazon_publish_state': 'published',
            'x_amazon_publish_error': False,
            'x_amazon_last_sync': datetime.now(),
        })

    def action_amazon_refresh_from_catalog(self):
        """Aggiorna nome, descrizione, EAN e immagine dal Catalog Amazon."""
        self.ensure_one()
        if not self.x_amazon_asin:
            raise UserError('Questo prodotto non ha un Amazon ASIN.')

        from odoo.addons.ke_amazon_sync.services.sync_engine import (
            _fetch_image_b64, _merge_catalog,
        )
        client = self._get_sp_client()
        catalog = client.get_catalog_item(self.x_amazon_asin)
        if not catalog:
            raise UserError('Nessun dato trovato su Amazon per ASIN: ' + self.x_amazon_asin)

        product = {
            'sku': self.x_amazon_sku or '',
            'asin': self.x_amazon_asin,
            'name': self.name,
            'status': '',
            'product_type': self.x_amazon_product_type or '',
            'price': self.list_price,
            'fulfillment': self.x_amazon_fulfillment or 'fbm',
            'attributes': {},
        }
        _merge_catalog(product, catalog)

        vals = {'x_amazon_last_sync': datetime.now()}
        if product.get('name'):
            vals['name'] = product['name']
        if product.get('ean') and not self.barcode:
            vals['barcode'] = product['ean']
        if product.get('image_url'):
            img = _fetch_image_b64(product['image_url'])
            if img:
                vals['image_1920'] = img
        if product.get('product_type'):
            vals['x_amazon_product_type'] = product['product_type']
        self.write(vals)


class ProductTemplateWarehouseUsed(models.Model):
    _inherit = 'product.template'

    # Stesso nome del campo della variante (product_variant.py): nella vista condivisa template/variante
    # il template mostra la sua quantità (somma delle varianti), la variante la propria (2026-11-26).
    x_amazon_variant_qty = fields.Integer(
        'Quantità dichiarata su Amazon', compute='_compute_x_amazon_variant_qty',
        help='Del prodotto; in una famiglia la somma delle varianti (FBA: ultima giacenza vendibile letta '
             'da "Sincronizza quantità FBA").')

    @api.depends('x_amazon_qty')
    def _compute_x_amazon_variant_qty(self):
        for tmpl in self:
            tmpl.x_amazon_variant_qty = tmpl.x_amazon_qty

    @api.model
    def _warehouse_qty_parts(self, variant_ids):
        """La merce usata Grade & Resell ("FBA – Usato") a parte, non sommata alla giacenza FBA
        vendibile come nuova (2026-11-26)."""
        parts = super()._warehouse_qty_parts(variant_ids)
        if not variant_ids:
            return parts
        out = []
        Quant = self.env['stock.quant']
        for wh, (label, qty) in zip(self.env['stock.warehouse'].search([]), parts):
            used_loc = wh.amazon_fba_used_location_id
            used = sum(Quant.search([('product_id', 'in', list(variant_ids)),
                                     ('location_id', 'child_of', used_loc.id)]).mapped('quantity')) if used_loc else 0
            out.append((label, qty - used))
            if used:
                out.append((f'{label} usato', used))
        return out
