"""
Merce pronta ma non ancora inventariata, chiusura del trasferimento FBA senza
righe perse e piano inbound partito dallo scaffale (richieste del 2026-12-14).
"""
from contextlib import contextmanager
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests.common import Form, TransactionCase, tagged

from ..services.sync_engine import SyncEngine
from .common import no_commit
from .test_inbound_plan import FakeInboundClient


class FbaCase(TransactionCase):

    def setUp(self):
        super().setUp()
        self.source_wh = self.env['stock.warehouse'].create({'name': 'ZZT Scaffale', 'code': 'ZSC1'})
        self.fba_wh = self.env['stock.warehouse'].create({'name': 'ZZT FBA Scaffale', 'code': 'ZSC2'})
        self.env.company.amazon_fba_warehouse_id = self.fba_wh.id
        self.env.company.amazon_default_warehouse_id = self.source_wh.id
        self.stock = self.source_wh.lot_stock_id
        self.labeled = self._product('LBL', 'X0ZZSCAFFALE')
        self.own_brand = self._product('OWN', 'B0ZZSCAFFALE')
        # In produzione la stampa può andare in coda su una postazione.
        self.env['ke.amazon.print.station'].search([]).write({'active': False}) \
            if 'active' in self.env['ke.amazon.print.station']._fields else None

    def _product(self, code, fnsku):
        return self.env['product.product'].create({
            'name': f'ZZT {code}', 'type': 'consu', 'is_storable': True, 'default_code': f'ZZT-SC-{code}',
            'x_amazon_sku': f'ZZT-SC-{code}+', 'x_amazon_fnsku': fnsku, 'barcode': f'ZZTSC{code}',
            'x_amazon_fulfillment': 'fba',
        })

    def _add(self, product, qty, location=None):
        self.env['stock.quant']._update_available_quantity(product, location or self.stock, qty)

    def _on_hand(self, product, location=None):
        return sum(self.env['stock.quant'].search([
            ('product_id', '=', product.id), ('location_id', 'child_of', (location or self.stock).id),
        ]).mapped('quantity'))

    def _ship(self, *lines):
        return SyncEngine(self.env, None).ship_to_fba(self.source_wh, list(lines))

    def _line(self, picking, product):
        return picking.move_ids.filtered(lambda m: m.product_id == product)


@tagged('post_install', '-at_install', 'ke_amazon_sync_matching')
class TestFbaMissingStock(FbaCase):

    def test_missing_stock_added_only_for_the_difference(self):
        self._add(self.labeled, 2)
        picking = self._ship((self.labeled, 5), (self.own_brand, 3))
        self.assertEqual(self._on_hand(self.labeled), 5)
        self.assertEqual(self._on_hand(self.own_brand), 3)
        self.assertEqual(picking.move_ids.mapped('quantity'), [5, 3], 'tutto riservato')
        self.assertTrue(picking.message_ids.filtered(lambda m: 'non ancora inventariata' in (m.body or '')))
        self.assertTrue(self.env['stock.move'].search_count([
            ('product_id', '=', self.labeled.id), ('is_inventory', '=', True), ('state', '=', 'done')]))

    def test_shelf_stock_is_enough_nothing_added(self):
        shelf = self.env['stock.location'].create({'name': 'M1', 'location_id': self.stock.id})
        self._add(self.labeled, 5, shelf)
        self._ship((self.labeled, 5))
        self.assertEqual(self._on_hand(self.labeled), 5)

    def test_stock_reserved_by_others_is_left_alone(self):
        self._add(self.labeled, 4)
        other = self._ship((self.labeled, 4))
        self._ship((self.labeled, 1))
        self.assertEqual(self._on_hand(self.labeled), 5)
        self.assertEqual(other.move_ids.quantity, 4)

    def test_wizard_shows_what_will_be_added_and_blocks_duplicates(self):
        self._add(self.labeled, 2)
        with Form(self.env['ke.amazon.ship.wizard']) as form:
            with form.line_ids.new() as line:
                line.product_id = self.labeled
                line.quantity = 5
                self.assertEqual(line.available_qty, 2)
                self.assertEqual(line.to_add_qty, 3)
        wizard = form.save()
        self.env['ke.amazon.ship.wizard.line'].create({
            'wizard_id': wizard.id, 'product_id': self.labeled.id, 'quantity': 5})
        with self.assertRaises(UserError):
            wizard.action_confirm()


@tagged('post_install', '-at_install', 'ke_amazon_sync_matching')
class TestFbaClose(FbaCase):

    def test_validate_button_keeps_every_line(self):
        # Il caso di CAV/INT/00012: righe senza etichetta mai "stampate".
        picking = self._ship((self.labeled, 2), (self.own_brand, 3))
        self._line(picking, self.labeled).action_print_fnsku_label()
        self.assertTrue(picking.button_validate())
        self.assertEqual(picking.state, 'done')
        self.assertEqual(set(picking.move_ids.mapped('state')), {'done'})
        self.assertEqual(self._line(picking, self.own_brand).quantity, 3)
        self.assertEqual(self._on_hand(self.own_brand), 0)

    def test_prep_wizard_does_not_wait_for_unneeded_labels(self):
        picking = self._ship((self.own_brand, 3))
        self.assertEqual(picking.move_ids.x_amazon_label_status, 'Non serve')
        self.env['ke.amazon.fba.prep.wizard'].create({'picking_id': picking.id}).action_validate_picking()
        self.assertEqual(picking.state, 'done')

    def test_missing_labels_named_with_count(self):
        picking = self._ship((self.labeled, 3))
        with self.assertRaisesRegex(UserError, '3 su 3'):
            picking.button_validate()

    def test_quantity_raised_by_hand_ships_the_new_quantity(self):
        picking = self._ship((self.own_brand, 3))
        picking.move_ids.quantity = 5
        picking.button_validate()
        self.assertEqual(picking.move_ids.quantity, 5)
        self.assertEqual(picking.move_ids.product_uom_qty, 5)
        self.assertEqual(self._on_hand(self.own_brand), 0, 'i 2 in più sono entrati in giacenza, niente negativi')

    def test_quantity_raised_before_printing_counts_for_labels(self):
        picking = self._ship((self.labeled, 2))
        picking.move_ids.quantity = 4
        picking.move_ids.action_print_fnsku_label()
        self.assertEqual(picking.move_ids.x_amazon_labeled_qty, 4)
        picking.button_validate()
        self.assertEqual(picking.move_ids.quantity, 4)

    def test_demand_editable_and_followed_both_ways(self):
        picking = self._ship((self.own_brand, 5))
        move = picking.move_ids
        self.assertTrue(move.is_initial_demand_editable)
        with Form(picking) as form:
            with form.move_ids.edit(0) as line:
                line.product_uom_qty = 2
        self.assertEqual(move.quantity, 2, 'di nuovo riservata, non a zero')
        with Form(picking) as form:
            with form.move_ids.edit(0) as line:
                line.product_uom_qty = 8
        picking.button_validate()
        self.assertEqual(move.quantity, 8)
        self.assertFalse(move.is_initial_demand_editable)

    def test_quantity_lowered_by_hand_asks_instead_of_shipping_more(self):
        picking = self._ship((self.own_brand, 5))
        picking.move_ids.quantity = 3
        with self.assertRaisesRegex(UserError, 'prevista 5, quantità 3'):
            picking.button_validate()

    def test_other_transfers_validate_as_usual(self):
        self._add(self.own_brand, 2)
        picking = SyncEngine(self.env, None)._create_and_validate_internal_transfer(
            self.source_wh, self.stock, self.fba_wh.lot_stock_id, [(self.own_brand, 2)], 'ZZT', auto_validate=False)
        picking.button_validate()
        self.assertEqual(picking.state, 'done')


@tagged('post_install', '-at_install', 'ke_amazon_sync_matching')
class TestShelfPlan(FbaCase):

    def setUp(self):
        super().setUp()
        self.marketplace = self.env['ke.amazon.marketplace'].create({
            'name': 'ZZT IT S', 'code': 'ZZTITS', 'marketplace_id': 'ZZT_MKT_ITS', 'active': True,
            'fba_warehouse_id': self.fba_wh.id})
        self.plan = self.env['ke.amazon.inbound.plan'].create({
            'marketplace_id': self.marketplace.id, 'source_warehouse_id': self.source_wh.id,
            'source_name': 'ZZT', 'source_address_line1': 'Via Test 1', 'source_city': 'Roma',
            'source_postal_code': '00100', 'source_country_code': 'IT', 'source_phone': '0612345678'})
        self.plan.action_add_box()
        self.box = self.plan.box_ids

    @contextmanager
    def _with_client(self, client):
        with no_commit(self.env), patch.object(type(self.plan), '_build_client', lambda self: client):
            yield

    def _scan(self, product, qty):
        wizard = self.env['ke.amazon.inbound.box.scan.wizard'].create({
            'box_id': self.box.id, 'ean_scan': product.barcode, 'quantity': qty})
        self.assertEqual(wizard.action_scan()['res_id'], wizard.id, 'la finestra resta aperta')
        self.assertEqual(wizard.quantity, 1)

    def _fill(self):
        self._scan(self.labeled, 2)
        self._scan(self.own_brand, 3)
        self.box.write({'length_cm': 30, 'width_cm': 20, 'height_cm': 10, 'weight_kg': 2})
        self.box.action_close_box()

    def test_from_shelf_to_closed_transfer(self):
        self._fill()
        self.assertFalse(self.plan.picking_id)
        self.assertNotIn('Nuovo', self.plan.name)
        self.assertEqual(len(self.box.action_print_fnsku_labels()['context']['active_ids']), 2,
                         'solo il prodotto che richiede etichetta')
        client = FakeInboundClient()
        with self._with_client(client):
            self.plan.action_prepare_placement()
            picking = self.plan.picking_id
            self.assertEqual({i['msku']: i['quantity'] for i in client.last_items},
                             {'ZZT-SC-LBL+': 2, 'ZZT-SC-OWN+': 3})
            self.assertTrue(self.plan.from_shelf)
            self.assertEqual(picking.state, 'assigned', 'riservato, non ancora uscito')
            self.plan.action_confirm_placement_option()
            self.assertEqual(picking.state, 'assigned')
            self.plan.action_confirm_transportation_options()
        self.assertEqual(self.plan.state, 'labels_ready')
        self.assertEqual(picking.state, 'done')
        self.assertEqual(sorted(picking.move_ids.mapped('quantity')), [2, 3])
        self.assertEqual(self._on_hand(self.labeled), 0)

    def test_rejected_by_amazon_leaves_boxes_editable(self):
        self._fill()
        client = FakeInboundClient()
        client.fail_at = 'create_inbound_plan'
        with self._with_client(client):
            try:
                self.plan.action_prepare_placement()
                self.fail('UserError attesa')
            except UserError:
                pass
        self.assertEqual(self.plan.state, 'draft')
        self.assertFalse(self.plan.picking_id)
        self.box.action_reopen_box()
        self._scan(self.own_brand, 1)
        self.assertEqual(sum(self.box.line_ids.mapped('quantity')), 6)

    def test_cancel_releases_the_transfer(self):
        self._fill()
        with self._with_client(FakeInboundClient()):
            self.plan.action_prepare_placement()
            self.plan.action_cancel_plan()
        self.assertEqual(self.plan.picking_id.state, 'cancel')
        self.assertEqual(self._on_hand(self.own_brand), 3, 'la merce resta in magazzino')

    def test_product_without_fnsku_rejected(self):
        product = self._product('NOF', False)
        wizard = self.env['ke.amazon.inbound.box.scan.wizard'].create({
            'box_id': self.box.id, 'ean_scan': product.barcode})
        with self.assertRaisesRegex(UserError, 'FNSKU'):
            wizard.action_scan()

    def test_form_opens_without_transfer(self):
        with Form(self.env['ke.amazon.inbound.plan']) as form:
            form.marketplace_id = self.marketplace
            self.assertEqual(form.source_warehouse_id, self.source_wh)
        self.assertFalse(form.save().picking_id)
