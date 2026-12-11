"""
Import ordini Amazon (2026-12-09, deciso con l'utente): confermato all'import (merce riservata nel magazzino
del canale), consegna convalidata quando Amazon lo segna spedito, annullato se annullato, team di vendita per
marketplace, mai doppioni, periodo "dal giorno al giorno" per lo storico. Nessuna chiamata Amazon: client
finto scritto a mano, righe dal dict del report.
"""
from datetime import datetime, timedelta, timezone

from psycopg2 import IntegrityError

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine
from .common import no_commit


class _OrdersClient:
    def __init__(self, marketplace_id):
        self.marketplace_id = marketplace_id

    def get_order_items(self, order_id):
        raise AssertionError('le righe arrivano dal report')


@tagged('post_install', '-at_install')
class TestOrderImport(TransactionCase):

    def setUp(self):
        super().setUp()
        self.marketplace = self.env.ref('ke_amazon_sync.amazon_marketplace_it')
        self.marketplace.active = True
        self.fbm = self.env['stock.warehouse'].create({'name': 'ZZ FBM', 'code': 'ZFBM'})
        self.env.company.amazon_fbm_warehouse_id = self.fbm
        self.product = self.env['product.product'].create({
            'name': 'ZZ Ordine Amazon', 'type': 'consu', 'is_storable': True, 'x_amazon_sku': 'ZZ-SKU-1'})
        self.env['stock.quant']._update_available_quantity(self.product, self.fbm.lot_stock_id, 5)
        self.engine = SyncEngine(self.env, _OrdersClient(self.marketplace.marketplace_id))
        self.log = self.env['ke.amazon.sync.log'].create({
            'name': 'test', 'sync_type': 'import_orders', 'state': 'running'})
        self.items = {'111-0000001-0000001': [{
            'sku': 'ZZ-SKU-1', 'asin': 'B000TEST', 'product-name': 'ZZ', 'quantity': '2',
            'item-price': '24.40', 'item-tax': '4.40', 'order-item-id': '1'}]}

    def _run(self, status, channel='MFN'):
        order = {'AmazonOrderId': '111-0000001-0000001', 'OrderStatus': status, 'FulfillmentChannel': channel,
                 'PurchaseDate': '2026-12-01T10:00:00Z', 'BuyerInfo': {'BuyerEmail': 'zz@marketplace.amazon.it'},
                 'ShippingAddress': {'City': 'Roma', 'CountryCode': 'IT'}}
        with no_commit(self.env):
            self.engine.import_orders_chunk(self.log, [order], items_by_order_id=self.items)
        return self.env['sale.order'].search([('x_amazon_order_id', '=', '111-0000001-0000001')])

    def test_fbm_confirm_then_ship(self):
        order = self._run('Unshipped')
        self.assertEqual(order.state, 'sale', 'confermato all\'import')
        self.assertEqual(order.warehouse_id, self.fbm)
        self.assertEqual(order.team_id.name, 'Amazon IT')
        self.assertEqual(self.marketplace.team_id, order.team_id)
        self.assertEqual(order.picking_ids.state, 'assigned', 'merce riservata nel magazzino FBM')
        self.assertEqual(order.order_line.price_unit, 10.0, 'prezzo netto unitario')
        self.assertEqual(str(order.date_order), '2026-12-01 10:00:00')

        again = self._run('Unshipped')
        self.assertEqual(again, order, 'secondo giro: nessun doppione')
        self.assertEqual(len(order.order_line), 1, 'righe non duplicate')

        self.env.company.stock_move_email_validation = True
        self._run('Shipped')
        self.assertEqual(order.picking_ids.state, 'done', 'spedito: consegna convalidata')
        self.assertFalse(order.picking_ids.message_ids.filtered(lambda m: m.message_type == 'comment'),
                         'nessuna email di spedizione al cliente (Amazon vieta i contatti)')
        self.assertEqual(self.product.with_context(warehouse_id=self.fbm.id).qty_available, 3)
        self.assertFalse(order.invoice_ids, 'nessuna fattura automatica')

        self._run('Canceled')
        self.assertEqual(order.state, 'sale', 'già uscita: non si annulla')
        self.assertTrue(order.x_amazon_cancel_warned)

    def test_fba_order_no_reservation_no_move(self):
        """FBA: confermato, ma la giacenza FBA la aggiorna la Sync Giacenze FBA, non gli ordini."""
        fba = self.env['stock.warehouse'].create({'name': 'ZZ FBA', 'code': 'ZFBA'})
        self.env.company.amazon_fba_warehouse_id = fba
        self.marketplace.fba_warehouse_id = fba
        self.env['stock.quant']._update_available_quantity(self.product, fba.lot_stock_id, 5)
        order = self._run('Unshipped', channel='AFN')
        self.assertEqual(order.state, 'sale', 'confermato: conta nelle analisi vendite')
        self.assertEqual(order.picking_ids.state, 'cancel', 'nessuna riserva')
        self._run('Shipped', channel='AFN')
        self.assertEqual(len(order.picking_ids), 1)
        self.assertEqual(self.product.with_context(warehouse_id=fba.id).qty_available, 5, 'nessun movimento')
        self._run('Canceled', channel='AFN')
        self.assertEqual(order.state, 'cancel')

    def test_orders_before_stock_start_do_not_move_stock(self):
        """Primo import / storico: ordini già spediti prima della data non scaricano di nuovo il magazzino."""
        self.env['ir.config_parameter'].sudo().set_param('ke_amazon_sync.orders_stock_from', '2026-12-05')
        order = self._run('Shipped')
        self.assertEqual(order.state, 'sale', 'confermato: conta nelle analisi vendite')
        self.assertEqual(order.picking_ids.state, 'cancel')
        self.assertEqual(self.product.with_context(warehouse_id=self.fbm.id).qty_available, 5)
        self._run('Shipped')
        self.assertEqual(len(order.picking_ids), 1)

    def test_invoiced_by_amazon_nothing_to_invoice(self):
        """Fatture emesse da Amazon: "Nulla da fatturare", "Crea fattura" non li considera."""
        order = self._run('Shipped', channel='AFN')
        self.assertTrue(order.x_amazon_invoiced_by_amazon)
        self.assertEqual(order.order_line.qty_to_invoice, 0)
        self.assertEqual(order.invoice_status, 'no')
        self.marketplace.invoices_by_amazon = False
        self.assertFalse(order.x_amazon_invoiced_by_amazon)
        self.assertEqual(order.invoice_status, 'to invoice', 'fatturato dal venditore: da fatturare')

    def test_cancel_before_shipping_releases_stock(self):
        order = self._run('Unshipped')
        self._run('Canceled')
        self.assertEqual(order.state, 'cancel')
        self.assertEqual(order.picking_ids.state, 'cancel')

    def test_cancelled_order_never_imported(self):
        self.assertFalse(self._run('Canceled'))

    def test_log_warns_unknown_sku_and_missing_items(self):
        """Log dell'import (2026-12-11): SKU senza prodotto in Odoo e ordini per cui Amazon non dà righe."""
        self.items['111-0000001-0000001'][0]['sku'] = 'ZZ-NOPE+'
        order = self._run('Shipped', channel='AFN')
        self.assertEqual(order.order_line.display_type, 'line_note')
        self.assertIn(f'ATTENZIONE 111-0000001-0000001 ({order.name}): SKU ZZ-NOPE+ (ASIN B000TEST) '
                      'senza prodotto in Odoo', self.log.log_lines)

        self.items = {}
        self.engine.client.get_order_items = lambda order_id: []
        self.log.log_lines = ''
        order.order_line.unlink()
        self._run('Shipped', channel='AFN')
        self.assertIn(f'ATTENZIONE 111-0000001-0000001 ({order.name}): Amazon non ha restituito righe',
                      self.log.log_lines, 'ordine già in Odoo senza righe: si ritenta e si avvisa')

    def test_unique_amazon_order_id(self):
        partner = self.env['res.partner'].create({'name': 'ZZ'})
        Sale = self.env['sale.order']
        Sale.create({'partner_id': partner.id, 'x_amazon_order_id': '111-X'})
        Sale.create({'partner_id': partner.id})
        Sale.create({'partner_id': partner.id})
        with self.assertRaises(IntegrityError), self.env.cr.savepoint():
            Sale.create({'partner_id': partner.id, 'x_amazon_order_id': '111-X'})
            self.env.flush_all()

    def test_orders_window(self):
        Log = self.env['ke.amazon.sync.log']
        params = self.env['ir.config_parameter'].sudo()
        window, _text = Log._orders_window('2025-03-01', '2025-03-31')
        self.assertEqual(window, {'created_after': '2025-02-28T23:00:00Z', 'created_before': '2025-03-31T21:59:59Z'})
        window, _text = Log._orders_window('2025-03-01', str(datetime.now(timezone.utc).date()))
        before = datetime.strptime(window['created_before'], '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
        self.assertLess(before, datetime.now(timezone.utc) - timedelta(minutes=2), 'Amazon: almeno 2 minuti fa')

        params.set_param('ke_amazon_sync.orders_days_back', '10')
        params.set_param(Log._ORDERS_CURSOR, '')
        window, _text = Log._orders_window(incremental=True)
        self.assertIn('created_after', window, 'primo import: ultimi N giorni')
        params.set_param(Log._ORDERS_CURSOR, '2026-12-09T10:00:00Z')
        self.assertEqual(Log._orders_window(incremental=True)[0], {'last_updated_after': '2026-12-09T09:45:00Z'})

    def test_cursor_moves_only_after_clean_incremental_run(self):
        Log = self.env['ke.amazon.sync.log']
        params = self.env['ir.config_parameter'].sudo()
        params.set_param(Log._ORDERS_CURSOR, '2026-12-01T00:00:00Z')
        params.set_param('ke_amazon_sync.orders_import_started_at', '2026-12-09T10:00:00Z')
        params.set_param('ke_amazon_sync.orders_import_incremental', '1')
        self.log.products_error = 1
        with no_commit(self.env):
            Log._finish_import_orders(self.log)
        self.assertEqual(params.get_param(Log._ORDERS_CURSOR), '2026-12-01T00:00:00Z', 'errori: si rilegge')
        self.log.products_error = 0
        with no_commit(self.env):
            Log._finish_import_orders(self.log)
        self.assertEqual(params.get_param(Log._ORDERS_CURSOR), '2026-12-09T10:00:00Z')
        params.set_param('ke_amazon_sync.orders_import_incremental', '')
        params.set_param('ke_amazon_sync.orders_import_started_at', '2027-01-01T00:00:00Z')
        with no_commit(self.env):
            Log._finish_import_orders(self.log)
        self.assertEqual(params.get_param(Log._ORDERS_CURSOR), '2026-12-09T10:00:00Z', 'periodo: cursore fermo')
