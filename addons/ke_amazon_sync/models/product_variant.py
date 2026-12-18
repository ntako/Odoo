from odoo import api, fields, models
from odoo.exceptions import UserError

from .product_template import compute_amazon_sale_price


class ProductProduct(models.Model):
    _inherit = 'product.product'

    x_amazon_asin = fields.Char(
        'Amazon ASIN (variante)', index=True, copy=False,
        help='ASIN del child ASIN Amazon per questa specifica variante.',
    )
    x_amazon_sku = fields.Char(
        'Amazon SKU (variante)', index=True, copy=False,
        help='SKU Amazon per questa specifica variante.',
    )
    x_amazon_image_url = fields.Char(
        'URL immagine Amazon', copy=False, readonly=True,
        help="Immagine principale (MAIN) dal catalogo Amazon, salvata dal Full Import "
             "senza scaricarla: la scarica poi 'Scarica immagini mancanti', che parte da "
             "solo a fine Full Import, senza dover richiamare il Catalog API.",
    )
    x_amazon_gallery_pending = fields.Json(
        'Galleria Amazon da salvare (interno)', copy=False, readonly=True,
        help="Immagini Amazon raccolte dal Full Import (indirizzi, ruoli, dimensioni), "
             "trasferite nella galleria (ke.product.media) da 'Scarica immagini mancanti' "
             "a fine catena e poi svuotate: durante l'import basta una scrittura per riga.",
    )
    x_amazon_sku_previous = fields.Char(
        'SKU Amazon precedente (variante)', copy=False, readonly=True,
        help='Ultimo SKU sostituito dalla riconciliazione quando Amazon riassegna lo '
             'SKU di questa variante (es. rifornimento). Solo indicazione informativa.',
    )
    x_amazon_fnsku = fields.Char(
        'FNSKU (variante)', index=True, copy=False,
        help='FNSKU di questa specifica variante, per le famiglie con più varianti '
             '(ogni variante ha un suo SKU e quindi un suo FNSKU). Per un prodotto '
             'semplice resta vuoto: l\'FNSKU è quello del template. Popolato da '
             '"Import FNSKU" per i marketplace con magazzino FBA condiviso (Pan-EU).',
    )

    # Uso esclusivo di sync_fba_quantities_page per il ramo POOLED (pool
    # fisico unico condiviso da più marketplace, es. IT/DE/ES/FR Pan-EU):
    # per decidere quanto consumare dal transito serve un "precedente" per
    # VARIANTE E POOL FISICO, non per singolo marketplace — altrimenti due
    # marketplace pooled sincronizzati nello stesso giro (stesso ASIN,
    # stessa giacenza fisica reale) leggono ciascuno il proprio "precedente"
    # mai aggiornato dall'altro e consumano ENTRAMBI lo stesso incremento
    # reale dal transito (doppio consumo per una sola spedizione davvero
    # ricevuta). Mai scritto da Full Import/riconciliazione, a differenza
    # di ke.amazon.listing.qty. Trovato in revisione, vedi TASK.md
    # "Giacenze".
    x_amazon_fba_qty_snapshot = fields.Integer(
        'Ultima giacenza FBA pooled sincronizzata (interno)', copy=False,
        help='Uso interno di sync_fba_quantities_page (marketplace pooled) per il confronto '
             'con il transito — condiviso fra tutti i marketplace dello stesso pool fisico.',
    )

    # Un'inserzione per variante × marketplace — vedi amazon_listing.py.
    # Copre sia i marketplace "pooled" (via _upsert_listing, sku/asin/prezzo/
    # stato) sia quelli "dedicati" come UK (anche fnsku/qty, non duplicabili
    # sui campi condivisi x_amazon_fnsku/x_amazon_qty del pool).
    # "Quantità dichiarata su Amazon" sulla scheda di una VARIANTE (2026-11-26): x_amazon_qty è del
    # template, in una famiglia mostrava la quantità di un'altra taglia.
    x_amazon_variant_qty = fields.Integer(
        'Quantità dichiarata su Amazon', compute='_compute_x_amazon_variant_qty',
        help='Di questa variante. FBA: ultima giacenza vendibile letta da "Sincronizza quantità FBA" '
             '(pool europeo). FBM: quantità delle sue inserzioni FBM.')

    @api.depends('x_amazon_fba_qty_snapshot', 'x_amazon_listing_ids.qty', 'x_amazon_listing_ids.fulfillment',
                 'product_tmpl_id.x_amazon_qty', 'product_tmpl_id.x_amazon_fulfillment')
    def _compute_x_amazon_variant_qty(self):
        for variant in self:
            tmpl = variant.product_tmpl_id
            if len(tmpl.product_variant_ids) <= 1:
                variant.x_amazon_variant_qty = tmpl.x_amazon_qty
            elif tmpl.x_amazon_fulfillment == 'fbm':
                fbm = variant.x_amazon_listing_ids.filtered(lambda l: l.fulfillment == 'fbm')
                variant.x_amazon_variant_qty = max(fbm.mapped('qty') or [0])
            else:
                variant.x_amazon_variant_qty = variant.x_amazon_fba_qty_snapshot

    x_amazon_listing_ids = fields.One2many(
        'ke.amazon.listing', 'product_id', string='Inserzioni per marketplace',
    )
    x_amazon_resell_offer_ids = fields.One2many(
        'ke.amazon.resell.offer', 'product_id', string='Offerte usato Amazon',
    )

    def _amazon_main_sku(self):
        """
        SKU principale della variante: quello che il prodotto porta in Odoo
        (spedizioni, etichette, abbinamenti). Gli altri SKU Amazon dello
        stesso prodotto sono solo annunci in più (ke.amazon.listing).
        """
        self.ensure_one()
        tmpl = self.product_tmpl_id
        single = len(tmpl.product_variant_ids) <= 1
        return (self.x_amazon_sku or (single and tmpl.x_amazon_sku)
                or self.default_code or '')

    def _get_amazon_fnsku(self):
        """
        FNSKU da stampare in etichetta per questa variante: il suo, se ce l'ha
        (famiglia con più varianti), altrimenti quello del template — ma solo
        se il template ha un'unica variante: su una famiglia l'FNSKU del
        template non identifica nessuna variante precisa, meglio vuoto che
        un'etichetta sbagliata su un'unità fisica reale.
        """
        self.ensure_one()
        if self.x_amazon_fnsku:
            return self.x_amazon_fnsku
        if len(self.product_tmpl_id.product_variant_ids) <= 1:
            return self.product_tmpl_id.x_amazon_fnsku or ''
        return ''

    def _get_amazon_condition_label(self):
        """
        Condizione da stampare sull'etichetta FNSKU ('Nuovo', 'Usato — …'),
        come sull'etichetta generata da Amazon (richiesto dall'utente il
        2026-10-30). Fonte: la condizione sincronizzata da Amazon con la sync
        giacenze FBA (SyncEngine._store_item_conditions) sull'inserzione della
        variante — la più recente se ce ne sono su più marketplace — poi
        quella del template, infine 'Nuovo'.
        """
        self.ensure_one()
        listings = self.x_amazon_listing_ids.sorted(
            lambda l: l.last_sync or fields.Datetime.to_datetime('1970-01-01'), reverse=True,
        )
        condition = (listings[:1].condition or self.product_tmpl_id.x_amazon_condition or 'new_new')
        return dict(self.env['ke.amazon.listing']._fields['condition'].selection).get(condition, 'Nuovo')

    def _amazon_check_fba_ready(self):
        """Blocca un prodotto che non si può mandare in FBA: senza FNSKU non si sa se va etichettato."""
        self.ensure_one()
        if not self._get_amazon_fnsku():
            raise UserError(
                f'{self.display_name}: FNSKU non ancora importato. Se il prodotto è su Amazon FBA esegui '
                f'"Import FNSKU", altrimenti toglilo dalla spedizione.'
            )

    def _amazon_fnsku_needs_label(self):
        """
        True se il valore FNSKU di questa variante va stampato fisicamente,
        False se è in realtà l'ASIN (prefisso 'B0', non 'X0') — il prodotto
        traccia tramite il codice del produttore già sull'unità (marchio
        proprio idoneo all'esenzione, es. Amazon Brand Registry): nessuna
        etichetta aggiuntiva serve. Verificato sui dati reali di questo
        venditore il 2026-10-29 (non solo dedotto): circa il 45% dei valori
        FNSKU già importati inizia con 'B0' invece di 'X0' (il prefisso di
        un vero FNSKU generato da Amazon) — una minoranza consistente, non
        un caso raro da ignorare.
        Chiamare solo dopo aver verificato che _get_amazon_fnsku() non sia
        vuoto: "FNSKU non ancora importato" è un caso diverso (va bloccato
        con un errore esplicito), non va confuso con "non serve etichetta".
        """
        self.ensure_one()
        fnsku = self._get_amazon_fnsku()
        return bool(fnsku) and not fnsku.upper().startswith('B0')

    # ------------------------------------------------------------------
    # Pulsanti della scheda "Amazon" (2026-12-18)
    # ------------------------------------------------------------------
    # La scheda Amazon è la stessa per prodotto e variante, quindi i pulsanti chiamano questi metodi anche su
    # product.product, che dal template eredita i campi ma non i metodi ("The method … does not exist").

    def _amazon_single_template(self):
        """Il prodotto, se questa è la sua unica variante. In una famiglia l'azione varrebbe per un'altra variante."""
        self.ensure_one()
        if len(self.product_tmpl_id.product_variant_ids) > 1:
            raise UserError(f'{self.display_name} fa parte di una famiglia con più varianti: questa azione si usa '
                            'dalla scheda del prodotto.')
        return self.product_tmpl_id

    def action_amazon_download_image(self):
        """Immagine principale dell'ASIN di QUESTA variante; in una famiglia resta sulla variante."""
        self.ensure_one()
        tmpl = self.product_tmpl_id
        asin = self.x_amazon_asin or (len(tmpl.product_variant_ids) <= 1 and tmpl.x_amazon_asin)
        if not asin:
            raise UserError('Questa variante non ha un Amazon ASIN.')
        self.write({'image_1920': tmpl._amazon_fetch_image(asin)})

    def action_amazon_publish(self):
        return self._amazon_single_template().action_amazon_publish()

    def action_amazon_get_asin(self):
        return self._amazon_single_template().action_amazon_get_asin()

    def action_amazon_refresh_from_catalog(self):
        return self._amazon_single_template().action_amazon_refresh_from_catalog()

    def action_amazon_sync_price_qty(self):
        return self._amazon_single_template().action_amazon_sync_price_qty()

    # Tipo prodotto e categoria Amazon sono del prodotto, uguali per tutte le varianti.
    def action_amazon_search_product_type(self):
        return self.product_tmpl_id.action_amazon_search_product_type()

    def action_amazon_search_browse_node(self):
        return self.product_tmpl_id.action_amazon_search_browse_node()

    def get_amazon_sale_price(self, marketplace=None):
        """
        Prezzo IVA inclusa da comunicare ad Amazon per questa variante: lst_price
        (prezzo template + extra variante) con listino e IVA del marketplace
        (vedi compute_amazon_sale_price); senza marketplace: listino 'Amazon'.
        """
        self.ensure_one()
        return compute_amazon_sale_price(self, self.lst_price, marketplace)
