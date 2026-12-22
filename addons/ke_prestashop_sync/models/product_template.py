from odoo import api, fields, models
from odoo.exceptions import UserError


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    ps_product_id = fields.Integer(
        string='ID Prodotto PrestaShop',
        index=True,
        copy=False,
        help='ID del prodotto nel catalogo PrestaShop. 0 = non ancora sincronizzato.',
    )
    ps_sync_enabled = fields.Boolean(
        string='Sync PS attiva',
        default=True,
        help='Include questo prodotto nella sincronizzazione con PrestaShop.',
    )
    ps_last_sync_date = fields.Datetime(
        string='Ultima sync PS',
        readonly=True,
        copy=False,
    )
    ps_image_synced = fields.Boolean(
        string='Immagine caricata su PS',
        default=False,
        copy=False,
        help='True se l\'immagine principale è stata caricata su PrestaShop.',
    )
    ps_image_signature = fields.Char(
        string='Firma immagini PS', copy=False, readonly=True,
        help='Impronta delle immagini mandate al sito l\'ultima volta: se le immagini in Odoo cambiano, '
             'quelle sul sito si sostituiscono.')
    ps_image_changed = fields.Boolean(
        string='Immagini cambiate in Odoo', copy=False, readonly=True,
        help='Immagine principale o galleria cambiate dopo l\'ultimo invio: il prossimo export o la sync '
             'immagini le sostituiscono sul sito.')
    ps_image_incomplete = fields.Boolean(
        string='Immagini PS da completare',
        default=False,
        copy=False,
        help='Caricamento delle immagini interrotto a fine turno: il turno successivo '
             'carica solo quelle mancanti.',
    )

    # Categoria PS scelta sul prodotto (2026-11-12, chiesto dall'utente): per i
    # gruppi di prodotti che nell'albero del negozio vanno altrove rispetto a
    # categoria Odoo e corrispondenza Amazon, senza spostarli di categoria Odoo.
    ps_category_override_id = fields.Many2one(
        'ke.prestashop.category', string='Categoria PrestaShop forzata', ondelete='set null',
        help='Categoria principale del prodotto sul negozio, al posto di quella automatica '
             '(corrispondenza Amazon, mappatura della categoria Odoo, predefinita).')
    ps_extra_category_ids = fields.Many2many(
        'ke.prestashop.category', 'ke_ps_product_extra_category_rel', 'product_tmpl_id', 'category_id',
        string='Categorie PrestaShop aggiuntive',
        help='Altre categorie del negozio in cui compare il prodotto (es. "Offerte"), oltre alla principale.')
    ps_category_effective_id = fields.Many2one(
        'ke.prestashop.category', string='Categoria PrestaShop usata', compute='_compute_ps_category_effective',
        help='Categoria principale che l\'export manda al negozio. Vuota: la categoria PS predefinita.')
    ps_category_source = fields.Char('Origine categoria PS', compute='_compute_ps_category_effective')

    @api.depends('ps_category_override_id', 'categ_id', 'categ_id.ps_category_id')
    def _compute_ps_category_effective(self):
        for tmpl in self:
            categ, source = tmpl._ke_ps_category_with_source()
            tmpl.ps_category_effective_id = categ
            tmpl.ps_category_source = source

    def _ke_ps_category(self):
        """Categoria PS principale del prodotto; vuota = predefinita."""
        return self._ke_ps_category_with_source()[0]

    def _ke_ps_category_with_source(self):
        """(categoria PS, origine): prima quella forzata sul prodotto, poi le regole automatiche."""
        self.ensure_one()
        if self.ps_category_override_id:
            return self.ps_category_override_id, 'Forzata sul prodotto'
        return self._ke_ps_category_auto()

    def _ke_ps_category_auto(self):
        """
        Categoria PS automatica: quella mappata sulla categoria Odoo o sulla
        prima categoria padre mappata; vuota = predefinita. Estesa da
        ke_amazon_prestashop (categoria PS della corrispondenza Amazon).
        """
        categ = self.categ_id
        while categ:
            if categ.ps_category_id:
                source = 'Mappatura categoria Odoo' + (
                    '' if categ == self.categ_id else f' (da "{categ.display_name}")')
                return categ.ps_category_id, source
            categ = categ.parent_id
        return self.env['ke.prestashop.category'], 'Predefinita del negozio'

    def _ke_ps_extra_category_ids(self, main_id=0):
        """Id PS delle categorie aggiuntive, senza la principale."""
        self.ensure_one()
        return [c.ps_id for c in self.ps_extra_category_ids if c.ps_id and c.ps_id != main_id]

    # ------------------------------------------------------------------
    # Pulsanti della scheda "PrestaShop" (2026-12-21): accodano, come i wizard
    # ------------------------------------------------------------------

    def write(self, vals):
        res = super().write(vals)
        if 'image_1920' in vals:
            self._ke_ps_images_changed()
        return res

    def _ke_ps_images_changed(self):
        """
        Immagine principale o galleria cambiate (2026-12-22): il prossimo export o la sync immagini
        controllano la firma e, se diversa, sostituiscono le foto sul sito (vedi SyncEngine._push_images).
        """
        linked = self.filtered('ps_product_id')
        if linked:
            linked.sudo().write({'ps_image_synced': False, 'ps_image_changed': True})

    def action_ps_update_from_site(self):
        """Rilegge questo prodotto dal negozio; in Odoo compila solo quello che manca."""
        self.ensure_one()
        Log = self.env['ke.prestashop.sync.log']
        return Log.browse(Log.enqueue(
            'import_products', 'refresh_products_from_ps', label=f'Aggiorna da sito: {self.name}',
            validate=True, product_ids=self.ids)).action_open()

    def action_ps_update_on_site(self):
        """
        Export di questo solo prodotto, con i testi della scheda Sito web anche se il prodotto è già sul sito
        (2026-12-22: chi preme il pulsante vuole il titolo e il titolo su Google di Odoo). L'export dei prodotti scelti a mano non guarda "Sync PS attiva" né la
        marca: qui si controllano, altrimenti il pulsante rimetterebbe online un prodotto tolto apposta.
        """
        self.ensure_one()
        if not self.active:
            raise UserError('Il prodotto è archiviato: non si pubblica sul sito.')
        if self.type == 'service':
            raise UserError('È un servizio: non si pubblica sul sito.')
        if not self.ps_sync_enabled:
            raise UserError('"Sync PS attiva" è spenta per questo prodotto: accendila per pubblicarlo.')
        if self.ke_brand_id.ps_exclude:
            raise UserError(f'La marca {self.ke_brand_id.name} è impostata su "Non pubblicare sul sito".')
        Log = self.env['ke.prestashop.sync.log']
        # L'export manda anche la giacenza: prima gli ordini del sito (vedi enqueue_stock_sync).
        Log._cron_import_orders(validate=True)
        return Log.browse(Log.enqueue(
            'export_products', 'export_products_to_ps', label=f'Aggiorna su sito: {self.name}',
            validate=True, product_ids=self.ids, force_texts=True, refresh_images=True)).action_open()

    def _ke_family_after_move(self, variants, sources, emptied):
        """
        Varianti spostate in un'altra famiglia (proposte di famiglia, 2026-11-20): la combinazione PS era del
        vecchio prodotto PS, il prossimo export la ricrea sotto questa famiglia e toglie la vecchia
        (_stale_combinations). Un vecchio prodotto PS separato della variante lo disattiva l'export con
        redirect 301 (_retire_legacy_variants, lo trova per codice/EAN);
        i prodotti archiviati perché vuoti li disattiva l'export completo.
        """
        super()._ke_family_after_move(variants, sources, emptied)
        variants.filtered('ps_combination_id').write({'ps_combination_id': 0})

    def _ke_variants_renamed(self, variants):
        """Nomi delle varianti dal catalogo fornitore (2026-11-20): l'export aggiorna le combinazioni già create."""
        super()._ke_variants_renamed(variants)
        variants.filtered('ps_combination_id').write({'ps_options_dirty': True})
