"""Import ordini di un periodo solo su alcuni marketplace (wizard, 2026-12-31). Nessuna chiamata Amazon."""
from datetime import date
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from .common import no_commit


@tagged('post_install', '-at_install')
class TestOrderImportMarketplaces(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Log = self.env['ke.amazon.sync.log']
        self.params = self.env['ir.config_parameter'].sudo()
        self.params.set_param('ke_amazon_sync.orders_import_state', 'idle')
        Mp = self.env['ke.amazon.marketplace']
        self.nl, self.be, self.it = Mp.create([
            {'name': 'ZZ NL', 'code': 'ZNL', 'marketplace_id': 'ZZ_NL', 'active': True},
            {'name': 'ZZ BE', 'code': 'ZBE', 'marketplace_id': 'ZZ_BE', 'active': True},
            {'name': 'ZZ IT', 'code': 'ZIT', 'marketplace_id': 'ZZ_IT', 'active': True},
        ])
        self.off = Mp.create({'name': 'ZZ spento', 'code': 'ZOF', 'marketplace_id': 'ZZ_OFF', 'active': False})

    def _queue(self):
        return {int(i) for i in self.params.get_param('ke_amazon_sync.orders_import_marketplace_queue').split(',')}

    def _run(self, **vals):
        wiz = self.env['ke.amazon.order.import.wizard'].create(dict(
            mode='range', date_from=date(2026, 1, 1), date_to=date(2026, 1, 31), **vals))
        with no_commit(self.env), patch.object(type(self.Log), '_start_thread') as start:
            wiz.action_import()
        start.assert_called_once()
        return self.Log.search([('sync_type', '=', 'import_orders')], order='id desc', limit=1)

    def test_only_chosen_marketplaces(self):
        log = self._run(marketplace_ids=[(6, 0, [self.nl.id, self.be.id])])
        self.assertEqual(self._queue(), {self.nl.id, self.be.id}, 'solo i marketplace scelti in coda')
        self.assertTrue('ZNL' in log.name and 'ZBE' in log.name and 'ZIT' not in log.name)
        self.assertIn('su 2 marketplace:', log.log_lines)

    def test_empty_means_all_active(self):
        self._run()
        queue = self._queue()
        self.assertTrue({self.nl.id, self.be.id, self.it.id} <= queue)
        self.assertNotIn(self.off.id, queue, 'mai i marketplace spenti')

    def test_inactive_choice_is_ignored(self):
        log = self._run(marketplace_ids=[(6, 0, [self.nl.id, self.off.id])])
        self.assertEqual(self._queue(), {self.nl.id})
        self.assertIn('su 1 marketplace: ZNL', log.log_lines)

    def test_incremental_reads_all(self):
        with no_commit(self.env), self.assertRaises(UserError):
            self.Log._prepare_import_orders('zz', incremental=True, marketplace_ids=[self.nl.id])
        wiz = self.env['ke.amazon.order.import.wizard'].create({
            'mode': 'new', 'marketplace_ids': [(6, 0, [self.nl.id])]})
        with no_commit(self.env), patch.object(type(self.Log), '_start_thread'):
            wiz.action_import()
        self.assertIn(self.it.id, self._queue(), '"nuovi e aggiornati" ignora la scelta e legge tutti')


@tagged('post_install', '-at_install')
class TestOrderReportTotal(TransactionCase):
    """Totale dell'avanzamento: solo gli ordini del report dei marketplace in coda (2026-12-31)."""

    def setUp(self):
        super().setUp()
        Mp = self.env['ke.amazon.marketplace'].with_context(active_test=False)
        self.nl = Mp._for_api_id('A1805IZSGTT6HS') or Mp.create(
            {'name': 'Amazon.nl', 'code': 'NL', 'marketplace_id': 'A1805IZSGTT6HS'})
        self.ie = Mp._for_api_id('A28R8C7NBKEWEA') or Mp.create(
            {'name': 'Amazon.ie', 'code': 'IE', 'marketplace_id': 'A28R8C7NBKEWEA'})
        self.items = {
            '1': [{'sales-channel': 'Amazon.it'}, {'sales-channel': 'Amazon.it'}],
            '2': [{'sales-channel': 'Amazon.nl'}],
            '3': [{'sales-channel': 'Amazon.nl'}, {'sales-channel': 'Amazon.nl'}],
            '4': [{'sales-channel': 'Amazon.ie'}],
            '5': [{'sales-channel': 'Non-Amazon'}],
        }
        self.Log = self.env['ke.amazon.sync.log']

    def test_counts_only_chosen(self):
        self.assertEqual(self.Log._orders_report_total(self.items, self.nl), 2)
        self.assertEqual(self.Log._orders_report_total(self.items, self.nl | self.ie), 3)

    def test_unknown_marketplace_means_no_total(self):
        odd = self.env['ke.amazon.marketplace'].create({'name': 'ZZ', 'code': 'ZZ', 'marketplace_id': 'ZZ_X'})
        self.assertEqual(self.Log._orders_report_total(self.items, self.nl | odd), 0)

    def test_report_without_column_means_no_total(self):
        self.assertEqual(self.Log._orders_report_total({'1': [{'sku': 'A'}]}, self.nl), 0)

    def test_pending_not_counted(self):
        items = {
            '1': [{'sales-channel': 'Amazon.nl', 'order-status': 'Pending'}],
            '2': [{'sales-channel': 'Amazon.nl', 'order-status': 'Shipped'}],
            '3': [{'sales-channel': 'Amazon.nl', 'order-status': 'Cancelled'}],
        }
        self.assertEqual(self.Log._orders_report_total(items, self.nl), 2, 'Pending escluso, annullati contati')
