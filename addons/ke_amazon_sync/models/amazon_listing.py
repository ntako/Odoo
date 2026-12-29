import re

from odoo import api, fields, models


class AmazonListing(models.Model):
    _name = 'ke.amazon.listing'
    _description = 'Inserzione Amazon (marketplace × SKU)'
    _rec_name = 'sku'

    # Scoped per VARIANTE (product.product), non per template: ogni variante
    # di una famiglia ha il proprio SKU/ASIN/FNSKU/prezzo/quantità per
    # marketplace — un'unica riga per famiglia avrebbe fatto sovrascrivere
    # silenziosamente i dati di una sorella dall'altra (bug reale corretto
    # nel refactor del 2026-10-23, vedi TASK.md). Per i prodotti semplici
    # (1 sola variante) non cambia nulla in pratica.
    # ondelete='cascade': se Odoo elimina una variante (es. ricalcolo
    # combinazioni attributi), la riga listing collegata sparisce con lei —
    # comportamento corretto, nessun orfano.
    product_id = fields.Many2one(
        'product.product', string='Variante', required=True, ondelete='cascade', index=True,
    )
    marketplace_id = fields.Many2one(
        'ke.amazon.marketplace', string='Marketplace', required=True, index=True,
    )

    sku = fields.Char('SKU', index=True)
    asin = fields.Char('ASIN', index=True)
    brand = fields.Char(
        'Marca su Amazon', help='Marca del prodotto su QUESTO marketplace, com\'è nel catalogo Amazon.',
    )
    item_name = fields.Char(
        'Titolo Amazon', help="Titolo dell'annuncio su questo marketplace, nella sua lingua "
                             "(dal report listing del Full Import). Usato per il nome delle "
                             "famiglie (parte comune ai titoli delle varianti).",
    )
    parent_asin = fields.Char(
        'Parent ASIN (marketplace)', index=True,
        help='Famiglia a cui Amazon assegna la variante su QUESTO marketplace (Catalog API). '
             'Può differire da quella del prodotto in Odoo (x_amazon_parent_asin, dal '
             'marketplace che ha creato la famiglia): Amazon non raggruppa sempre allo stesso '
             'modo su tutti i marketplace. Vuoto per i prodotti semplici o se non noto.',
    )
    fnsku = fields.Char('FNSKU')
    open_date = fields.Datetime(
        'Aperto su Amazon', readonly=True,
        help="Data di apertura dell'annuncio (colonna open-date del report annunci). Tra più "
             "SKU dello stesso prodotto, a parità di stato, il più recente è lo SKU principale.",
    )
    manual_product = fields.Boolean(
        'Abbinato a mano', default=False,
        help="Il prodotto di questo annuncio è stato scelto a mano: gli import non lo spostano "
             "su un altro prodotto anche se l'abbinamento automatico (ASIN, SKU) direbbe altro. "
             "Si attiva da solo quando si cambia la variante dell'annuncio.",
    )
    product_type = fields.Char('Amazon Product Type')

    status = fields.Selection([
        ('active', 'Attivo'),
        ('inactive', 'Inattivo'),
        ('not_listed', 'Non listato'),
        ('found_manufacturer', 'Trovato (produttore)'),
        ('pending', 'In attesa'),
        ('error', 'Errore'),
    ], string='Stato Amazon', index=True)

    fulfillment = fields.Selection([
        ('fba', 'FBA (Amazon Logistics)'),
        ('fbm', 'FBM (Merchant)'),
    ], string='Fulfillment', help='FBA: Amazon gestisce le spedizioni. FBM: spedisci tu.')

    price = fields.Float('Prezzo Amazon (attuale)', readonly=True)
    # Commissioni stimate da Amazon (Product Fees API) per il prezzo fee_price,
    # nella valuta del marketplace: "Aggiorna commissioni Amazon" (2026-11-06).
    fee_total = fields.Float('Commissioni Amazon', readonly=True)
    fee_referral = fields.Float('Commissione di vendita', readonly=True)
    fee_fulfillment = fields.Float('Tariffa logistica FBA', readonly=True)
    fee_other = fields.Float('Altre commissioni', readonly=True)
    fee_price = fields.Float('Prezzo della stima', readonly=True)
    fee_date = fields.Datetime('Data stima commissioni', readonly=True)
    fee_error = fields.Char('Errore stima commissioni', readonly=True)
    # Prezzo che "Sync prezzo" manderebbe (listino e IVA del marketplace),
    # salvato per poterlo filtrare nell'Analisi prezzi (2026-11-08): si
    # aggiorna con "Ricalcola prezzi con sync" e a fine "Aggiorna commissioni".
    price_manual = fields.Float(
        'Prezzo manuale', digits='Product Price',
        help='Prezzo da mandare ad Amazon per questo annuncio, così come appare su Amazon: IVA '
             'inclusa, nella valuta del marketplace. Se compilato vale lui, senza listino né '
             'ricalcolo dell\'IVA. Vuoto: listino del marketplace (o "Amazon") sul prezzo base, '
             'più l\'IVA del paese.',
    )
    price_sync = fields.Float('Prezzo con sync', readonly=True)
    price_sync_error = fields.Char('Errore prezzo con sync', readonly=True)
    qty = fields.Integer('Quantità Amazon (FBA)', readonly=True)
    # Campo SEPARATO da 'qty', uso esclusivo di sync_fba_quantities_page
    # (marketplace dedicato, non pooled) per decidere quanto consumare dal
    # transito — mai scritto da Full Import/riconciliazione, a differenza
    # di 'qty' che riflette invece l'ultimo dato Amazon visto da QUALSIASI
    # sync (voluto, per la visualizzazione). Prima la sync FBA leggeva/
    # scriveva 'qty' per questo stesso scopo: un Full Import nel frattempo
    # lo sovrascriveva con la propria 'qty_available' (fonte e momento
    # diversi dall'inventario FBA reale), facendo leggere alla sync FBA
    # successiva un "precedente" che non rifletteva l'ultimo valore
    # davvero sincronizzato da lei — causa di un consumo spurio o mancato
    # dal transito indipendente dal bug fra sorelle già corretto. Trovato
    # in revisione, vedi TASK.md "Giacenze".
    fba_qty_snapshot = fields.Integer(
        'Ultima giacenza FBA sincronizzata (interno)', readonly=True,
        help="Uso interno di sync_fba_quantities_page per il confronto con il transito — "
             "non toccato da nessun'altra sync, a differenza di 'Quantità Amazon (FBA)'.",
    )

    category = fields.Char('Categoria Amazon')
    browse_node_id = fields.Char('Amazon Browse Node ID')

    condition = fields.Selection([
        ('new_new', 'Nuovo'),
        ('used_like_new', 'Usato — Come nuovo'),
        ('used_very_good', 'Usato — Molto buono'),
        ('used_good', 'Usato — Buono'),
        ('used_acceptable', 'Usato — Accettabile'),
    ], string='Condizione Amazon', default='new_new')

    publish_state = fields.Selection([
        ('not_published', 'Non pubblicato'),
        ('pending', 'In elaborazione'),
        ('published', 'Pubblicato'),
        ('error', 'Errore'),
    ], string='Stato pubblicazione', default='not_published', readonly=True)
    publish_error = fields.Text('Errore pubblicazione', readonly=True)

    found_by_manufacturer = fields.Boolean(
        'Presente su Amazon (produttore)',
        help='True se il prodotto è già listato su questo marketplace da un altro venditore.',
    )

    sync_price = fields.Boolean('Sync prezzo', default=False)
    sync_qty = fields.Boolean('Sync quantità', default=False,
                               help='Attivo solo per FBM.')
    last_sync = fields.Datetime('Ultima sync', readonly=True)
    sync_error = fields.Text('Errore sync', readonly=True)

    # Sintassi Odoo 19: vedi commento in amazon_marketplace.py.
    # Un annuncio è marketplace + SKU; una variante può averne più d'uno
    # sullo stesso marketplace (Amazon ammette più SKU sullo stesso ASIN:
    # "TUB-20104" e "TUB-20104-in comune", vecchio SKU e nuovo con "+").
    # Fino al 2026-11-05 il vincolo era unique(product_id, marketplace_id):
    # il secondo SKU sovrascriveva il primo o, su una riga senza ASIN,
    # diventava un prodotto doppio (migrazione 19.0.1.3.0).
    _marketplace_sku_uniq = models.Constraint(
        'unique(marketplace_id, sku)',
        'Esiste già un annuncio con questo SKU su questo marketplace.',
    )

    def write(self, vals):
        # Variante cambiata a mano (non da un import, che passa ke_import_listing):
        # l'abbinamento diventa manuale e gli import non lo toccano più.
        if 'product_id' in vals and 'manual_product' not in vals and not self.env.context.get('ke_import_listing'):
            vals = dict(vals, manual_product=True)
        return super().write(vals)

    @api.model
    def _right_variant_for_sku(self, variant, sku):
        """
        Variante giusta per uno SKU Amazon dentro la famiglia di 'variant' (2026-12-10). Se lo SKU senza "+"
        è esattamente il codice di UN'ALTRA variante della stessa famiglia, l'annuncio è di quella: prima
        l'import lo lasciava sulla variante trovata per ASIN o per un altro SKU (TRA-034-82-650+, la 6500,
        sulla variante 1500; 133 annunci su 30 famiglie nella copia del 27/11), e ordini, prezzi e giacenze
        FBA finivano sulla taglia sbagliata.
        Non cambia nulla (ritorna 'variant') nei casi dubbi:
        - codici "quasi uguali" (uno inizia con l'altro: "PFS-1532034." e "PFS-1532034", "TUB-24214BIS",
          "TUB-20105-in comune…"): doppioni della stessa variante, da guardare a mano;
        - annunci incrociati: la variante "giusta" ha già un annuncio con il codice di quella attuale
          (SPRO-4621-104/105 scambiati), da guardare a mano.

        Se il codice non è di nessuna variante della famiglia, vale anche una variante di un'ALTRA famiglia
        (2026-12-29): LNF-NM99990008+, il cappellino, finito su LNF-2990010 dopo la riorganizzazione della
        famiglia "Lineaeffe N/A" (lo SKU era rimasto sulla variante sbagliata, e anche gli annunci nuovi
        andavano lì). Solo con UNA variante attiva con quel codice, e solo se quella attuale non ha annunci
        col proprio codice: se li ha, Amazon tiene i due SKU sulla stessa pagina (PFS-1600406+ Shakespeare
        sull'ASIN del Greys PFS-1326000) e stabilire se sono lo stesso articolo spetta a una persona.
        """
        target, _other_family = self._right_variant_target(variant, sku)
        return target or variant

    @api.model
    def _right_variant_target(self, variant, sku):
        """
        (variante giusta, True se di un'altra famiglia) per _right_variant_for_sku; (vuoto, False) se
        l'annuncio resta su 'variant' (codice uguale o quasi, nessuna variante con quel codice, casi dubbi).
        """
        Product = self.env['product.product']
        code = re.sub(r'\++$', '', (sku or '').strip())
        if not variant or not code:
            return Product, False
        current = variant.default_code or ''
        if current == code or (current and (current.startswith(code) or code.startswith(current))):
            return Product, False
        target = variant.product_tmpl_id.product_variant_ids.filtered(lambda v: v.default_code == code)
        other_family = False
        if not target:
            target = Product.search([('default_code', '=', code), ('id', '!=', variant.id)], limit=2)
            other_family = True
        if len(target) != 1:
            return Product, False
        own = self.sudo().search([('product_id', 'in', (target | variant).ids)])
        if current and any(re.sub(r'\++$', '', l.sku or '') == current for l in own if l.product_id == target):
            return Product, False
        if other_family and current and any(re.sub(r'\++$', '', l.sku or '') == current
                                            for l in own if l.product_id == variant):
            return Product, False
        return target, other_family

    def _price_to_send(self):
        """
        Prezzo da mandare ad Amazon per questo annuncio (2026-11-09): il prezzo
        manuale se c'è, così com'è; altrimenti listino del marketplace (o
        "Amazon") sul prezzo base più IVA del paese (compute_amazon_sale_price).
        """
        self.ensure_one()
        if self.price_manual:
            return round(self.price_manual, 2)
        return self.product_id.get_amazon_sale_price(self.marketplace_id)

    @api.model
    def _price_for(self, product, marketplace, sku):
        """Prezzo da mandare per lo SKU sul marketplace (prodotto o variante): quello dell'annuncio se c'è."""
        listing = self.search([('marketplace_id', '=', marketplace.id), ('sku', '=', sku)], limit=1) \
            if marketplace and sku else self.browse()
        if listing.price_manual:
            return round(listing.price_manual, 2)
        return product.get_amazon_sale_price(marketplace or None)

    def action_fix_current_price(self):
        """Il prezzo attuale su Amazon diventa il prezzo manuale (la sync non lo cambierà)."""
        for listing in self.filtered(lambda l: l.price > 0):
            listing.write({'price_manual': listing.price, 'price_sync': listing.price, 'price_sync_error': False})

    def action_clear_manual_price(self):
        """Torna al prezzo da listino."""
        self.write({'price_manual': 0.0})
        self._compute_sync_prices(self)

    @api.model
    def _compute_sync_prices(self, listings=None):
        """
        Prezzo che la sync prezzi manderebbe ad Amazon per ogni annuncio
        attivo con prezzo (compute_amazon_sale_price: listino e IVA del
        marketplace, valuta del marketplace). Nessuna chiamata Amazon. Un
        calcolo impossibile (es. tasso di cambio mancante) lascia 0 e il
        motivo. Ritorna (calcolati, errori).
        """
        from odoo.exceptions import UserError
        if listings is None:
            listings = self.search([('status', '=', 'active'), ('price', '>', 0)])
        done = errors = 0
        for listing in listings:
            try:
                value = listing._price_to_send()
                vals = {'price_sync': value, 'price_sync_error': False}
                done += 1
            except UserError as exc:
                vals = {'price_sync': 0.0, 'price_sync_error': str(exc)[:250]}
                errors += 1
            if abs(listing.price_sync - vals['price_sync']) > 0.001 or listing.price_sync_error != vals['price_sync_error']:
                listing.write(vals)
        return done, errors

    @api.model
    def _main_for(self, variant, marketplace):
        """
        Annuncio principale della variante sul marketplace, quando serve
        UN annuncio (giacenza FBA da mostrare, condizione senza SKU): prima
        gli attivi, poi quello con lo SKU principale della variante, poi il
        più recente. Vuoto se la variante non ha annunci lì.
        """
        if not variant or not marketplace:
            return self.browse()
        listings = self.search([('product_id', '=', variant.id), ('marketplace_id', '=', marketplace.id)])
        if len(listings) <= 1:
            return listings
        main_sku = variant._amazon_main_sku()
        return listings.sorted(lambda l: (l.status != 'active', l.sku != main_sku, -l.id))[:1]
