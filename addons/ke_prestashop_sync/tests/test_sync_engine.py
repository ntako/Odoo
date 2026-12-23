"""Test del SyncEngine con un client PrestaShop finto (nessuna chiamata di rete)."""

import base64
import json
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.ke_prestashop_sync.services.ps_api_client import (
    PsApiClient, PsResourceNotFound)
from odoo.addons.ke_prestashop_sync.services.sync_engine import SyncEngine
from odoo.addons.ke_product_catalog.models.product_website import _plain


@tagged('post_install', '-at_install')
class TestPsApiClient(TransactionCase):

    def test_php_warnings_only_response_is_success(self):
        class Resp:
            def __init__(self, status, payload):
                self.status_code, self._payload, self.ok, self.text = status, payload, status < 400, str(payload)
            def json(self):
                return self._payload
        warn = {'product': {'id': '34436'}, 'errors': [{'code': 3, 'message': '[PHP Warning #2] Undefined array key 2'}]}
        PsApiClient._check(PsApiClient.__new__(PsApiClient), Resp(500, warn), 'POST products')
        real = {'errors': [{'code': 84, 'message': 'La proprietà Product->meta_description non è valida'}]}
        with self.assertRaises(Exception):
            PsApiClient._check(PsApiClient.__new__(PsApiClient), Resp(500, real), 'POST products')
        self.assertEqual(PsApiClient._clean_meta('Mulinello <b>{top}</b> = 5'), 'Mulinello b top /b 5')

    def test_upload_image_id_when_ps_sends_the_image_back(self):
        """PS 8 risponde al caricamento con l'immagine, non con l'ID (2026-12-22): ID dall'elenco, il più alto."""
        class Resp:
            status_code, ok, content, text = 200, True, b'\xff\xd8\xff\xe0JFIF', '\ufffd\ufffdJFIF'

            def json(self):
                raise ValueError('non JSON')
        client = PsApiClient.__new__(PsApiClient)
        client._url, client._key = 'http://ps', 'k'
        with patch('requests.post', return_value=Resp()), \
                patch.object(PsApiClient, 'get_product_image_ids', return_value=[20994, 21002, 20995]):
            self.assertEqual(client.upload_product_image(3427, b'\xff\xd8\xff'), 21002)

    def test_empty_shop_lists(self):
        """Negozio vuoto: PS risponde [] invece di {"products": [...]} (2026-11-29, errore in produzione)."""
        client = PsApiClient.__new__(PsApiClient)
        with patch.object(PsApiClient, '_get_json', return_value=[]):
            self.assertEqual(client.get_product_ids(), [])
            self.assertEqual(client.get_stock_availables(5), [])
            self.assertEqual(client.get_order_ids(), [])
        with patch.object(PsApiClient, '_get_json', return_value={'products': {'id': '7'}}):
            self.assertEqual(client.get_product_ids(), [7], 'un solo elemento come dict')
        with patch.object(PsApiClient, '_get_json', return_value={'orders': [{'id': '3'}, {'id': '4'}]}):
            self.assertEqual(client.get_order_ids(), [3, 4])

    def test_reset_orphaned_links_on_empty_shop(self):
        tmpl = self.env['product.template'].create({'name': 'ZZO Orfano', 'type': 'consu', 'ps_product_id': 40})
        variant = tmpl.product_variant_ids
        variant.write({'ps_legacy_product_id': 41, 'ps_variant_product_id': 42})
        engine = SyncEngine(self.env, type('C', (), {'get_product_ids': lambda self: []})())
        with patch.object(self.env.cr, 'commit', lambda: None):
            self.assertEqual(engine.reset_orphaned_ps_links(), 1)
        self.assertEqual((tmpl.ps_product_id, variant.ps_legacy_product_id, variant.ps_variant_product_id), (0, 0, 0))

    def test_single_resource_list_or_dict(self):
        """2026-12-09: con display=full PS risponde {"orders": [...]} anche per un id: ordini senza cliente,
        sync prezzi che rimandava tutto (prezzo PS letto come 0)."""
        client = PsApiClient.__new__(PsApiClient)
        with patch.object(PsApiClient, '_get_json', return_value={'products': [{'id': 5, 'price': '9.5'}]}):
            self.assertEqual(client.get_product(5)['price'], '9.5')
        with patch.object(PsApiClient, '_get_json', return_value={'customer': {'email': 'a@b.it'}}):
            self.assertEqual(client.get_customer(2)['email'], 'a@b.it')
        with patch.object(PsApiClient, '_get_json', return_value=[]):
            self.assertEqual(client.get_order(3), {})

    def test_bulk_prices_in_chunks(self):
        """Prezzi letti in blocco, 100 id per richiesta, solo id e prezzo (2026-12-11)."""
        client = PsApiClient.__new__(PsApiClient)
        calls = []

        def fake_get(_self, resource, params=None):
            calls.append((resource, params['display']))
            ids = params['filter[id]'].strip('[]').split('|')
            return {resource: [{'id': i, 'price': '1.500000'} for i in ids if i != '7']}

        with patch.object(PsApiClient, '_get_json', fake_get):
            prices = client.get_product_prices(list(range(1, 251)) + [0, 5])
            self.assertEqual(client.get_combination_prices([]), {})
        self.assertEqual(calls, [('products', '[id,price]')] * 3)
        self.assertEqual((len(prices), prices[1]), (249, 1.5))
        self.assertNotIn(7, prices, 'id che PS non restituisce: mancano')

    def test_find_combinations_by_reference(self):
        """Ricerca in blocco; niente riferimenti che cambierebbero il filtro, niente righe non richieste."""
        client = PsApiClient.__new__(PsApiClient)
        calls = []

        def fake_get(_self, resource, params=None):
            calls.append(params['filter[reference]'])
            return {resource: [{'id': '9', 'id_product': '4', 'reference': 'A1'},
                               {'id': '10', 'id_product': '5', 'reference': 'a1'}]}

        with patch.object(PsApiClient, '_get_json', fake_get):
            self.assertEqual(client.find_combinations_by_reference(['A1', 'B|2', 'C,3', '', None]), [(9, 4, 'A1')])
            self.assertEqual(client.find_combinations_by_reference(['B|2', '']), [])
        self.assertEqual(calls, ['[A1]'])
        with patch.object(PsApiClient, '_get_json', lambda *a, **k: []):
            self.assertEqual(client.find_combinations_by_reference(['A1']), [])

    def test_clean_reference(self):
        self.assertEqual(PsApiClient._clean_reference('ART#12=3;{x}'), 'ART123x')
        self.assertEqual(len(PsApiClient._clean_reference('R' * 100)), 64)
        self.assertEqual(PsApiClient._clean_reference('  ABC/1 2  '), 'ABC/1 2')
        self.assertEqual(PsApiClient._clean_reference(None), '')


class TestPsPostId(TransactionCase):
    """ID della risorsa creata letto dalla risposta JSON, anche per i nomi in "-ies" (2026-11-17)."""

    def test_post_returns_id_for_categories_and_products(self):
        from unittest.mock import MagicMock
        client = PsApiClient.__new__(PsApiClient)
        client._url, client._ps_key_param = 'http://x', lambda: {}
        client._check = lambda resp, what: None
        for resource, payload in (('categories', {'category': {'id': 77}}), ('products', {'product': {'id': 88}})):
            resp = MagicMock()
            resp.json.return_value = payload
            with patch('requests.post', return_value=resp):
                self.assertEqual(client._post_xml(resource, b'<x/>'), payload[resource[:-3] + 'y' if resource.endswith('ies') else resource[:-1]]['id'])


class FakePsClient:
    """Implementa la sola superficie usata dal SyncEngine, in memoria."""

    def __init__(self):
        self.created_products = []
        self.price_updates = []
        self.combo_price_updates = []
        self.stock_updates = []
        self.deactivated = []
        self.product_updates = []
        self.created_manufacturers = []
        self.created_combinations = []
        self.combination_updates = []
        self.stock_by_product = {}
        self.ps_combinations = []       # (id, id prodotto, riferimento) già sul negozio
        self.combination_searches = []
        self.deleted_combinations = []
        self.missing_ids = set()
        self._next_id = 500

    def _guard(self, ps_id):
        if ps_id in self.missing_ids:
            raise PsResourceNotFound(f'GET products/{ps_id} → HTTP 404')

    # --- prodotti ---
    def get_product_ids(self):
        return [101]

    def get_product(self, ps_id):
        self._guard(ps_id)
        return {
            'id': ps_id,
            'reference': 'REF101',
            'ean13': '',
            'price': '9.990000',
            'name': [{'id': 1, 'value': 'Prodotto Test'}],
            'description_short': [{'id': 1, 'value': '<p>Descrizione</p>'}],
        }

    def get_product_prices(self, ps_ids):
        return {i: 9.99 for i in ps_ids if i not in self.missing_ids}

    def get_combination_prices(self, combo_ids):
        return {i: 0.0 for i in combo_ids}

    def get_product_name(self, product_dict):
        names = product_dict.get('name')
        return names[0]['value'] if isinstance(names, list) else (names or '')

    def get_product_description(self, product_dict, field='description_short'):
        entries = product_dict.get(field)
        return entries[0]['value'] if isinstance(entries, list) else (entries or '')

    def create_product(self, **kwargs):
        self._next_id += 1
        self.created_products.append(kwargs)
        return self._next_id

    def find_product_by_reference(self, reference):
        return None

    # Immagini (2026-11-11): caricate su un prodotto, associate alle combinazioni.
    def upload_product_image(self, ps_id, image_bytes):
        self.images = getattr(self, 'images', [])
        self.images.append((ps_id, image_bytes))
        return 900 + len(self.images)

    def get_product_image_ids(self, ps_id):
        return [i for i, (pid, _b) in enumerate(getattr(self, 'images', []), 901) if pid == ps_id]

    def delete_product_image(self, ps_id, image_id):
        self.deleted_images = getattr(self, 'deleted_images', []) + [image_id]

    def image_missing_on_disk(self, ps_id, image_id):
        return image_id in getattr(self, 'missing_files', set())

    def set_combination_images(self, combo_id, image_ids):
        self.combo_images = getattr(self, 'combo_images', {})
        self.combo_images[combo_id] = list(image_ids)

    def update_product_price(self, ps_id, price):
        self._guard(ps_id)
        self.price_updates.append((ps_id, price))

    def update_product(self, ps_id, **kwargs):
        self._guard(ps_id)
        self.product_updates.append((ps_id, kwargs))

    # --- categorie / marche ---
    def get_categories(self):
        return [
            {'id': 1, 'parent': 0, 'name': 'Root', 'level': 0, 'active': True},
            {'id': 2, 'parent': 1, 'name': 'Home', 'level': 1, 'active': True},
            {'id': 30, 'parent': 2, 'name': 'Mulinelli', 'level': 2, 'active': True},
            {'id': 31, 'parent': 30, 'name': 'Spinning', 'level': 3, 'active': True},
        ] + getattr(self, 'created_categories', [])

    def create_category(self, parent_id, names, active=True):
        self._next_id += 1
        self.created_categories = getattr(self, 'created_categories', [])
        self.created_categories.append({'id': self._next_id, 'parent': parent_id, 'name': names[1],
                                        'level': 9, 'active': bool(active)})
        return self._next_id

    def update_category(self, ps_id, names=None, active=None):
        self.category_updates = getattr(self, 'category_updates', [])
        self.category_updates.append((ps_id, names, active))

    def get_manufacturers(self):
        return [{'id': 5, 'name': 'Bad Bass Tech'}]

    def create_manufacturer(self, name):
        self._next_id += 1
        self.created_manufacturers.append(name)
        return self._next_id

    # --- combinazioni ---
    def get_or_create_product_option(self, name):
        return 900

    def get_or_create_option_value(self, option_id, value, position=None):
        self.option_positions = getattr(self, 'option_positions', {}) | {value: position}
        return 901

    def create_combination(self, **kwargs):
        self._next_id += 1
        self.created_combinations.append(kwargs)
        return self._next_id

    def find_combinations_by_reference(self, references):
        self.combination_searches.append(list(references))
        return [c for c in self.ps_combinations if c[2] in references]

    def delete_combination(self, combo_id):
        self.deleted_combinations.append(combo_id)

    def update_combination(self, combo_id, **kwargs):
        self.combination_updates.append((combo_id, kwargs))

    def update_product_active(self, ps_id, active):
        self.deactivated.append((ps_id, active))

    def get_combination(self, combo_id):
        return {'id': combo_id, 'price': '0.000000'}

    def update_combination_price(self, combo_id, price_impact):
        self.combo_price_updates.append((combo_id, price_impact))

    # --- stock ---
    def get_stock_availables(self, ps_product_id):
        return self.stock_by_product.get(ps_product_id, [{'id': 7, 'id_product_attribute': '0', 'quantity': '0'}])

    def update_stock_available(self, **kwargs):
        self.stock_updates.append(kwargs)

    def get_default_combination(self, ps_id):
        return getattr(self, 'default_combo', {}).get(ps_id, 0)

    def set_default_combination(self, ps_id, combo_id):
        self.default_combo = getattr(self, 'default_combo', {})
        self.default_combo[ps_id] = combo_id

    # --- ordini ---
    def get_order_ids(self, date_from=None, states=None):
        return [1]

    order_state = 2
    order_upd = '2026-01-01 10:05:00'

    def get_order_list(self, date_field, date_from, date_to):
        self.order_list_calls = getattr(self, 'order_list_calls', []) + [(date_field, date_from, date_to)]
        return [{'id': '1', 'current_state': str(self.order_state), 'date_upd': self.order_upd}]

    def get_order_states(self):
        return {2: {'name': 'Pagamento accettato', 'shipped': False}, 4: {'name': 'Spedito', 'shipped': True},
                6: {'name': 'Annullato', 'shipped': False}}

    def get_order(self, order_id):
        return {
            'id': 1,
            'payment': 'Bonifico bancario',
            'total_shipping_tax_excl': '4.90',
            'total_discounts_tax_excl': '0.00',
            'id_customer': 2,
            'id_address_delivery': 3,
            'id_address_invoice': 3,
            'reference': 'ABCDEFGHI',
            'current_state': 2,
            'date_add': '2026-01-01 10:00:00',
            'associations': {'order_rows': [{
                'product_id': 101,
                'product_attribute_id': 0,
                'product_quantity': '2',
                'unit_price_tax_excl': '9.99',
                'product_name': 'Prodotto Test',
            }]},
        }

    def get_customer(self, customer_id):
        return {'email': 'mario.rossi@example.com', 'firstname': 'Mario', 'lastname': 'Rossi'}

    def get_address(self, address_id):
        return {
            'firstname': 'Mario', 'lastname': 'Rossi',
            'address1': 'Via Roma 1', 'address2': '',
            'city': 'Milano', 'postcode': '20100',
            'phone': '021234567', 'id_country': 10,
        }

    def get_country(self, country_id):
        return {'iso_code': 'IT'}

    def order_state_label(self, state_id):
        return 'Payment accepted'


@tagged('post_install', '-at_install')
class TestSyncEngine(TransactionCase):

    def setUp(self):
        super().setUp()
        # Il motore fa commit a ogni passo (sopravvive a un riavvio): nei test
        # Odoo 19 lo vieta, qui diventa un no-op (come no_commit di ke_amazon_sync).
        patcher = patch.object(self.env.cr, 'commit', lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = FakePsClient()
        self.engine = SyncEngine(self.env, self.client)

    def _log(self, sync_type):
        return self.env['ke.prestashop.sync.log'].create({
            'name': 'test', 'sync_type': sync_type, 'state': 'running',
        })

    def test_import_products_creates_template(self):
        self.engine.import_products_from_ps(self._log('import_products'))
        tmpl = self.env['product.template'].search([('ps_product_id', '=', 101)])
        self.assertEqual(len(tmpl), 1)
        self.assertEqual(tmpl.name, 'Prodotto Test')
        self.assertAlmostEqual(tmpl.list_price, 9.99, places=2)

    def test_import_products_matches_by_reference(self):
        existing = self.env['product.template'].create({
            'name': 'Preesistente', 'default_code': 'REF101', 'type': 'consu',
        })
        self.engine.import_products_from_ps(self._log('import_products'))
        self.assertEqual(existing.ps_product_id, 101)
        self.assertEqual(
            self.env['product.template'].search_count([('default_code', '=', 'REF101')]), 1)

    def test_export_simple_product_creates_on_ps(self):
        tmpl = self.env['product.template'].create({
            'name': 'Da Esportare', 'default_code': 'EXP1',
            'list_price': 5.0, 'type': 'consu',
        })
        self.engine.export_products_to_ps(self._log('export_products'), product_ids=tmpl.ids)
        self.assertTrue(self.client.created_products)
        self.assertTrue(tmpl.ps_product_id)

    def test_export_force_texts_only_when_asked(self):
        """"Aggiorna su sito" (force_texts, 2026-12-22): testi di Odoo anche sul prodotto già sul sito."""
        tmpl = self.env['product.template'].create({
            'name': 'Gia sul sito', 'default_code': 'FT1', 'list_price': 5.0, 'type': 'consu',
            'ps_product_id': 101, 'ke_web_name': 'Titolo pagina', 'ke_web_meta_title': 'Titolo Google'})
        for force in (False, True):
            self.client.product_updates.clear()
            self.engine.export_products_to_ps(self._log('export_products'), product_ids=tmpl.ids, force_texts=force)
            kwargs = self.client.product_updates[-1][1]
            self.assertEqual((kwargs['replace_texts'], kwargs['name'], kwargs['meta_title']),
                             (force, 'Titolo pagina', 'Titolo Google'))

    def test_export_only_in_stock_uses_free_qty(self):
        wh = self.env['stock.warehouse'].search([], limit=1)
        other_wh = self.env['stock.warehouse'].create({
            'name': 'Altro WH', 'code': 'ALT2',
        })
        p_here = self.env['product.template'].create({
            'name': 'Disponibile qui', 'default_code': 'S1', 'list_price': 3.0,
            'type': 'consu', 'is_storable': True,
        })
        p_elsewhere = self.env['product.template'].create({
            'name': 'Disponibile altrove', 'default_code': 'S2', 'list_price': 3.0,
            'type': 'consu', 'is_storable': True,
        })
        p_none = self.env['product.template'].create({
            'name': 'Senza giacenza', 'default_code': 'S3', 'list_price': 3.0,
            'type': 'consu', 'is_storable': True,
        })
        Quant = self.env['stock.quant']
        Quant._update_available_quantity(p_here.product_variant_id, wh.lot_stock_id, 4)
        Quant._update_available_quantity(
            p_elsewhere.product_variant_id, other_wh.lot_stock_id, 4)

        self.engine.export_products_to_ps(
            self._log('export_products'),
            product_ids=(p_here + p_elsewhere + p_none).ids,
            only_in_stock=True, warehouse_id=wh.id)

        names = [kw['name'] for kw in self.client.created_products]
        self.assertIn('Disponibile qui', names)
        self.assertNotIn('Disponibile altrove', names)
        self.assertNotIn('Senza giacenza', names)

    def test_export_relinks_orphaned_product(self):
        self.client.missing_ids = {777}
        tmpl = self.env['product.template'].create({
            'name': 'Orfano', 'default_code': 'ORF1', 'list_price': 8.0,
            'type': 'consu', 'ps_product_id': 777,
        })
        self.engine.export_products_to_ps(
            self._log('export_products'), product_ids=tmpl.ids, only_in_stock=False)
        self.assertNotEqual(tmpl.ps_product_id, 777)
        self.assertTrue(tmpl.ps_product_id)
        self.assertEqual(len(self.client.created_products), 1)

    def test_zero_price_not_exported(self):
        """2026-12-09: prodotti online a 0,00 €. Non si esportano e restano segnalati fino all'ultimo turno."""
        Tmpl = self.env['product.template']
        zero = Tmpl.create({'name': 'ZZP zero', 'list_price': 0.0, 'type': 'consu'})
        good = Tmpl.create({'name': 'ZZP buono', 'list_price': 4.0, 'type': 'consu'})
        attr = self.env['product.attribute'].create({
            'name': 'ZZP misura', 'value_ids': [(0, 0, {'name': n}) for n in ('A', 'B')]})
        family = Tmpl.create({
            'name': 'ZZP famiglia', 'list_price': 5.0, 'type': 'consu', 'attribute_line_ids': [
                (0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})]})
        prices = {family.product_variant_ids[0].id: 0.0}
        real = SyncEngine._ps_price

        def ps_price(engine, product):
            if product._name == 'product.product' and product.id in prices:
                return prices[product.id]
            return real(engine, product)

        with patch.object(SyncEngine, '_ps_price', ps_price):
            self.assertTrue(self.engine._is_zero_price(family), 'basta una variante a zero')
            prices.clear()
            self.assertFalse(self.engine._is_zero_price(family))
        earlier = Tmpl.create({'name': 'ZZP turno prima', 'list_price': 0.0, 'type': 'consu'})
        log = self._log('export_products')
        self.engine.export_products_to_ps(log, product_ids=(zero + good).ids, zero_price_ids=earlier.ids)
        self.assertEqual([kw['name'] for kw in self.client.created_products], ['ZZP buono'])
        self.assertFalse(zero.ps_product_id)
        self.assertEqual(log.zero_price_tmpl_ids, zero + earlier)
        self.assertEqual((log.state, log.products_created, log.products_skipped, log.zero_price_count), ('done', 1, 1, 2))
        self.assertIn('[PREZZO ZERO] ZZP zero', log.log_lines)

        wiz = self.env['ke.ps.product.export'].create({
            'export_mode': 'selected', 'product_ids': [(6, 0, (zero + good).ids)], 'only_in_stock': False})
        self.assertEqual((wiz.preview_count, wiz.zero_price_tmpl_ids.ids), (1, zero.ids))

    def test_zero_price_not_sent_by_price_sync(self):
        tmpl = self.env['product.template'].create({
            'name': 'ZZP sync', 'ps_product_id': 101, 'list_price': 0.0, 'type': 'consu'})
        log = self._log('sync_prices')
        self.engine.sync_prices_to_prestashop(log)
        self.assertNotIn(101, [ps_id for ps_id, _price in self.client.price_updates])
        self.assertIn(tmpl, log.zero_price_tmpl_ids)

    def test_sync_prices_clears_orphaned_link(self):
        self.client.missing_ids = {888}
        tmpl = self.env['product.template'].create({
            'name': 'Orfano prezzo', 'ps_product_id': 888,
            'list_price': 5.0, 'type': 'consu',
        })
        self.engine.sync_prices_to_prestashop(self._log('sync_prices'))
        self.assertEqual(tmpl.ps_product_id, 0)

    def test_reset_all_ps_links(self):
        t1 = self.env['product.template'].create({
            'name': 'Collegato', 'type': 'consu',
            'ps_product_id': 10, 'ps_image_synced': True,
        })
        n_t, _n_v = self.engine.reset_all_ps_links()
        self.assertEqual(t1.ps_product_id, 0)
        self.assertFalse(t1.ps_image_synced)
        self.assertGreaterEqual(n_t, 1)

    def test_export_batches_and_reenqueues(self):
        Log = self.env['ke.prestashop.sync.log']
        self.env['product.template'].search([]).write({'ps_sync_enabled': False})
        for n in range(3):
            self.env['product.template'].create({
                'name': f'Lotto {n}', 'default_code': f'L{n}',
                'list_price': 1.0, 'type': 'consu',
            })
        self.env['ir.config_parameter'].sudo().set_param('ke_prestashop_sync.export_all', 'True')
        with patch.object(SyncEngine, '_EXPORT_BATCH', 2):
            self.engine.export_products_to_ps(self._log('export_products'))
        self.assertEqual(len(self.client.created_products), 2)
        self.assertTrue(Log.search([
            ('state', '=', 'queued'), ('sync_type', '=', 'export_products')]))

    def test_export_deactivates_archived_products(self):
        tmpl = self.env['product.template'].create({
            'name': 'Archiviato', 'type': 'consu', 'ps_product_id': 999,
        })
        tmpl.action_archive()
        self.engine.export_products_to_ps(self._log('export_products'))
        self.assertIn((999, 0), self.client.deactivated)

    def test_brand_not_published_on_site(self):
        """Marca "Non pubblicare sul sito" (2026-12-11, Seac): fuori da export e sync, da spegnere su PS."""
        Brand = self.env['ke.product.brand']
        seac = Brand.create({'name': 'ZZ Seac', 'ps_exclude': True})
        other = Brand.create({'name': 'ZZ Altra'})
        Tmpl = self.env['product.template']
        hidden = Tmpl.create({'name': 'ZZ Maschera', 'type': 'consu', 'ps_product_id': 9001, 'ke_brand_id': seac.id})
        shown = Tmpl.create({'name': 'ZZ Mulinello', 'type': 'consu', 'ps_product_id': 9002, 'ke_brand_id': other.id})
        no_brand = Tmpl.create({'name': 'ZZ Senza marca', 'type': 'consu', 'ps_product_id': 9003})
        unticked = Tmpl.create({'name': 'ZZ Tolto', 'type': 'consu', 'ps_product_id': 9004, 'ps_sync_enabled': False})
        new_seac = Tmpl.create({'name': 'ZZ Pinne nuove', 'type': 'consu', 'ke_brand_id': seac.id})

        mine = [('id', 'in', (hidden | shown | no_brand | unticked | new_seac).ids)]
        synced = self.engine._product_templates([('ps_product_id', '>', 0), ('ps_sync_enabled', '=', True)] + mine)
        self.assertEqual(synced, shown | no_brand, 'prezzi, giacenze e immagini: niente Seac, i senza marca restano')

        to_export = Tmpl.search([('ps_sync_enabled', '=', True)] + self.engine._published_brand_domain() + mine)
        self.assertNotIn(new_seac, to_export, 'un prodotto Seac nuovo non va sul negozio')
        self.assertIn(no_brand, to_export)

        gone, _variants = self.engine._unpublished_on_ps()
        self.assertEqual(gone & (hidden | shown | no_brand | unticked), hidden | unticked,
                         'da spegnere su PS: marca esclusa e "Sync PS attiva" tolta')

    def _ps_order_product(self):
        product = self.env['product.template'].create({
            'name': 'Prodotto Test', 'ps_product_id': 101, 'list_price': 9.99, 'type': 'consu',
            'is_storable': True})
        wh = self.env['stock.warehouse'].search([], limit=1)
        self.env['ir.config_parameter'].sudo().set_param('ke_prestashop_sync.warehouse_id', str(wh.id))
        self.env['stock.quant']._update_available_quantity(product.product_variant_id, wh.lot_stock_id, 5)
        return product

    def test_import_order_confirm_ship_cancel(self):
        """2026-12-09: confermato all'import (merce riservata), convalidato se spedito, mai doppioni."""
        product = self._ps_order_product()
        params = self.env['ir.config_parameter'].sudo()
        self.engine.import_orders_from_ps(self._log('import_orders'))
        order = self.env['sale.order'].search([('ps_order_id', '=', 1)])
        self.assertEqual(order.state, 'sale')
        self.assertEqual(order.team_id.name, 'PrestaShop')
        self.assertEqual(order.ps_order_state, 'Pagamento accettato')
        self.assertEqual(order.picking_ids.state, 'assigned', 'merce riservata a Cavallino')
        self.assertEqual(sorted(order.order_line.mapped('price_unit')), [4.9, 9.99], 'riga spese di spedizione')
        self.assertEqual(str(order.date_order), '2026-01-01 09:00:00', 'ora del negozio → UTC')
        self.assertEqual(params.get_param('ke_prestashop_sync.orders_cursor'), '2026-01-01 10:05:00')

        # Secondo giro: riparte dall'ultimo ordine visto, nessun doppione.
        self.client.order_upd = '2026-01-02 08:00:00'
        self.client.order_state = 4
        self.env.company.stock_move_email_validation = True
        self.engine.import_orders_from_ps(self._log('import_orders'))
        self.assertFalse(order.picking_ids.message_ids.filtered(lambda m: m.message_type == 'comment'),
                         'nessuna email di spedizione al cliente')
        self.assertEqual(self.client.order_list_calls[-1][:2], ('date_upd', '2026-01-01 10:05:00'))
        self.assertEqual(self.env['sale.order'].search_count([('ps_order_id', '=', 1)]), 1)
        self.assertEqual(order.picking_ids.state, 'done', 'spedito su PS: consegna convalidata')
        self.assertEqual(product.qty_available, 3)

        # Annullato dopo la spedizione: non si annulla, avviso.
        self.client.order_state = 6
        self.engine.import_orders_from_ps(self._log('import_orders'))
        self.assertEqual(order.state, 'sale')
        self.assertTrue(order.ps_order_cancel_warned)

    def test_ps_orders_before_stock_start_do_not_move_stock(self):
        product = self._ps_order_product()
        self.env['ir.config_parameter'].sudo().set_param('ke_prestashop_sync.orders_stock_from', '2026-06-01')
        self.client.order_state = 4
        self.engine.import_orders_from_ps(self._log('import_orders'))
        order = self.env['sale.order'].search([('ps_order_id', '=', 1)])
        self.assertEqual(order.state, 'sale')
        self.assertEqual(order.picking_ids.state, 'cancel')
        self.assertEqual(product.qty_available, 5)

    def test_import_order_cancelled_before_shipping(self):
        self._ps_order_product()
        self.engine.import_orders_from_ps(self._log('import_orders'))
        order = self.env['sale.order'].search([('ps_order_id', '=', 1)])
        self.client.order_state = 6
        self.engine.import_orders_from_ps(self._log('import_orders'))
        self.assertEqual(order.state, 'cancel')
        self.assertEqual(order.picking_ids.state, 'cancel', 'merce liberata')

    def test_import_order_range_and_cancelled_never_imported(self):
        self._ps_order_product()
        self.client.order_state = 6
        log = self._log('import_orders')
        self.engine.import_orders_from_ps(log, date_from='2025-01-01', date_to='2025-12-31')
        self.assertEqual(self.client.order_list_calls[-1],
                         ('date_add', '2025-01-01 00:00:00', '2025-12-31 23:59:59'))
        self.assertFalse(self.env['sale.order'].search([('ps_order_id', '=', 1)]))
        self.assertFalse(self.env['ir.config_parameter'].sudo().get_param('ke_prestashop_sync.orders_cursor'),
                         'il periodo non sposta il punto dell\'import automatico')

    def test_ps_order_unique_index(self):
        Sale = self.env['sale.order']
        partner = self.env['res.partner'].create({'name': 'ZZ'})
        Sale.create({'partner_id': partner.id, 'ps_order_id': 77})
        Sale.create({'partner_id': partner.id})
        Sale.create({'partner_id': partner.id})
        from psycopg2 import IntegrityError
        with self.assertRaises(IntegrityError), self.env.cr.savepoint():
            Sale.create({'partner_id': partner.id, 'ps_order_id': 77})
            self.env.flush_all()

    def test_ps_wizard_range(self):
        wiz = self.env['ke.ps.order.import'].create({'mode': 'range', 'date_from': '2025-03-01', 'date_to': '2025-03-31'})
        with patch.object(type(self.env['ke.prestashop.sync.log']), '_get_client', return_value=self.client):
            action = wiz.action_import()
        log = self.env['ke.prestashop.sync.log'].browse(action['res_id'])
        self.assertEqual(json.loads(log.job_kwargs), {'date_from': '2025-03-01', 'date_to': '2025-03-31'})

    def test_import_order_creates_sale_order(self):
        self.env['product.template'].create({
            'name': 'Prodotto Test', 'ps_product_id': 101,
            'list_price': 9.99, 'type': 'consu',
        })
        self.engine.import_orders_from_ps(self._log('import_orders'))
        order = self.env['sale.order'].search([('ps_order_id', '=', 1)])
        self.assertEqual(len(order), 1)
        self.assertEqual(order.partner_id.email, 'mario.rossi@example.com')
        self.assertEqual(order.order_line.filtered(lambda l: l.product_id.ps_product_id).product_uom_qty, 2)
        self.assertEqual(order.partner_shipping_id.city, 'Milano')
        self.assertEqual(order.partner_shipping_id.country_id.code, 'IT')

    def test_import_order_is_idempotent(self):
        self.env['product.template'].create({
            'name': 'Prodotto Test', 'ps_product_id': 101,
            'list_price': 9.99, 'type': 'consu',
        })
        self.engine.import_orders_from_ps(self._log('import_orders'))
        self.engine.import_orders_from_ps(self._log('import_orders'))
        self.assertEqual(
            self.env['sale.order'].search_count([('ps_order_id', '=', 1)]), 1)

    def test_price_sync_covers_linked_products_without_stock(self):
        # 2026-11-05: le sync di prezzi e giacenze riguardano tutti i prodotti
        # già su PS (prima il filtro magazzino li limitava ai soli con giacenza).
        wh = self.env['stock.warehouse'].search([], limit=1)
        p_in = self.env['product.template'].create({
            'name': 'In magazzino', 'ps_product_id': 201, 'list_price': 5.0,
            'type': 'consu', 'is_storable': True,
        })
        p_out = self.env['product.template'].create({
            'name': 'Fuori magazzino', 'ps_product_id': 202, 'list_price': 5.0,
            'type': 'consu', 'is_storable': True,
        })
        self.env['stock.quant']._update_available_quantity(
            p_in.product_variant_id, wh.lot_stock_id, 10)
        params = self.env['ir.config_parameter'].sudo()
        params.set_param('ke_prestashop_sync.warehouse_id', str(wh.id))

        self.engine.sync_prices_to_prestashop(self._log('sync_prices'))

        updated_ids = [ps_id for ps_id, _ in self.client.price_updates]
        self.assertIn(201, updated_ids)
        self.assertIn(202, updated_ids)

    def test_sync_prices_updates_when_different(self):
        self.env['product.template'].create({
            'name': 'Prodotto Test', 'ps_product_id': 101,
            'list_price': 12.50, 'type': 'consu',
        })
        self.engine.sync_prices_to_prestashop(self._log('sync_prices'))
        self.assertEqual(self.client.price_updates, [(101, 12.50)])

    def test_sync_prices_reads_prices_in_bulk(self):
        """La scheda del prodotto si legge solo se il prezzo non è arrivato in blocco (2026-12-11)."""
        self.client.missing_ids = {888}
        self.env['product.template'].create({
            'name': 'ZZB in blocco', 'ps_product_id': 101, 'list_price': 12.50, 'type': 'consu'})
        orphan = self.env['product.template'].create({
            'name': 'ZZB orfano', 'ps_product_id': 888, 'list_price': 5.0, 'type': 'consu'})
        single = []
        get_product = self.client.get_product
        self.client.get_product = lambda ps_id: single.append(ps_id) or get_product(ps_id)
        log = self._log('sync_prices')
        self.engine.sync_prices_to_prestashop(log)
        self.assertIn((101, 12.50), self.client.price_updates)
        self.assertNotIn(101, single)
        self.assertEqual(single.count(888), 1, 'non arrivato in blocco: letto uno per uno')
        self.assertEqual(orphan.ps_product_id, 0, 'non esiste su PS: collegamento azzerato come prima')

    def test_queue_enqueue_and_run(self):
        Log = self.env['ke.prestashop.sync.log']
        self.env['product.template'].create({
            'name': 'Prodotto Test', 'ps_product_id': 101,
            'list_price': 12.50, 'type': 'consu',
        })
        with patch.object(type(Log), '_get_client', return_value=self.client):
            log_id = Log.enqueue('sync_prices', 'sync_prices_to_prestashop')
            self.assertEqual(Log.browse(log_id).state, 'queued')
            Log._cron_run_queue()
        log = Log.browse(log_id)
        self.assertEqual(log.state, 'done')
        self.assertEqual(self.client.price_updates, [(101, 12.50)])

    def test_stock_sync_runs_after_order_import(self):
        """Sync quantità: prima l'import ordini PS, così le vendite del negozio sono già riservate (2026-12-11)."""
        Log = self.env['ke.prestashop.sync.log']
        stock_id = Log.enqueue_stock_sync()
        queued = Log.search([('state', '=', 'queued')], order='create_date asc, id asc')
        self.assertEqual(queued.mapped('sync_type'), ['import_orders', 'sync_stock'])
        self.assertEqual(queued[1].id, stock_id)
        ran = []
        with patch.object(type(Log), '_run_job', lambda rec: (ran.append(rec.sync_type), rec.write({'state': 'done'}))):
            Log._cron_run_queue()
            Log._cron_run_queue()
        self.assertEqual(ran, ['import_orders', 'sync_stock'])

        # Import già in coda: non se ne accoda un altro, la sync quantità va comunque dopo.
        Log.enqueue('import_orders', 'import_orders_from_ps')
        Log.enqueue_stock_sync()
        queued = Log.search([('state', '=', 'queued')], order='create_date asc, id asc')
        self.assertEqual(queued.mapped('sync_type'), ['import_orders', 'sync_stock'])

    def test_queue_reaps_stale_running_job(self):
        Log = self.env['ke.prestashop.sync.log']
        stale = Log.create({
            'name': 'vecchio', 'sync_type': 'sync_stock', 'state': 'running',
        })
        self.env.cr.execute(
            "UPDATE ke_prestashop_sync_log SET write_date = NOW() - INTERVAL '3 hours' WHERE id = %s",
            (stale.id,))
        stale.invalidate_recordset(['write_date'])
        Log._cron_run_queue()
        self.assertEqual(stale.state, 'error')

    def test_queue_reaps_dead_job_after_ten_minutes(self):
        """Dopo un riavvio il job morto si chiude in 10 minuti, non più in un'ora (2026-12-23)."""
        Log = self.env['ke.prestashop.sync.log']
        dead, alive = Log.create([
            {'name': 'morto', 'sync_type': 'sync_stock', 'state': 'running'},
            {'name': 'vivo', 'sync_type': 'sync_prices', 'state': 'running'}])
        from datetime import timedelta
        from odoo import fields
        now = fields.Datetime.now()
        self.env.flush_all()
        for rec, minutes in ((dead, 15), (alive, 3)):
            self.env.cr.execute("UPDATE ke_prestashop_sync_log SET write_date = %s WHERE id = %s",
                                (now - timedelta(minutes=minutes), rec.id))
        (dead | alive).invalidate_recordset()
        Log._cron_run_queue()
        self.assertEqual(dead.state, 'error')
        self.assertEqual(alive.state, 'running', 'aggiornato da poco: non si tocca')

    def test_prices_requeue_rest_when_turn_is_over(self):
        """Sync prezzi a turni (2026-12-23): finito il tempo, il resto in un nuovo job."""
        tmpls = self.env['product.template'].create([
            {'name': f'ZZB turno {i}', 'ps_product_id': 101 + i, 'list_price': 20.0 + i, 'type': 'consu'}
            for i in range(3)])
        log = self._log('sync_prices')
        with patch.object(SyncEngine, '_EXPORT_TIME_BUDGET_S', -1):
            self.engine.sync_prices_to_prestashop(log)
        self.assertEqual(len(self.client.price_updates), 1, 'un prodotto nel primo turno')
        follow = self.env['ke.prestashop.sync.log'].search(
            [('state', '=', 'queued'), ('sync_type', '=', 'sync_prices')], order='id desc', limit=1)
        self.assertEqual(follow.job_method, 'sync_prices_to_prestashop')
        rest = json.loads(follow.job_kwargs)['product_ids']
        self.assertEqual(len(rest), 2)
        self.assertEqual(sorted(rest), sorted(
            tmpls.filtered(lambda t: t.ps_product_id != self.client.price_updates[0][0]).ids))
        self.assertIn('(segue, 2 prodotti)', follow.name)
        self.assertIn('[CONTINUA]', log.log_lines)
        # Il turno dopo fa solo il resto.
        self.client.price_updates.clear()
        with patch.object(SyncEngine, '_EXPORT_TIME_BUDGET_S', 1000):
            self.engine.sync_prices_to_prestashop(self._log('sync_prices'), product_ids=rest)
        self.assertEqual(len(self.client.price_updates), 2)


@tagged('post_install', '-at_install')
class TestPsCatalogExport(TransactionCase):
    """Export con categorie mappate, marche, prezzi variante, giacenze dal magazzino (2026-11-05)."""

    def setUp(self):
        super().setUp()
        # Il motore fa commit a ogni passo (sopravvive a un riavvio): nei test
        # Odoo 19 lo vieta, qui diventa un no-op (come no_commit di ke_amazon_sync).
        patcher = patch.object(self.env.cr, 'commit', lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = FakePsClient()
        self.engine = SyncEngine(self.env, self.client)
        self.wh = self.env['stock.warehouse'].search([], limit=1)
        self.params = self.env['ir.config_parameter'].sudo()
        self.params.set_param('ke_prestashop_sync.warehouse_id', str(self.wh.id))
        self.params.set_param('ke_prestashop_sync.export_all', False)
        self.env['ke.prestashop.category']._sync_from_prestashop(self.client)
        self.ps_spinning = self.env['ke.prestashop.category'].search([('ps_id', '=', 31)])

    def _log(self):
        return self.env['ke.prestashop.sync.log'].create({
            'name': 'test', 'sync_type': 'export_products', 'state': 'running'})

    def _stock(self, product, qty, warehouse=None):
        self.env['stock.quant']._update_available_quantity(product, (warehouse or self.wh).lot_stock_id, qty)

    def test_category_tree_paths(self):
        self.assertEqual(self.ps_spinning.complete_name, 'Mulinelli / Spinning')

    def test_export_uses_mapped_category_and_brand(self):
        parent = self.env['product.category'].create({'name': 'ZZT Mulinelli', 'ps_category_id': self.ps_spinning.id})
        child = self.env['product.category'].create({'name': 'ZZT Spinning', 'parent_id': parent.id})
        brand = self.env['ke.product.brand'].create({
            'name': 'ZZT Bad Bass', 'alias_ids': [(0, 0, {'name': 'Bad Bass Tech'})]})
        new_brand = self.env['ke.product.brand'].create({'name': 'ZZT Marca Nuova'})
        t1 = self.env['product.template'].create({
            'name': 'ZZT PS 1', 'default_code': 'ZZT-PS-1', 'list_price': 10.0, 'type': 'consu',
            'categ_id': child.id, 'ke_brand_id': brand.id})
        t2 = self.env['product.template'].create({
            'name': 'ZZT PS 2', 'default_code': 'ZZT-PS-2', 'list_price': 10.0, 'type': 'consu',
            'ke_brand_id': new_brand.id})
        self.engine.export_products_to_ps(self._log(), product_ids=(t1 + t2).ids)
        by_name = {kw['name']: kw for kw in self.client.created_products}
        self.assertEqual(by_name['ZZT PS 1']['category_id'], 31, 'categoria del padre mappato')
        self.assertEqual(by_name['ZZT PS 1']['manufacturer_id'], 5, 'marca PS trovata dal nome alternativo')
        self.assertEqual(by_name['ZZT PS 2']['category_id'], 0, 'non mappata: categoria predefinita')
        self.assertEqual(self.client.created_manufacturers, ['ZZT Marca Nuova'])
        self.assertEqual(new_brand.ps_manufacturer_id, by_name['ZZT PS 2']['manufacturer_id'])

    def test_default_exports_only_products_in_stock(self):
        self.env['product.template'].search([]).write({'ps_sync_enabled': False})
        here = self.env['product.template'].create({'name': 'ZZT qui', 'type': 'consu', 'is_storable': True})
        other_wh = self.env['stock.warehouse'].create({'name': 'ZZT altro', 'code': 'ZZT9'})
        there = self.env['product.template'].create({'name': 'ZZT altrove', 'type': 'consu', 'is_storable': True})
        none = self.env['product.template'].create({'name': 'ZZT niente', 'type': 'consu', 'is_storable': True})
        self._stock(here.product_variant_id, 3)
        self._stock(there.product_variant_id, 3, other_wh)
        self.engine.export_products_to_ps(self._log())
        names = {kw['name'] for kw in self.client.created_products}
        self.assertEqual(names, {'ZZT qui'})
        self.params.set_param('ke_prestashop_sync.export_all', 'True')
        self.engine.export_products_to_ps(self._log())
        names = {kw['name'] for kw in self.client.created_products}
        self.assertTrue({'ZZT altrove', 'ZZT niente'} <= names)

    def test_configurable_variant_price_and_stock(self):
        attr = self.env['product.attribute'].create({
            'name': 'ZZT Misura PS', 'value_ids': [(0, 0, {'name': '1000'}), (0, 0, {'name': '2000'})]})
        tmpl = self.env['product.template'].create({
            'name': 'ZZT famiglia PS', 'list_price': 20.0, 'type': 'consu', 'is_storable': True,
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})],
        })
        small, big = tmpl.product_variant_ids.sorted(lambda v: v.product_template_attribute_value_ids.name)
        big.ke_list_price = 26.0
        self._stock(big, 4)
        self.engine.export_products_to_ps(self._log(), product_ids=tmpl.ids)
        impacts = sorted(c['price_impact'] for c in self.client.created_combinations)
        self.assertEqual(impacts, [0.0, 6.0])
        self.assertEqual(self.client.created_products[0]['price'], 20.0)
        # Listino PrestaShop +10%: padre 22, impatto 6,60.
        pricelist = self.env['product.pricelist'].create({
            'name': 'ZZT sito', 'currency_id': self.env.company.currency_id.id,
            'item_ids': [(0, 0, {'applied_on': '3_global', 'compute_price': 'formula',
                                 'base': 'list_price', 'price_discount': -10.0})]})
        self.params.set_param('ke_prestashop_sync.pricelist_id', str(pricelist.id))
        self.engine.export_products_to_ps(self._log(), product_ids=tmpl.ids, full_resync=True)
        self.assertAlmostEqual(self.client.product_updates[-1][1]['price'], 22.0, places=4)
        impacts = sorted(kw['price_impact'] for _id, kw in self.client.combination_updates)
        self.assertAlmostEqual(impacts[-1], 6.6, places=4)

    def test_stock_sync_pushes_warehouse_qty_and_zero(self):
        tmpl = self.env['product.template'].create({
            'name': 'ZZT stock PS', 'type': 'consu', 'is_storable': True, 'ps_product_id': 321})
        other_wh = self.env['stock.warehouse'].create({'name': 'ZZT altro 2', 'code': 'ZZT8'})
        self._stock(tmpl.product_variant_id, 5, other_wh)
        self.client.stock_by_product[321] = [{'id': 70, 'id_product_attribute': '0', 'quantity': '9'}]
        log = self.env['ke.prestashop.sync.log'].create({'name': 't', 'sync_type': 'sync_stock', 'state': 'running'})
        self.engine.sync_stock_to_prestashop(log)
        pushed = [u for u in self.client.stock_updates if u['ps_product_id'] == 321]
        self.assertEqual(pushed[-1]['quantity'], 0, 'giacenza solo in un altro magazzino: su PS va a zero')

    def test_stock_sync_requeues_rest_when_turn_is_over(self):
        """Sync quantità a turni (2026-12-23): finito il tempo, il resto in un nuovo job; il turno dopo fa il resto."""
        tmpls = self.env['product.template'].create([
            {'name': f'ZZT stock turno {i}', 'type': 'consu', 'is_storable': True, 'ps_product_id': 400 + i}
            for i in range(3)])
        for i in range(3):
            self.client.stock_by_product[400 + i] = [{'id': 90 + i, 'id_product_attribute': '0', 'quantity': '9'}]
        Log = self.env['ke.prestashop.sync.log']
        log = Log.create({'name': 't', 'sync_type': 'sync_stock', 'state': 'running'})
        with patch.object(SyncEngine, '_EXPORT_TIME_BUDGET_S', -1):
            self.engine.sync_stock_to_prestashop(log)
        done = {u['ps_product_id'] for u in self.client.stock_updates if u['ps_product_id'] >= 400}
        self.assertEqual(len(done), 1, 'un prodotto nel primo turno')
        follow = Log.search([('state', '=', 'queued'), ('sync_type', '=', 'sync_stock')], order='id desc', limit=1)
        self.assertEqual(follow.job_method, 'sync_stock_to_prestashop')
        rest = json.loads(follow.job_kwargs)['product_ids']
        self.assertEqual(sorted(rest), sorted(tmpls.filtered(lambda t: t.ps_product_id not in done).ids))
        self.assertIn('[CONTINUA]', log.log_lines)
        self.client.stock_updates.clear()
        with patch.object(SyncEngine, '_EXPORT_TIME_BUDGET_S', 1000):
            self.engine.sync_stock_to_prestashop(
                Log.create({'name': 't2', 'sync_type': 'sync_stock', 'state': 'running'}), product_ids=rest)
        again = {u['ps_product_id'] for u in self.client.stock_updates if u['ps_product_id'] >= 400}
        self.assertEqual(again | done, {400, 401, 402})
        self.assertFalse(again & done)

    def _family_on_ps(self):
        attr = self.env['product.attribute'].create({
            'name': 'ZZT Misura def', 'value_ids': [(0, 0, {'name': n}) for n in ('A', 'B', 'C')]})
        tmpl = self.env['product.template'].create({
            'name': 'ZZT predefinita', 'type': 'consu', 'is_storable': True, 'ps_product_id': 654,
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})]})
        variants = tmpl.product_variant_ids.sorted(lambda v: v.product_template_attribute_value_ids.name)
        for combo_id, v in enumerate(variants, 11):
            v.ps_combination_id = combo_id
        self.client.stock_by_product[654] = [
            {'id': 80 + i, 'id_product_attribute': str(i), 'quantity': '0'} for i in (11, 12, 13)]
        return tmpl, variants

    def test_default_combination_moves_to_available(self):
        """Predefinita a zero e un'altra disponibile: diventa predefinita la prima disponibile."""
        tmpl, (a, b, c) = self._family_on_ps()
        self.client.default_combo = {654: 11}
        self._stock(c, 2)
        lines = []
        self.engine._push_stock(tmpl, lines)
        self.assertEqual(self.client.default_combo[654], 13)
        self.assertTrue(any(l.startswith('[PREDEFINITA]') for l in lines))

    def test_default_combination_kept_when_available_or_all_zero(self):
        tmpl, (a, b, c) = self._family_on_ps()
        self._stock(b, 1)
        self._stock(c, 3)
        self.client.default_combo = {654: 12}
        self.engine._push_stock(tmpl, [])
        self.assertEqual(self.client.default_combo[654], 12, 'predefinita disponibile: non si tocca')
        tmpl2, _v = self._family_on_ps()
        tmpl2.ps_product_id = 655
        self.client.stock_by_product[655] = self.client.stock_by_product[654]
        self.client.default_combo[655] = 11
        self.engine._push_stock(tmpl2, [])
        self.assertEqual(self.client.default_combo[655], 11, 'tutte a zero: non si tocca')


@tagged('post_install', '-at_install')
class TestPsProductPage(TransactionCase):
    """Pagina prodotto PS (2026-11-11): immagini, dimensioni, riferimento, testi, varianti degli ordini."""

    def setUp(self):
        super().setUp()
        patcher = patch.object(self.env.cr, 'commit', lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = FakePsClient()
        self.engine = SyncEngine(self.env, self.client)
        self.Media = self.env['ke.product.media']

    def _family(self):
        attr = self.env['product.attribute'].create({'name': 'ZZT Colore PS', 'create_variant': 'always'})
        vals = self.env['product.attribute.value'].create([{'name': n, 'attribute_id': attr.id} for n in ('Rosso', 'Blu')])
        return self.env['product.template'].create({
            'name': 'ZZT Famiglia PS', 'type': 'consu',
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, vals.ids)]})]})

    def test_reference_without_plus_and_dimensions(self):
        self.assertEqual(SyncEngine._ps_reference('PFS-1515227+'), 'PFS-1515227')
        self.assertEqual(SyncEngine._ps_reference('PFS-1532034.'), 'PFS-1532034.', 'il punto distingue un altro ASIN')
        tmpl = self.env['product.template'].create({
            'name': 'ZZT dimensioni, titolo lungo Amazon', 'type': 'consu', 'weight': 0.25,
            'product_length': 20.0, 'product_width': 10.0, 'product_height': 5.0,
            'description_sale': 'Testo.<ul><li>• Uno • Due</li></ul>'})
        with patch.object(SyncEngine, '_ps_price', return_value=1.0), \
                patch.object(SyncEngine, '_ps_manufacturer_id', return_value=0):
            vals = self.engine._ps_product_vals(tmpl, [], reference='ZZT-1+')
        self.assertEqual((vals['depth'], vals['width'], vals['height'], vals['weight']), (20.0, 10.0, 5.0, 0.25))
        self.assertEqual(vals['reference'], 'ZZT-1')
        self.assertEqual(vals['link_rewrite'], 'zzt-dimensioni')
        self.assertIn('<li>Uno</li><li>Due</li>', vals['description'])

    def test_images_not_duplicated_when_already_on_ps(self):
        tmpl = self.env['product.template'].create({'name': 'ZZT foto già su PS', 'type': 'consu', 'ps_product_id': 56})
        self.Media.create({'product_tmpl_id': tmpl.id, 'product_id': tmpl.product_variant_id.id,
                           'url': 'https://x/a.jpg', 'role': 'MAIN'})
        tmpl.ps_image_changed = False
        self.client.get_product_image_ids = lambda ps_id: [901, 902]
        with patch.object(SyncEngine, '_image_bytes', side_effect=lambda kind, value: value.encode()):
            self.assertEqual(self.engine._push_images(tmpl, []), 0)
        self.assertTrue(tmpl.ps_image_synced)

    def test_images_simple_product_gallery(self):
        tmpl = self.env['product.template'].create({'name': 'ZZT immagini', 'type': 'consu', 'ps_product_id': 55})
        variant = tmpl.product_variant_id
        self.Media.create([{'product_tmpl_id': tmpl.id, 'product_id': variant.id, 'url': u, 'role': r}
                           for u, r in (('https://x/pt1.jpg', 'PT01'), ('https://x/main.jpg', 'MAIN'))])
        with patch.object(SyncEngine, '_image_bytes', side_effect=lambda kind, value: value.encode()):
            n = self.engine._push_images(tmpl, [])
        self.assertEqual(n, 2)
        self.assertEqual([b for _pid, b in self.client.images], [b'https://x/main.jpg', b'https://x/pt1.jpg'],
                         'la principale per prima (copertina)')
        self.assertTrue(tmpl.ps_image_synced)

    def test_images_family_per_combination(self):
        tmpl = self._family()
        tmpl.ps_product_id = 56
        red, blue = tmpl.product_variant_ids
        red.ps_combination_id, blue.ps_combination_id = 11, 12
        self.Media.create([
            {'product_tmpl_id': tmpl.id, 'product_id': red.id, 'url': 'https://x/rosso.jpg', 'role': 'MAIN'},
            {'product_tmpl_id': tmpl.id, 'product_id': blue.id, 'url': 'https://x/blu.jpg', 'role': 'MAIN'},
            {'product_tmpl_id': tmpl.id, 'product_id': blue.id, 'url': 'https://x/rosso.jpg', 'role': 'PT01'},
        ])
        with patch.object(SyncEngine, '_image_bytes', side_effect=lambda kind, value: value.encode()):
            self.engine._push_images(tmpl, [])
        self.assertEqual(len(self.client.images), 2, 'immagine in comune caricata una volta')
        self.assertEqual(self.client.combo_images, {11: [901], 12: [902, 901]})

    def test_images_family_size_only_shares_first_gallery(self):
        """Varianti che cambiano solo misura (2026-12-04): le foto della prima variante, per tutte."""
        attr = self.env['product.attribute'].create({'name': 'ZZT Misura PS', 'create_variant': 'always'})
        vals = self.env['product.attribute.value'].create([{'name': n, 'attribute_id': attr.id} for n in ('S', 'M')])
        tmpl = self.env['product.template'].create({
            'name': 'ZZT Famiglia misure PS', 'type': 'consu', 'ps_product_id': 58,
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, vals.ids)]})]})
        small, medium = tmpl.product_variant_ids
        small.ps_combination_id, medium.ps_combination_id = 21, 22
        self.Media.create([
            {'product_tmpl_id': tmpl.id, 'product_id': small.id, 'url': 'https://x/s.jpg', 'role': 'MAIN'},
            {'product_tmpl_id': tmpl.id, 'product_id': small.id, 'url': 'https://x/s2.jpg', 'role': 'PT01'},
            {'product_tmpl_id': tmpl.id, 'product_id': medium.id, 'url': 'https://x/m.jpg', 'role': 'MAIN'},
        ])
        with patch.object(SyncEngine, '_image_bytes', side_effect=lambda kind, value: value.encode()):
            self.assertEqual(self.engine._push_images(tmpl, []), 2)
        self.assertEqual([b for _pid, b in self.client.images], [b'https://x/s.jpg', b'https://x/s2.jpg'])
        self.assertEqual(self.client.combo_images, {21: [901, 902], 22: [901, 902]})
        self.assertFalse(self.engine._visual_variants(tmpl))
        self.assertTrue(self.engine._visual_variants(self._family()))

    def test_images_cut_at_turn_end_resume_without_duplicates(self):
        """Tempo del turno finito a metà (2026-11-13): il turno dopo carica solo le mancanti."""
        tmpl = self._family()
        tmpl.ps_product_id = 57
        red, blue = tmpl.product_variant_ids
        red.ps_combination_id, blue.ps_combination_id = 11, 12
        self.Media.create([
            {'product_tmpl_id': tmpl.id, 'product_id': red.id, 'url': 'https://x/rosso.jpg', 'role': 'MAIN'},
            {'product_tmpl_id': tmpl.id, 'product_id': blue.id, 'url': 'https://x/blu.jpg', 'role': 'MAIN'},
            {'product_tmpl_id': tmpl.id, 'product_id': blue.id, 'url': 'https://x/rosso.jpg', 'role': 'PT01'},
        ])
        lines = []
        with patch.object(SyncEngine, '_image_bytes', side_effect=lambda kind, value: value.encode()), \
                patch.object(SyncEngine, '_out_of_time', side_effect=[False, True]):
            self.engine._push_images(tmpl, lines)
        self.assertEqual(len(self.client.images), 1)
        self.assertTrue(self.engine._images_cut)
        self.assertTrue(tmpl.ps_image_incomplete)
        self.assertFalse(tmpl.ps_image_synced)
        self.assertFalse(getattr(self.client, 'combo_images', {}), 'combinazioni associate solo a caricamento finito')
        with patch.object(SyncEngine, '_image_bytes', side_effect=lambda kind, value: value.encode()), \
                patch.object(SyncEngine, '_out_of_time', return_value=False):
            self.engine._push_images(tmpl, [])
        self.assertEqual([b for _pid, b in self.client.images], [b'https://x/rosso.jpg', b'https://x/blu.jpg'])
        self.assertEqual(self.client.combo_images, {11: [901], 12: [902, 901]})
        self.assertTrue(tmpl.ps_image_synced)
        self.assertFalse(tmpl.ps_image_incomplete)

    def _with_ps_images(self, ps_id, image_ids):
        tmpl = self.env['product.template'].create({'name': 'ZZT foto rotte', 'type': 'consu', 'ps_product_id': ps_id})
        self.Media.create({'product_tmpl_id': tmpl.id, 'product_id': tmpl.product_variant_id.id,
                           'url': 'https://x/odoo.jpg', 'role': 'MAIN'})
        tmpl.ps_image_changed = False  # foto del negozio di prima della firma (2026-12-22)
        self.client.get_product_image_ids = lambda pid: list(image_ids) if pid == ps_id else []
        return tmpl

    def test_existing_images_all_without_file_are_replaced(self):
        """Foto registrate su PS senza file (2026-11-13): si tolgono e si carica la galleria Odoo."""
        tmpl = self._with_ps_images(60, [700, 701])
        self.client.missing_files = {700, 701}
        with patch.object(SyncEngine, '_image_bytes', side_effect=lambda kind, value: value.encode()):
            n = self.engine._push_images(tmpl, [])
        self.assertEqual(n, 1)
        self.assertEqual(sorted(self.client.deleted_images), [700, 701])
        self.assertTrue(tmpl.ps_image_synced)

    def test_existing_images_partly_without_file_are_left_alone(self):
        tmpl = self._with_ps_images(61, [710, 711])
        self.client.missing_files = {711}
        lines = []
        n = self.engine._push_images(tmpl, lines)
        self.assertEqual(n, 0)
        self.assertFalse(getattr(self.client, 'deleted_images', []), 'le foto buone non si toccano')
        self.assertFalse(getattr(self.client, 'images', []))
        self.assertTrue(tmpl.ps_image_synced)
        self.assertIn('senza file', lines[-1])

    def test_check_images_includes_synced_products(self):
        tmpl = self._with_ps_images(62, [720])
        tmpl.ps_image_synced = True
        self.client.missing_files = {720}
        log = self.env['ke.prestashop.sync.log'].create({'name': 't', 'sync_type': 'sync_images', 'state': 'running'})
        with patch.object(SyncEngine, '_image_bytes', side_effect=lambda kind, value: value.encode()):
            self.engine.sync_images_to_prestashop(log, product_ids=tmpl.ids)
            self.assertFalse(getattr(self.client, 'images', []), 'senza controllo i sincronizzati si saltano')
            ok, skip, err = self.engine.sync_images_to_prestashop(log, product_ids=tmpl.ids, check=True)
        self.assertEqual((ok, err), (1, 0))
        self.assertEqual(self.client.deleted_images, [720])
        self.assertEqual(len(self.client.images), 1)

    def test_export_requeues_product_whose_images_were_cut(self):
        tmpls = self.env['product.template'].create(
            [{'name': f'ZZT foto {i}', 'type': 'consu', 'list_price': 10.0} for i in range(2)])
        log = self.env['ke.prestashop.sync.log'].create({'name': 't', 'sync_type': 'export_products', 'state': 'running'})

        def cut_images(engine, tmpl, lines, force=False, replace_changed=False):
            engine._images_cut = True
            return 1
        with patch.object(SyncEngine, '_push_images', cut_images), \
                patch.object(SyncEngine, '_ps_price', return_value=10.0), \
                patch.object(SyncEngine, '_ps_manufacturer_id', return_value=0):
            self.engine.export_products_to_ps(log, product_ids=tmpls.ids)
        self.assertEqual(len(self.client.created_products), 1)
        follow = self.env['ke.prestashop.sync.log'].search([('state', '=', 'queued')], order='id desc', limit=1)
        import json
        self.assertEqual(sorted(json.loads(follow.job_kwargs)['product_ids']), sorted(tmpls.ids),
                         'il prodotto interrotto si riprende nel turno dopo')

    @staticmethod
    def _png(color):
        """PNG 4×4 di un colore: immagini diverse = file diversi."""
        import io
        from PIL import Image
        buf = io.BytesIO()
        Image.new('RGB', (4, 4), color).save(buf, 'PNG')
        return base64.b64encode(buf.getvalue())

    @staticmethod
    def _bytes(kind, ref):
        """Al posto del download: l'indirizzo, o il colore del primo pixel del file."""
        if kind == 'url':
            return ref.encode()
        import io
        from PIL import Image
        record, field = ref
        return str(Image.open(io.BytesIO(base64.b64decode(record[field]))).getpixel((0, 0))).encode()

    def test_image_order_main_then_uploaded_then_links(self):
        """Sito (2026-12-22): principale di Odoo, poi le caricate, poi gli indirizzi; MAIN Amazon e righe escluse no."""
        tmpl = self.env['product.template'].create({'name': 'ZZT ordine foto', 'type': 'consu', 'ps_product_id': 70})
        variant = tmpl.product_variant_id
        variant.image_variant_1920 = self._png('red')
        self.Media.create([
            {'product_tmpl_id': tmpl.id, 'product_id': variant.id, 'url': 'https://x/main.jpg', 'role': 'MAIN',
             'source': 'amazon'},
            {'product_tmpl_id': tmpl.id, 'product_id': variant.id, 'url': 'https://x/pt1.jpg', 'role': 'PT01',
             'source': 'amazon'},
            {'product_tmpl_id': tmpl.id, 'url': 'https://x/tutto.jpg', 'source': 'supplier'},
            {'product_tmpl_id': tmpl.id, 'product_id': variant.id, 'url': 'https://x/brutta.jpg', 'source': 'amazon',
             'publish_site': False},
            {'product_tmpl_id': tmpl.id, 'product_id': variant.id, 'image_1920': self._png('blue'), 'source': 'manual'},
        ])
        with patch.object(SyncEngine, '_image_bytes', side_effect=self._bytes):
            self.assertEqual(self.engine._push_images(tmpl, []), 4)
        self.assertEqual([b for _pid, b in self.client.images],
                         [b'(255, 0, 0)', b'(0, 0, 255)', b'https://x/pt1.jpg', b'https://x/tutto.jpg'])
        self.assertTrue(tmpl.ps_image_signature)

    def test_changed_images_replaced_on_site_once(self):
        """Immagini cambiate in Odoo (2026-12-22): quelle sul sito si sostituiscono; senza cambi non si tocca niente."""
        tmpl = self.env['product.template'].create({'name': 'ZZT foto cambiate', 'type': 'consu', 'ps_product_id': 71})
        tmpl.image_1920 = self._png('red')
        with patch.object(SyncEngine, '_image_bytes', side_effect=self._bytes):
            self.assertEqual(self.engine._push_images(tmpl, []), 1)
            self.assertEqual(self.engine._push_images(tmpl, []), 0, 'niente di cambiato: niente da fare')
            self.assertFalse(getattr(self.client, 'deleted_images', []))
            self.Media.create({'product_tmpl_id': tmpl.id, 'image_1920': self._png('blue'), 'source': 'manual'})
            self.assertTrue(tmpl.ps_image_changed)
            self.assertFalse(tmpl.ps_image_synced, 'la sync immagini lo riprende')
            lines = []
            self.assertEqual(self.engine._push_images(tmpl, lines), 2)
        self.assertEqual(self.client.deleted_images, [901])
        self.assertIn('sostituite', lines[0])
        self.assertFalse(tmpl.ps_image_changed)

    def test_site_photos_without_signature_kept_unless_button(self):
        """Foto già sul sito mai mandate con la firma: restano, salvo "Aggiorna su sito" (replace_changed)."""
        tmpl = self._with_ps_images(72, [730])
        with patch.object(SyncEngine, '_image_bytes', side_effect=self._bytes):
            self.assertEqual(self.engine._push_images(tmpl, []), 0)
            self.assertEqual(self.engine._push_images(tmpl, [], replace_changed=True), 1)
        self.assertEqual(self.client.deleted_images, [730])

    def test_family_combination_starts_with_variant_main_image(self):
        """Sul sito la combinazione mostrava la foto del parent: ora parte dall'immagine principale della variante."""
        tmpl = self._family()
        tmpl.ps_product_id = 73
        tmpl.image_1920 = self._png('white')
        red, blue = tmpl.product_variant_ids
        red.ps_combination_id, blue.ps_combination_id = 11, 12
        red.image_variant_1920 = self._png('red')
        blue.image_variant_1920 = self._png('blue')
        self.Media.create([{'product_tmpl_id': tmpl.id, 'product_id': v.id, 'url': 'https://x/parent.jpg',
                            'role': 'PT01', 'source': 'amazon'} for v in (red, blue)])
        with patch.object(SyncEngine, '_image_bytes', side_effect=self._bytes):
            self.engine._push_images(tmpl, [])
        self.assertEqual([b for _pid, b in self.client.images],
                         [b'(255, 0, 0)', b'https://x/parent.jpg', b'(0, 0, 255)'])
        self.assertEqual(self.client.combo_images, {11: [901, 902], 12: [903, 902]})

    def test_order_row_goes_to_bought_combination(self):
        tmpl = self._family()
        red, blue = tmpl.product_variant_ids
        blue.ps_combination_id = 77
        blue.default_code = 'ZZT-BLU+'
        self.assertEqual(SyncEngine._order_row_variant(tmpl, {'product_attribute_id': '77'}), blue)
        self.assertEqual(SyncEngine._order_row_variant(tmpl, {'product_reference': 'ZZT-BLU'}), blue)
        self.assertEqual(SyncEngine._order_row_variant(tmpl, {}), red)



@tagged('post_install', '-at_install')
class TestPsExportTimeBudget(TransactionCase):
    """Export a turni (2026-11-11): il cron della coda viene interrotto da Odoo dopo 120 s."""

    def setUp(self):
        super().setUp()
        patcher = patch.object(self.env.cr, 'commit', lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = FakePsClient()
        self.engine = SyncEngine(self.env, self.client)

    def test_export_requeues_rest_when_turn_is_over(self):
        tmpls = self.env['product.template'].create(
            [{'name': f'ZZT turno {i}', 'type': 'consu', 'list_price': 10.0} for i in range(3)])
        log = self.env['ke.prestashop.sync.log'].create({'name': 't', 'sync_type': 'export_products', 'state': 'running'})
        with patch.object(SyncEngine, '_EXPORT_TIME_BUDGET_S', -1), \
                patch.object(SyncEngine, '_ps_price', return_value=10.0), \
                patch.object(SyncEngine, '_ps_manufacturer_id', return_value=0):
            self.engine.export_products_to_ps(log, product_ids=tmpls.ids)
        self.assertEqual(len(self.client.created_products), 1, 'un prodotto nel primo turno')
        follow = self.env['ke.prestashop.sync.log'].search([('state', '=', 'queued')], order='id desc', limit=1)
        import json
        self.assertEqual(sorted(json.loads(follow.job_kwargs)['product_ids']), sorted(tmpls[1:].ids))
        self.assertIn('[CONTINUA]', log.log_lines)


_PS_PRODUCT_XML = """<prestashop><product><id>7</id><id_category_default>30</id_category_default>
<price>1</price><reference>R</reference><ean13/><upc/><id_manufacturer>0</id_manufacturer><active>1</active>
<name><language id="1">Mulinello</language><language id="2">Mulinello</language><language id="3">Moulinet maison</language></name>
<description_short><language id="1">Breve</language><language id="2">Breve</language></description_short>
<link_rewrite><language id="1">mulinello</language><language id="2">mulinello</language><language id="3">moulinet</language></link_rewrite>
<associations><categories><category><id>30</id></category></categories></associations></product></prestashop>"""


@tagged('post_install', '-at_install')
class TestPsMultilang(TransactionCase):
    """Export multilingua (2026-11-13): testi propri di ogni lingua, mai il ripiego sull'italiano."""

    def setUp(self):
        super().setUp()
        for code in ('it_IT', 'fr_FR', 'de_DE'):
            self.env['res.lang']._activate_lang(code)
        self.tmpl = self.env['product.template'].with_context(lang='it_IT').create({
            'name': 'ZZT Mulinello Quick, titolo lungo', 'type': 'consu',
            'description_sale': 'Mulinello robusto.<ul><li>Frizione</li></ul>'})

    def _client(self):
        client = PsApiClient(self.env)
        client._lang_id = 1
        return client

    def test_texts_only_where_language_has_its_own(self):
        self.assertEqual(self.tmpl._ke_web_texts_lang('fr_FR', 'it_IT'), {}, 'nessun testo francese: niente')
        self.tmpl.with_context(lang='fr_FR').write({'name': 'ZZT Moulinet Quick, titre long'})
        fr = self.tmpl._ke_web_texts_lang('fr_FR', 'it_IT')
        self.assertEqual(fr['name'], 'ZZT Moulinet Quick, titre long')
        self.assertEqual(fr['slug'], 'zzt-moulinet-quick')
        self.assertNotIn('description', fr, 'descrizione solo italiana: non mandata in francese')
        self.tmpl.with_context(lang='fr_FR').write({'description_sale': 'Moulinet solide.<ul><li>Frein</li></ul>'})
        fr = self.tmpl._ke_web_texts_lang('fr_FR', 'it_IT')
        self.assertIn('<li>Frein</li>', fr['description'])
        self.assertEqual(self.tmpl._ke_web_texts_lang('de_DE', 'it_IT'), {})

    def test_engine_maps_languages_and_builds_translations(self):
        self.tmpl.with_context(lang='fr_FR').write({'name': 'ZZT Moulinet'})
        client = FakePsClient()
        client._lang_id = 1
        client.get_languages = lambda: [
            {'id': 1, 'iso_code': 'it', 'language_code': 'it-it', 'active': True},
            {'id': 2, 'iso_code': 'gb', 'language_code': 'en-gb', 'active': True},
            {'id': 3, 'iso_code': 'fr', 'language_code': 'fr-fr', 'active': True},
            {'id': 4, 'iso_code': 'de', 'language_code': 'de-de', 'active': False}]
        engine = SyncEngine(self.env, client)
        with patch.object(SyncEngine, '_ps_lang', return_value='it_IT'):
            self.assertEqual(engine._ps_lang_map().get(3), 'fr_FR')
            self.assertNotIn(4, engine._ps_lang_map(), 'lingua spenta sul negozio')
            translations = engine._ps_translations(self.tmpl)
        self.assertEqual(list(translations), [3], 'solo il francese ha testi propri')
        self.assertEqual(translations[3]['name'], 'ZZT Moulinet')

    def test_create_writes_every_language(self):
        sent = {}
        with patch.object(PsApiClient, '_post_xml', side_effect=lambda r, b: sent.update(xml=b) or 99):
            self._client().create_product('Mulinello', description='<p>Testo</p>', translations={
                3: {'name': 'Moulinet', 'description': '<p>Texte</p>', 'link_rewrite': ''}})
        import xml.etree.ElementTree as ET
        prod = ET.fromstring(sent['xml']).find('product')
        names = {n.get('id'): n.text for n in prod.find('name')}
        self.assertEqual(names, {'1': 'Mulinello', '3': 'Moulinet'})
        self.assertEqual({n.get('id'): n.text for n in prod.find('link_rewrite')}, {'1': 'mulinello', '3': 'moulinet'})
        self.assertEqual(prod.find('description/language[@id="3"]').text, '<p>Texte</p>')

    def test_update_fills_copies_keeps_site_translations(self):
        import xml.etree.ElementTree as ET
        sent = {}
        with patch.object(PsApiClient, '_get_xml_str', return_value=_PS_PRODUCT_XML), \
                patch.object(PsApiClient, '_put_xml', side_effect=lambda r, i, b: sent.update(xml=b)):
            self._client().update_product(7, 'Mulinello', translations={
                2: {'name': 'Reel', 'description_short': 'Short'},
                3: {'name': 'Moulinet Odoo', 'description_short': 'Court'}})
        prod = ET.fromstring(sent['xml']).find('product')
        names = {n.get('id'): n.text for n in prod.find('name')}
        self.assertEqual(names['2'], 'Reel', 'copia dell\'italiano: sostituita')
        self.assertEqual(names['3'], 'Moulinet maison', 'traduzione fatta sul sito: resta')
        self.assertEqual(prod.find('description_short/language[@id="3"]').text, 'Court', 'lingua mancante: aggiunta')
        self.assertEqual(names['1'], 'Mulinello')
        with patch.object(PsApiClient, '_get_xml_str', return_value=_PS_PRODUCT_XML), \
                patch.object(PsApiClient, '_put_xml', side_effect=lambda r, i, b: sent.update(xml=b)):
            self._client().update_product(7, 'Mulinello', replace_texts=True, translations={
                3: {'name': 'Moulinet Odoo'}})
        prod = ET.fromstring(sent['xml']).find('product')
        self.assertEqual(prod.find('name/language[@id="3"]').text, 'Moulinet Odoo', 'con "Aggiorna testi": sempre')


    def test_update_repairs_broken_and_missing_texts_only(self):
        """Testo rotto (HTML codificato) o mancante sul negozio: sostituito anche senza "Aggiorna testi" (2026-11-17)."""
        import xml.etree.ElementTree as ET
        broken = _PS_PRODUCT_XML.replace(
            '<description_short><language id="1">Breve</language>',
            '<description_short><language id="1">&amp;lt;ul&amp;gt;&amp;lt;li&amp;gt;Grasso&amp;lt;/li&amp;gt;&amp;lt;/ul&amp;gt;</language>'
        ).replace('<link_rewrite>', '<description><language id="1"></language></description><link_rewrite>')
        sent = {}
        with patch.object(PsApiClient, '_get_xml_str', return_value=broken), \
                patch.object(PsApiClient, '_put_xml', side_effect=lambda r, i, b: sent.update(xml=b)):
            self._client().update_product(7, 'Nome da Odoo', description_short='<ul><li>Facile</li></ul>',
                                          description='<p>Descrizione</p>')
        prod = ET.fromstring(sent['xml']).find('product')
        self.assertEqual(prod.find('description_short/language[@id="1"]').text, '<ul><li>Facile</li></ul>')
        self.assertEqual(prod.find('description/language[@id="1"]').text, '<p>Descrizione</p>', 'vuota: riempita')
        self.assertEqual(prod.find('name/language[@id="1"]').text, 'Mulinello', 'testo buono del negozio: resta')

    def test_short_description_cut_on_text_not_on_tags(self):
        """Descrizione breve (2026-12-22): limite sul solo testo, taglio a fine frase o parola, tag richiusi."""
        client = self._client()
        client._short_desc_limit = 60
        short = '<p>Mulinello leggero.</p><ul><li>Bobina</li></ul>'
        self.assertEqual(client._short_description(short), short, 'ci sta: intera, anche se l\'HTML è più lungo')
        long_ = ('<p>Mulinello leggero in grafite. Frizione anteriore precisa e regolabile.</p>'
                 '<ul><li>Bobina in alluminio</li><li>5 cuscinetti</li></ul>')
        self.assertEqual(client._short_description(long_), '<p>Mulinello leggero in grafite.</p>')
        words = '<ul><li>Bobina in alluminio anodizzato con frizione anteriore regolabile in dieci scatti</li></ul>'
        cut = client._short_description(words)
        self.assertEqual(cut, '<ul><li>Bobina in alluminio anodizzato con frizione anteriore…</li></ul>')
        self.assertLessEqual(len(_plain(cut)), 60)
        with patch('requests.get', side_effect=OSError('rete')):
            self.assertEqual(PsApiClient(self.env)._short_limit(), 800, 'negozio che non risponde: 800')

    def test_update_rewrites_short_description_cut_at_450(self):
        """Descrizione breve troncata dal vecchio taglio: riscritta anche senza "Aggiorna testi"; una scritta sul sito resta."""
        import xml.etree.ElementTree as ET
        full = '<p>' + ' '.join(f'Parola{i}' for i in range(80)) + '</p>'
        sent = {}

        def update(site_text):
            xml = _PS_PRODUCT_XML.replace('<language id="1">Breve</language>',
                                          f'<language id="1">{_xml_escape(site_text)}</language>')
            client = self._client()
            client._short_desc_limit = 800
            with patch.object(PsApiClient, '_get_xml_str', return_value=xml), \
                    patch.object(PsApiClient, '_put_xml', side_effect=lambda r, i, b: sent.update(xml=b)):
                client.update_product(7, 'Mulinello', description_short=full)
            return ET.fromstring(sent['xml']).find('product').find('description_short/language[@id="1"]').text

        self.assertEqual(update(full[:450] + '</p>'), full, 'vecchio taglio: testo intero')
        self.assertEqual(update('<p>Scritta sul sito</p>'), '<p>Scritta sul sito</p>')


def _xml_escape(text):
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


@tagged('post_install', '-at_install')
class TestPsFamilyModes(TransactionCase):
    """Famiglie (2026-11-13): combinazioni con sostituzione dei vecchi prodotti, oppure prodotti separati."""

    def setUp(self):
        super().setUp()
        patcher = patch.object(self.env.cr, 'commit', lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = FakePsClient()
        self.client.existing = {'ZZT-R': 700}
        self.client.find_product_by_reference = lambda ref: self.client.existing.get(ref)
        self.client.find_product_by_barcode = lambda code: None
        self.client.retired = []
        self.client.retire_product = lambda ps_id, redirect_to: self.client.retired.append((ps_id, redirect_to))
        self.engine = SyncEngine(self.env, self.client)
        self.params = self.env['ir.config_parameter'].sudo()
        attr = self.env['product.attribute'].create({'name': 'ZZT Colore fam', 'create_variant': 'always'})
        vals = self.env['product.attribute.value'].create(
            [{'name': n, 'attribute_id': attr.id} for n in ('Rosso', 'Blu')])
        self.tmpl = self.env['product.template'].create({
            'name': 'ZZT Famiglia', 'type': 'consu', 'list_price': 10.0,
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, vals.ids)]})]})
        red, blue = self.tmpl.product_variant_ids.sorted(
            lambda v: v.product_template_attribute_value_ids.name)[::-1][:2]
        red.default_code, blue.default_code = 'ZZT-R', 'ZZT-B'
        self.red, self.blue = red, blue

    def _export(self):
        with patch.object(SyncEngine, '_ps_price', return_value=10.0), \
                patch.object(SyncEngine, '_ps_manufacturer_id', return_value=0):
            return self.engine._export_variants_separately(self.tmpl, []) if self.engine._separate_variants() \
                else self.engine._export_configurable(self.tmpl, [])

    def test_combinations_created_in_value_order(self):
        """Combinazioni nuove nell'ordine dei valori (Blu prima di Rosso se viene prima), con la posizione."""
        self.params.set_param('ke_prestashop_sync.family_mode', 'combinations')
        self.red.product_template_attribute_value_ids.product_attribute_value_id.sequence = 2
        self.blue.product_template_attribute_value_ids.product_attribute_value_id.sequence = 1
        self._export()
        self.assertEqual([c['reference'] for c in self.client.created_combinations], ['ZZT-B', 'ZZT-R'])
        self.assertEqual(self.client.option_positions, {'Blu': 1, 'Rosso': 2})

    def test_option_names_in_site_language(self):
        """Gruppi e valori in italiano anche dal cron in inglese (2026-12-23: sul sito "Color" accanto a "Colore")."""
        self.env['res.lang']._activate_lang('it_IT')
        self.params.set_param('ke_prestashop_sync.family_mode', 'combinations')
        attr = self.red.product_template_attribute_value_ids.attribute_id
        attr.with_context(lang='en_US').name = 'ZZT Color fam'
        attr.with_context(lang='it_IT').name = 'ZZT Colore fam'
        red_value = self.red.product_template_attribute_value_ids.product_attribute_value_id
        red_value.with_context(lang='en_US').name = 'Red'
        red_value.with_context(lang='it_IT').name = 'Rosso'
        groups = []
        self.client.get_or_create_product_option = lambda name: groups.append(name) or 900
        self.engine = SyncEngine(self.env(context=dict(self.env.context, lang='en_US')), self.client)
        self._export()
        self.assertEqual(set(groups), {'ZZT Colore fam'})
        self.assertIn('Rosso', self.client.option_positions)
        self.assertNotIn('Red', self.client.option_positions)

    def test_combinations_retire_old_variant_products(self):
        self.params.set_param('ke_prestashop_sync.family_mode', 'combinations')
        self.assertEqual(self._export(), 'created')
        family_id = self.tmpl.ps_product_id
        self.assertEqual(self.client.retired, [(700, family_id)], 'vecchio prodotto del rosso: 301 alla famiglia')
        self.assertEqual(self.red.ps_legacy_product_id, 700)
        self.assertFalse(self.blue.ps_legacy_product_id)
        self._export()
        self.assertEqual(len(self.client.retired), 1, 'già sostituito: non si ripete')

    def test_moved_variant_old_combination_removed(self):
        """Variante spostata (2026-12-14): tolta la combinazione rimasta sul vecchio prodotto, e solo quella."""
        self.params.set_param('ke_prestashop_sync.family_mode', 'combinations')
        Tmpl = self.env['product.template']
        Tmpl.create({'name': 'ZZT Vecchia famiglia', 'ps_product_id': 990001})
        Tmpl.create({'name': 'ZZT Archiviata', 'ps_product_id': 990002, 'active': False})
        other = Tmpl.create({'name': 'ZZT Altro', 'ps_product_id': 990003})
        other.product_variant_id.ps_combination_id = 990103
        other.product_variant_id.active = False
        self.client.ps_combinations = [
            (990101, 990001, 'ZZT-R'),      # rimasta dopo lo spostamento: da togliere
            (990102, 990002, 'ZZT-R'),      # prodotto archiviato: lo disattiva l'export
            (990103, 990003, 'ZZT-R'),      # usata da una variante Odoo (archiviata)
            (990104, 990004, 'ZZT-R'),      # prodotto che Odoo non conosce
        ]
        self.blue.ps_combination_id = 990200
        self._export()
        self.assertEqual(self.client.combination_searches, [['ZZT-R']], 'solo le varianti senza combinazione')
        self.assertEqual(self.client.deleted_combinations, [990101])
        self.assertTrue(self.red.ps_combination_id)
        self._export()
        self.assertEqual(len(self.client.combination_searches), 1, 'già create: nessuna ricerca in più')

    def test_old_combination_stays_if_new_one_fails(self):
        self.params.set_param('ke_prestashop_sync.family_mode', 'combinations')
        self.env['product.template'].create({'name': 'ZZT Vecchia famiglia', 'ps_product_id': 990001})
        self.client.ps_combinations = [(990101, 990001, 'ZZT-R')]
        with patch.object(self.client, 'create_combination', lambda **kw: 0):
            self._export()
        self.assertEqual(self.client.deleted_combinations, [])

        def refused(combo_id):
            raise ValueError('HTTP 405')
        with patch.object(self.client, 'delete_combination', refused):
            self.assertNotEqual(self._export(), 'err', 'cancellazione rifiutata: la famiglia si pubblica lo stesso')
        self.assertTrue(self.red.ps_combination_id)

    def test_relabel_keeps_combination(self):
        """Etichetta cambiata restando nella famiglia: stessa combinazione, l'export ne aggiorna il nome."""
        self.red.ps_combination_id = 990101
        self.tmpl.ke_family_relabel({self.red.id: 'Rosso fuoco'})
        self.assertEqual(self.red.ps_combination_id, 990101)
        self.assertTrue(self.red.ps_options_dirty)
        self.assertFalse(self.blue.ps_options_dirty)

    def test_combinations_keep_old_products_if_asked(self):
        self.params.set_param('ke_prestashop_sync.family_mode', 'combinations')
        self.params.set_param('ke_prestashop_sync.keep_legacy_products', 'True')
        self._export()
        self.assertEqual(self.client.retired, [])

    def test_separate_products_link_existing_and_create_missing(self):
        self.params.set_param('ke_prestashop_sync.family_mode', 'separate')
        self.assertEqual(self._export(), 'created')
        self.assertEqual(self.red.ps_variant_product_id, 700, 'rosso: già sul negozio, collegato')
        self.assertTrue(self.blue.ps_variant_product_id and self.blue.ps_variant_product_id != 700)
        self.assertFalse(self.tmpl.ps_product_id, 'nessun prodotto famiglia')
        self.assertEqual(self.client.created_combinations, [])
        updated = dict(self.client.product_updates)
        self.assertIn('Rosso', updated[700]['name'])
        created = self.client.created_products[-1]
        self.assertIn('Blu', created['name'])
        self.assertEqual(created['reference'], 'ZZT-B')
        self.assertTrue(created['link_rewrite'].endswith('-Blu'))

    def test_order_row_goes_to_variant_of_separate_or_retired_product(self):
        self.red.ps_variant_product_id = 701
        self.blue.ps_legacy_product_id = 702
        Variant = self.env['product.product']
        for ps_id, expected in ((701, self.red), (702, self.blue)):
            hit = Variant.search(['|', ('ps_variant_product_id', '=', ps_id), ('ps_legacy_product_id', '=', ps_id)])
            self.assertEqual(hit, expected)

    def test_wizard_mode_overrides_settings(self):
        self.params.set_param('ke_prestashop_sync.family_mode', 'combinations')
        wiz = self.env['ke.ps.product.export'].create({'export_mode': 'selected', 'product_ids': [(6, 0, self.tmpl.ids)],
                                                       'only_in_stock': False, 'family_mode': 'separate'})
        self.assertTrue(wiz.family_mode_changed)
        log = self.env['ke.prestashop.sync.log'].create({'name': 't', 'sync_type': 'export_products', 'state': 'running'})
        with patch.object(SyncEngine, '_ps_price', return_value=10.0), \
                patch.object(SyncEngine, '_ps_manufacturer_id', return_value=0):
            self.engine.export_products_to_ps(log, product_ids=self.tmpl.ids, family_mode='separate')
        self.assertEqual(self.red.ps_variant_product_id, 700)
        self.assertFalse(self.tmpl.ps_product_id)


@tagged('post_install', '-at_install')
class TestPsCategoryTree(TransactionCase):
    """Albero del sito = albero Odoo (2026-11-17)."""

    def setUp(self):
        super().setUp()
        patcher = patch.object(self.env.cr, 'commit', lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = FakePsClient()
        self.engine = SyncEngine(self.env, self.client)
        PsCat = self.env['ke.prestashop.category']
        PsCat._sync_from_prestashop(self.client)
        ps = {c.ps_id: c for c in PsCat.search([])}
        Categ = self.env['product.category']
        self.fishing = Categ.create({'name': 'ZZC Pesca', 'ps_publish': True, 'ps_category_id': ps[30].id})
        self.reels = Categ.create({'name': 'ZZC Mulinelli', 'parent_id': self.fishing.id, 'ps_category_id': ps[30].id})
        self.spin = Categ.create({'name': 'ZZC Spinning', 'parent_id': self.reels.id, 'ps_category_id': ps[31].id})
        self.empty = Categ.create({'name': 'ZZC Vuota', 'parent_id': self.fishing.id})
        self.other = Categ.create({'name': 'ZZC Altro'})
        self.env['product.template'].create({'name': 'ZZC Mulinello', 'categ_id': self.spin.id, 'ps_product_id': 777})

    def _log(self):
        return self.env['ke.prestashop.sync.log'].create({'name': 't', 'sync_type': 'sync_categories',
                                                          'state': 'running'})

    def test_deleted_on_shop_are_recreated(self):
        """Categorie cancellate dal negozio per farle ricreare (2026-11-29): niente 404, si ricreano."""
        self.engine.sync_category_tree(self._log())
        old_ids = {self.fishing.ps_category_id.ps_id, self.reels.ps_category_id.ps_id, self.spin.ps_category_id.ps_id}
        base = FakePsClient.get_categories(self.client)
        self.client.created_categories = []
        self.client.get_categories = lambda: [c for c in base if c['id'] in (1, 2)] + self.client.created_categories
        self.client.category_updates = []
        created, reused, errors = self.engine.sync_category_tree(self._log())
        self.assertEqual(errors, 0)
        self.assertFalse(self.client.category_updates, 'nessuna scrittura sulle categorie cancellate')
        new_ids = {self.fishing.ps_category_id.ps_id, self.reels.ps_category_id.ps_id, self.spin.ps_category_id.ps_id}
        self.assertFalse(old_ids & new_ids)
        self.assertEqual(self.fishing.ps_category_id.parent_ps_id, 2)
        self.assertEqual(self.spin.ps_category_id.parent_ps_id, self.reels.ps_category_id.ps_id)
        self.assertFalse(self.env['ke.prestashop.category'].with_context(active_test=False).search(
            [('ps_id', 'in', [30, 31])]), 'tolte anche dalla copia in Odoo')

    def test_empty_read_removes_nothing(self):
        """Una lettura vuota dal negozio (errore) non toglie le categorie dalla copia."""
        self.client.get_categories = lambda: []
        self.env['ke.prestashop.category']._sync_from_prestashop(self.client)
        self.assertEqual(self.fishing.ps_category_id.ps_id, 30)

    def test_404_on_update_recreates(self):
        """Cancellata dopo l'ultima lettura: il 404 dell'aggiornamento la fa ricreare."""
        def update(ps_id, names=None, active=None):
            raise PsResourceNotFound(f'GET categories/{ps_id} → HTTP 404')
        self.client.update_category = update
        created, reused, errors = self.engine.sync_category_tree(self._log())
        self.assertEqual(errors, 0)
        self.assertNotEqual(self.fishing.ps_category_id.ps_id, 30)
        self.assertEqual(self.fishing.ps_category_id.parent_ps_id, 2)

    def test_reuse_consistent_create_the_rest(self):
        created, reused, errors = self.engine.sync_category_tree(self._log())
        self.assertEqual(errors, 0)
        self.assertEqual(self.fishing.ps_category_id.ps_id, 30, 'coerente (sotto Home): riusata')
        self.assertNotEqual(self.reels.ps_category_id.ps_id, 30, 'già usata dal padre: nuova')
        self.assertEqual(self.reels.ps_category_id.parent_ps_id, 30)
        self.assertNotEqual(self.spin.ps_category_id.ps_id, 31, 'la 31 sta sotto la 30, non sotto Mulinelli: nuova')
        self.assertEqual(self.spin.ps_category_id.parent_ps_id, self.reels.ps_category_id.ps_id)
        self.assertTrue(self.spin.ps_category_id.odoo_managed)
        made = {c['name']: c for c in self.client.created_categories}
        self.assertTrue(made['ZZC Spinning']['active'])
        self.assertFalse(made['ZZC Vuota']['active'], 'nessun prodotto pubblicato: spenta')
        self.assertNotIn('ZZC Altro', made, 'ramo non pubblicato')
        self.assertEqual(self.env['ir.config_parameter'].sudo().get_param(
            'ke_prestashop_sync.category_tree_from_odoo'), 'True')

    def test_second_run_reuses_what_it_created(self):
        self.engine.sync_category_tree(self._log())
        first = {c.id: c.ps_category_id.ps_id for c in (self.reels | self.spin | self.empty)}
        n = len(self.client.created_categories)
        created, reused, errors = self.engine.sync_category_tree(self._log())
        self.assertEqual(created, 0)
        self.assertEqual(len(self.client.created_categories), n)
        self.assertEqual({c.id: c.ps_category_id.ps_id for c in (self.reels | self.spin | self.empty)}, first)

    def test_orphan_category_from_interrupted_run_is_adopted(self):
        """Categoria già creata sul negozio da un giro interrotto: si adotta, niente doppione (2026-11-17)."""
        orphan = self.client.create_category(30, {1: 'ZZC Mulinelli'})
        self.env['ke.prestashop.category']._sync_from_prestashop(self.client)
        n = len(self.client.created_categories)
        self.engine.sync_category_tree(self._log())
        self.assertEqual(self.reels.ps_category_id.ps_id, orphan)
        self.assertFalse([c for c in self.client.created_categories[n:] if c['name'] == 'ZZC Mulinelli'])

    def test_export_queues_category_sync_at_the_end(self):
        self.engine.sync_category_tree(self._log())
        tmpl = self.env['product.template'].create({'name': 'ZZC Nuovo', 'categ_id': self.spin.id,
                                                    'type': 'consu', 'list_price': 5.0})
        log = self.env['ke.prestashop.sync.log'].create({'name': 't', 'sync_type': 'export_products',
                                                         'state': 'running'})
        Log = self.env['ke.prestashop.sync.log']
        Log.search([('sync_type', '=', 'sync_categories'), ('state', 'in', ('queued', 'running'))]).write(
            {'state': 'done'})
        with patch.object(SyncEngine, '_ps_price', return_value=5.0), \
                patch.object(SyncEngine, '_ps_manufacturer_id', return_value=0):
            self.engine.export_products_to_ps(log, product_ids=tmpl.ids)
        self.assertTrue(Log.search([('sync_type', '=', 'sync_categories'), ('state', '=', 'queued')]))
        self.assertIn('[CATEGORIE]', log.log_lines)

    def test_export_recreates_deleted_categories_first(self):
        """Categorie cancellate sul negozio (2026-11-29): l'export accoda prima l'albero, poi sé stesso."""
        self.engine.sync_category_tree(self._log())
        tmpl = self.env['product.template'].create({'name': 'ZZC Nuovo', 'categ_id': self.spin.id,
                                                    'type': 'consu', 'list_price': 5.0})
        base = FakePsClient.get_categories(self.client)
        self.client.created_categories = []
        self.client.get_categories = lambda: [c for c in base if c['id'] in (1, 2)] + self.client.created_categories
        Log = self.env['ke.prestashop.sync.log']
        Log.search([('state', 'in', ('queued', 'running'))]).write({'state': 'done'})
        log = Log.create({'name': 't', 'sync_type': 'export_products', 'state': 'running'})
        self.client.created_products = []
        self.engine.export_products_to_ps(log, product_ids=tmpl.ids)
        self.assertIn('prima si ricrea', log.log_lines)
        self.assertFalse(tmpl.ps_product_id, 'nessun prodotto mandato alle categorie cancellate')
        queued = Log.search([('state', '=', 'queued')], order='create_date, id')
        self.assertEqual(queued.mapped('job_method'), ['sync_category_tree', 'export_products_to_ps'])
        kwargs = json.loads(queued[1].job_kwargs)
        self.assertEqual((kwargs['product_ids'], kwargs['categories_checked']), (tmpl.ids, True))
        # Giro della coda: albero, poi l'export che non ricontrolla.
        self.engine.sync_category_tree(queued[0])
        self.assertTrue(self.spin.ps_category_id)
        with patch.object(SyncEngine, '_ps_price', return_value=5.0), \
                patch.object(SyncEngine, '_ps_manufacturer_id', return_value=0):
            self.engine.export_products_to_ps(queued[1], **kwargs)
        self.assertTrue(tmpl.ps_product_id)

    def test_export_without_missing_categories_goes_on(self):
        self.engine.sync_category_tree(self._log())
        tmpl = self.env['product.template'].create({'name': 'ZZC Nuovo 2', 'categ_id': self.spin.id,
                                                    'type': 'consu', 'list_price': 5.0})
        log = self.env['ke.prestashop.sync.log'].create({'name': 't', 'sync_type': 'export_products',
                                                         'state': 'running'})
        with patch.object(SyncEngine, '_ps_price', return_value=5.0), \
                patch.object(SyncEngine, '_ps_manufacturer_id', return_value=0):
            self.engine.export_products_to_ps(log, product_ids=tmpl.ids)
        self.assertTrue(tmpl.ps_product_id)
        self.assertNotIn('prima si ricrea', log.log_lines or '')

    def test_in_site_filter_and_counts(self):
        Categ = self.env['product.category']
        in_site = Categ.search([('ps_in_site', '=', True)])
        self.assertEqual(in_site & (self.fishing | self.reels | self.spin | self.empty | self.other),
                         self.fishing | self.reels | self.spin | self.empty)
        self.assertNotIn(self.other, in_site)
        self.assertIn(self.other, Categ.search([('ps_in_site', '=', False)]))
        self.assertEqual(self.fishing.ps_published_count, 1)
        self.assertEqual(self.empty.ps_published_count, 0)


class FakeFeatureClient(FakePsClient):
    """Caratteristiche PS in memoria (2026-11-27)."""

    _lang_id = 1
    _feature_text = staticmethod(PsApiClient._feature_text)

    def __init__(self):
        super().__init__()
        self.features = {'peso': 7}                 # già sul negozio
        self.feature_values = {7: {'86 g': 70}}     # valore già sul negozio
        self.created_features = []
        self.created_values = []
        self.product_features = {}

    def get_languages(self):
        return [{'id': 1, 'iso_code': 'it', 'language_code': 'it-it', 'active': True},
                {'id': 3, 'iso_code': 'fr', 'language_code': 'fr-fr', 'active': True}]

    def get_features(self):
        return dict(self.features)

    def create_feature(self, names):
        self._next_id += 1
        self.created_features.append(names)
        return self._next_id

    def get_feature_values(self, feature_id):
        return dict(self.feature_values.get(feature_id, {}))

    def create_feature_value(self, feature_id, values):
        self._next_id += 1
        self.created_values.append((feature_id, values))
        return self._next_id

    def set_product_features(self, ps_id, pairs):
        wanted = sorted(set(pairs))
        if self.product_features.get(ps_id) == wanted:
            return False
        self.product_features[ps_id] = wanted
        return True


@tagged('post_install', '-at_install')
class TestPsFeatures(TransactionCase):
    """Specifiche tecniche → caratteristiche PS (2026-11-27)."""

    def setUp(self):
        super().setUp()
        patcher = patch.object(self.env.cr, 'commit', lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        for code in ('it_IT', 'fr_FR'):
            self.env['res.lang']._activate_lang(code)
        self.client = FakeFeatureClient()
        self.engine = SyncEngine(self.env, self.client)
        lang_patch = patch.object(SyncEngine, '_ps_lang', return_value='it_IT')
        lang_patch.start()
        self.addCleanup(lang_patch.stop)
        Key = self.env['ke.product.spec.key']
        self.k_len = Key._ensure('zzt_len', {'it_IT': 'ZZT Lunghezza', 'fr_FR': 'ZZT Longueur'}, sequence=1)
        self.k_weight = Key._ensure('zzt_weight', {'it_IT': 'Peso'}, sequence=2)
        self.k_hidden = Key._ensure('zzt_hidden', {'it_IT': 'ZZT Codice interno'}, sequence=3)
        self.k_hidden.website_visible = False
        attr = self.env['product.attribute'].create({'name': 'ZZT Lung PS', 'create_variant': 'always'})
        vals = self.env['product.attribute.value'].create(
            [{'name': n, 'attribute_id': attr.id} for n in ('1,80', '2,10', '2,40')])
        self.tmpl = self.env['product.template'].create({
            'name': 'ZZT Canna PS', 'type': 'consu',
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, vals.ids)]})]})
        self.v1, self.v2, self.v3 = self.tmpl.product_variant_ids
        Spec = self.env['ke.product.spec'].with_context(lang='it_IT')
        for variant, text in ((self.v1, '1,80 m'), (self.v2, '2,10 m'), (self.v3, '2,10 m')):
            Spec.create({'product_tmpl_id': self.tmpl.id, 'product_id': variant.id,
                         'key_id': self.k_len.id, 'value': text})
        Spec.create({'product_tmpl_id': self.tmpl.id, 'key_id': self.k_weight.id, 'value': '86 g'})
        Spec.create({'product_tmpl_id': self.tmpl.id, 'key_id': self.k_hidden.id, 'value': 'X1'})
        Spec.create({'product_tmpl_id': self.tmpl.id, 'product_id': self.v1.id,
                     'key_id': self.k_weight.id, 'value': '90 g'})
        k_color = self.env['ke.product.spec.key']._ensure('zzt_color', {'it_IT': 'ZZT Colore'}, sequence=4)
        Spec.create({'product_tmpl_id': self.tmpl.id, 'key_id': k_color.id, 'value': 'argento 2 pz',
                     'source': 'amazon'})

    def test_family_gets_distinct_values_of_visible_specs(self):
        lines = []
        self.engine._push_features(self.tmpl, 500, lines)
        specs = self.engine._feature_specs(self.tmpl)
        self.assertEqual([[v['it_IT'] for v in values] for _n, values in specs],
                         [['1,80 m', '2,10 m'], ['90 g', '86 g']],
                         'valori distinti per variante (la variante batte il prodotto), niente specifiche nascoste '
                         'né di Amazon')
        self.assertEqual(self.client.created_features, [{1: 'ZZT Lunghezza', 3: 'ZZT Longueur'}],
                         '"Peso" esiste già sul negozio: si riusa; la nuova ha anche il francese')
        weight_pairs = [p for p in self.client.product_features[500] if p[0] == 7]
        self.assertIn((7, 70), weight_pairs, '"86 g" già sul negozio: stesso valore, niente doppioni')
        self.assertEqual(len(self.client.product_features[500]), 4)
        self.assertTrue(any(l.startswith('[CARATT]') for l in lines))

    def test_values_shared_and_no_write_when_unchanged(self):
        self.engine._push_features(self.tmpl, 500, [])
        created = len(self.client.created_values)
        lines = []
        self.engine._push_features(self.tmpl, 500, lines)
        self.assertEqual(len(self.client.created_values), created, 'valori già creati: riusati')
        self.assertFalse(lines, 'già uguali: nessuna riga, nessuna scrittura')

    def test_single_variant_product_gets_only_its_values(self):
        self.engine._push_features(self.tmpl, 600, [], variant=self.v2)
        specs = self.engine._feature_specs(self.tmpl, self.v2)
        self.assertEqual([[v['it_IT'] for v in values] for _n, values in specs], [['2,10 m'], ['86 g']])
        self.assertEqual(len(self.client.product_features[600]), 2)

    def test_error_does_not_stop_export(self):
        self.client.get_features = lambda: (_ for _ in ()).throw(RuntimeError('PS giù'))
        lines = []
        self.engine._push_features(self.tmpl, 500, lines)
        self.assertTrue(lines[0].startswith('[ERR]'))

    def test_client_replaces_product_features_in_xml(self):
        client = PsApiClient(self.env)
        xml = ('<?xml version="1.0" encoding="UTF-8"?><prestashop><product><id>5</id><quantity>3</quantity>'
               '<associations><product_features><product_feature><id>1</id><id_feature_value>9</id_feature_value>'
               '</product_feature></product_features></associations></product></prestashop>')
        sent = []
        with patch.object(PsApiClient, '_get_xml_str', return_value=xml), \
                patch.object(PsApiClient, '_put_xml', lambda self, r, i, b: sent.append(b.decode())):
            self.assertFalse(client.set_product_features(5, [(1, 9)]), 'già così: nessun PUT')
            self.assertTrue(client.set_product_features(5, [(2, 20), (2, 21)]))
        self.assertEqual(len(sent), 1)
        self.assertIn('<id>2</id><id_feature_value>20</id_feature_value>', sent[0])
        self.assertNotIn('<id_feature_value>9</id_feature_value>', sent[0])
        self.assertNotIn('<quantity>', sent[0], 'campi in sola lettura tolti')
        self.assertEqual(PsApiClient._feature_text(' a<b>={c} ', 255), 'abc')
