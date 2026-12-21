"""
Full Import che non tocca le schede già presenti, import dei soli mancanti e di singoli SKU (2026-12-21).
"""
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ke_amazon_sync.services.sp_api_client import SpApiClient, listing_to_report_row

from .common import FakeSpApiClient, make_report_row, no_commit

MERGE = 'odoo.addons.ke_amazon_sync.services.sync_engine._merge_catalog'
ATTR_INFO = 'odoo.addons.ke_amazon_sync.services.sync_engine._get_variant_attr_info'
CARD = ('name', 'description_sale', 'default_code', 'barcode', 'weight', 'product_length', 'product_width',
        'product_height', 'list_price', 'standard_price', 'categ_id', 'ke_brand_id', 'x_amazon_parent_asin')


def _full_catalog(product, catalog, lang=None):
    """Catalogo Amazon con tutti i dati: marca, misure, testi, EAN, immagini."""
    parent = next((r['parentAsins'][0] for g in catalog.get('relationships') or []
                   for r in g['relationships']), None)
    product.update({
        'brand': 'ZZP Marca', 'weight_kg': 1.5, 'length_cm': 10, 'width_cm': 11, 'height_cm': 12,
        'description': 'Testo Amazon', 'bullet_points': ['Punto'], 'category': 'ZZP Categoria',
        'image_url': 'https://example.invalid/a.jpg', 'images': [{'url': 'https://example.invalid/a.jpg'}],
        'parent_asin': parent, 'variation_attr': ('Taglia', product['name'].split()[-1]) if parent else None,
        'ean': {'B0ZZPS0001': '8051234500018'}.get(product['asin'], ''),
    })


@tagged('post_install', '-at_install')
class TestProtectedImport(TransactionCase):

    def setUp(self):
        super().setUp()
        from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine
        self.SyncEngine = SyncEngine
        self.Log = self.env['ke.amazon.sync.log']
        self.params = self.env['ir.config_parameter'].sudo()
        self.env['res.lang']._activate_lang('it_IT')
        self.env = self.env(context=dict(self.env.context, lang='it_IT'))
        self.env['ke.amazon.marketplace'].search([]).write({'active': False})
        self.mp = self.env['ke.amazon.marketplace'].create({
            'name': 'ZZP IT', 'code': 'ZZPI', 'marketplace_id': 'ZZP_IT', 'active': True,
            'lang_id': self.env['res.lang'].search([('code', '=', 'it_IT')]).id})
        self.params.set_param('ke_amazon_sync.marketplace_id', 'ZZP_IT')
        for key, _label in self.Log.EXCLUSIVE_SYNCS:
            self.params.set_param(f'ke_amazon_sync.{key}', 'idle')
        # Scheda vecchia quasi vuota, trovata da Amazon per codice.
        self.old = self.env['product.template'].create({'name': 'Forbici mie', 'default_code': 'ZZP-S1'})
        # Famiglia vecchia con due taglie.
        attr = self.env['product.template']._ke_attribute_for_label('Taglia') or self.env['product.attribute'].create(
            {'name': 'Taglia', 'create_variant': 'always'})
        values = [self.env['product.attribute.value'].create({'attribute_id': attr.id, 'name': n})
                  for n in ('ZZPM', 'ZZPL')]
        self.family = self.env['product.template'].create({
            'name': 'Canna mia', 'x_amazon_parent_asin': 'B0ZZPPAR01',
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, [v.id for v in values])]})]})
        self.old_variants = self.family.product_variant_ids
        for n, variant in enumerate(self.old_variants, 1):
            variant.write({'x_amazon_sku': f'ZZP-F{n}', 'x_amazon_asin': f'B0ZZPF000{n}'})
        self.parents = {f'B0ZZPF000{n}': 'B0ZZPPAR01' for n in (1, 2, 3)}
        self.rows = [
            make_report_row('ZZP-S1', asin='B0ZZPS0001', name='Forbici Amazon', price='12'),
            make_report_row('ZZP-F1', asin='B0ZZPF0001', name='Canna Amazon ZZPM', price='30'),
            make_report_row('ZZP-F3', asin='B0ZZPF0003', name='Canna Amazon ZZPXL', price='40'),
            make_report_row('ZZP-N1', asin='B0ZZPN0001', name='Mulinello Nuovo', price='50'),
        ]

    def _engine(self, keep=True, **kwargs):
        engine = self.SyncEngine(self.env, FakeSpApiClient(self.parents, marketplace_id='ZZP_IT', **kwargs))
        engine.keep_structure = keep
        return engine

    def _run(self, engine, rows, update_existing=True):
        log = self.Log.create({'name': 'ZZP', 'sync_type': 'full_import'})
        with no_commit(self.env), patch(MERGE, _full_catalog):
            engine.full_import_report_rows(log, rows, 0, len(rows), update_existing)
        self.assertEqual(log.products_error, 0, log.log_lines)
        self.env.flush_all()
        self.env.invalidate_all()
        return log

    def _card(self, record, names=CARD):
        return {f: record[f] for f in names if f in record._fields}

    def _listing(self, sku):
        return self.env['ke.amazon.listing'].search([('marketplace_id', '=', self.mp.id), ('sku', '=', sku)])

    def test_old_cards_untouched_even_if_empty(self):
        old, family = self._card(self.old), self._card(self.family)
        variant_fields = ('default_code', 'barcode', 'x_amazon_image_url', 'x_amazon_gallery_pending')
        variants = [self._card(v, variant_fields) for v in self.old_variants]
        # Anche con "Aggiorna prodotti esistenti" spento gli annunci si aggiornano.
        log = self._run(self._engine(), self.rows, update_existing=False)
        self.assertEqual(self._card(self.old), old)
        self.assertEqual(self._card(self.family), family)
        self.assertEqual([self._card(v, variant_fields) for v in self.old_variants], variants)
        # Dati Amazon aggiornati.
        self.assertEqual((self.old.x_amazon_asin, self.old.x_amazon_price), ('B0ZZPS0001', 12))
        self.assertEqual(self._listing('ZZP-S1').product_id, self.old.product_variant_id)
        self.assertEqual(self._listing('ZZP-F1').product_id, self.old_variants[0])
        # Variante nuova nella famiglia vecchia, completa dei suoi dati.
        new = self.family.product_variant_ids - self.old_variants
        self.assertEqual((len(new), new.default_code, new.x_amazon_asin), (1, 'ZZP-F3', 'B0ZZPF0003'), log.log_lines)
        self.assertTrue(new.x_amazon_image_url)
        # Prodotto nuovo, completo.
        created = self._listing('ZZP-N1').product_id.product_tmpl_id
        self.assertEqual((created.name, created.weight, created.ke_brand_id.name),
                         ('Mulinello Nuovo', 1.5, 'ZZP Marca'))

    def test_without_the_box_empty_fields_are_filled(self):
        self._run(self._engine(keep=False), self.rows)
        self.assertEqual((self.old.weight, self.old.barcode), (1.5, '8051234500018'))
        self.assertTrue(self.old.ke_brand_id)

    def test_missing_rows(self):
        self._run(self._engine(), self.rows[:2])
        rows = self.rows + [make_report_row('amzn.gr.ZZP-S1-abc', asin='B0ZZPS0001')]
        self.assertEqual([r['seller-sku'] for r in self._engine().missing_report_rows(rows)], ['ZZP-F3', 'ZZP-N1'])

    def _start(self, **kwargs):
        with no_commit(self.env), patch.object(SpApiClient, 'validate_credentials', lambda self: True), \
                patch.object(type(self.Log), '_start_thread') as start:
            self.env['ke.amazon.full.import'].create(kwargs).action_start()
        start.assert_called_once()
        return self.Log.browse(int(self.params.get_param('ke_amazon_sync.import_log_id')))

    def _thread(self, log, client):
        """_thread_full_import con il cursore del test e un client finto (nessuna chiamata ad Amazon)."""
        class Registry:
            def __init__(self, _db):
                pass

            def cursor(self):
                return self

            def __enter__(self):
                return cr

            def __exit__(self, *args):
                return False
        cr = self.env.cr
        specs = []
        module = 'odoo.addons.ke_amazon_sync.services.sp_api_client.SpApiClient'
        with no_commit(self.env), patch(MERGE, _full_catalog), patch(module, lambda *a, **k: client), \
                patch('odoo.modules.registry.Registry', Registry), \
                patch.object(type(self.Log), '_REPORT_POLL_INTERVAL_S', 0), \
                patch.object(type(self.Log), 'action_start_fnsku_import', lambda *a, **k: specs.append('fnsku')), \
                patch.object(type(self.env['res.config.settings']), '_start_per_marketplace',
                             lambda s, kind: specs.append(dict(s.env.context))):
            self.Log._thread_full_import(None, self.env.uid, dict(self.env.context), log.id)
        self.env.invalidate_all()
        self.assertEqual(self.params.get_param('ke_amazon_sync.import_state'), 'idle')
        return specs

    def test_single_sku_end_to_end(self):
        last_variant = self.env['product.product'].with_context(active_test=False).search(
            [], order='id desc', limit=1).id
        row = dict(self.rows[3], **{'fulfillment-channel': 'AMAZON_EU', 'quantity': '', 'fnsku': 'X000ZZP001'})
        client = FakeSpApiClient(self.parents, marketplace_id='ZZP_IT', rows_by_sku={'ZZP-N1': row})
        log = self._start(mode='skus', skus=' ZZP-N1 \n\nZZP-N1\nZZP-MAI')
        self.assertIn('Import 2 SKU', log.name)
        started = self._thread(log, client)
        self.assertEqual((log.state, log.products_created), ('done', 1), log.log_lines)
        self.assertIn('ZZP-MAI: nessun annuncio', log.log_lines)
        listing = self._listing('ZZP-N1')
        self.assertEqual((listing.fulfillment, listing.fnsku), ('fba', 'X000ZZP001'))
        self.assertFalse(self._listing('ZZP-S1'))
        # Nessun Import FNSKU generale; specifiche solo alle varianti create ora.
        self.assertEqual([s['ke_specs_after_variant_id'] for s in started], [last_variant])

    def test_missing_end_to_end(self):
        self._run(self._engine(), self.rows[:2])
        client = FakeSpApiClient(self.parents, marketplace_id='ZZP_IT')
        client.request_listings_report = lambda: 'R1'
        client.check_report_ready = lambda report_id: 'D1'
        client.download_report_raw = lambda document_id: ''
        client.parse_report_text = lambda content: self.rows
        reports = self.env['ke.amazon.report'].search_count([])
        log = self._start(mode='missing', keep_structure=False)
        self.assertEqual(self.params.get_param('ke_amazon_sync.import_keep_structure'), 'True', 'sempre protetto')
        self.assertIn('fnsku', self._thread(log, client))
        self.assertIn('SKU senza inserzione in Odoo: 2', log.log_lines)
        self.assertEqual((log.state, log.products_created), ('done', 2), log.log_lines)
        self.assertEqual(self.env['ke.amazon.report'].search_count([]), reports)
        # Secondo giro: niente da fare, nessun Import FNSKU né specifiche.
        log = self._start(mode='missing')
        self.assertEqual(self._thread(log, client), [])
        self.assertIn('Nessun prodotto mancante', log.log_lines)

    def test_product_button_fills_skus(self):
        self._run(self._engine(), self.rows[:2])
        Wizard = self.env['ke.amazon.full.import'].with_context(default_mode='skus')
        for record, expected in ((self.old, 'ZZP-S1'), (self.family, 'ZZP-F1\nZZP-F2'),
                                 (self.old_variants[1], 'ZZP-F2')):
            wizard = Wizard.with_context(active_model=record._name, active_id=record.id).create({})
            self.assertEqual((wizard.mode, wizard.skus, wizard.keep_structure), ('skus', expected, True))
        with self.assertRaises(UserError):
            Wizard.create({'skus': ' \n'}).action_start()

    def test_cron_is_off_and_uses_catalog_language(self):
        cron = self.env.ref('ke_amazon_sync.cron_import_missing')
        self.assertFalse(cron.active)
        started = []
        with no_commit(self.env), patch.object(SpApiClient, 'validate_credentials', lambda self: True), \
                patch.object(type(self.Log), '_start_thread', lambda s, *a: started.append(s.env.context.get('lang'))):
            self.Log.with_context(lang=None)._cron_import_missing()
            self.Log.with_context(lang=None)._cron_import_missing()   # già in corso: salta senza errori
        self.assertEqual(started, ['it_IT'])
        self.assertEqual(self.params.get_param('ke_amazon_sync.import_only_missing'), 'True')

    def test_listing_to_report_row(self):
        self.assertIsNone(listing_to_report_row('X', {'summaries': []}))
        summary = {'asin': 'B0ZZPX0001', 'itemName': 'Nome', 'status': ['BUYABLE', 'DISCOVERABLE'],
                   'createdDate': '2026-10-08T15:56:15.123Z', 'fnSku': 'X0001'}
        fba = listing_to_report_row('X', {
            'summaries': [summary],
            'offers': [{'offerType': 'B2B', 'price': {'amount': '9'}}, {'offerType': 'B2C', 'price': {'amount': '12.50'}}],
            'fulfillmentAvailability': [{'fulfillmentChannelCode': 'AMAZON_EU'}]})
        parsed = self.SyncEngine._parse_listing_report(fba)
        self.assertEqual((parsed['price'], parsed['fulfillment'], parsed['qty_available'], parsed['status'], fba['fnsku']),
                         (12.5, 'fba', None, 'BUYABLE', 'X0001'))
        self.assertEqual(str(parsed['open_date']), '2026-10-08 15:56:15')
        fbm = listing_to_report_row('X', {
            'summaries': [dict(summary, status=[])],
            'attributes': {'purchasable_offer': [{'our_price': [{'schedule': [{'value_with_tax': 7.9}]}]}]},
            'fulfillmentAvailability': [{'fulfillmentChannelCode': 'DEFAULT', 'quantity': 4}]})
        parsed = self.SyncEngine._parse_listing_report(fbm)
        self.assertEqual((parsed['price'], parsed['fulfillment'], parsed['qty_available'], parsed['status'], fbm['fnsku']),
                         (7.9, 'fbm', 4, 'INACTIVE', ''))
