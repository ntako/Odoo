from types import SimpleNamespace
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

from ..services.sync_engine import SyncEngine


@tagged('post_install', '-at_install')
class TestDetectMarketplaces(TransactionCase):
    """"Rileva ora" segnala, ma non riaccende un marketplace spento dall'utente."""

    def setUp(self):
        super().setUp()
        self.Marketplace = self.env['ke.amazon.marketplace'].with_context(active_test=False)
        self.Marketplace.search([]).write({'active': False})
        self.on, self.off = self.Marketplace.create([
            {'name': 'ZZ Acceso', 'code': 'ZA', 'marketplace_id': 'ZZON'},
            {'name': 'ZZ Spento', 'code': 'ZS', 'marketplace_id': 'ZZOFF'},
        ])
        self.log = self.env['ke.amazon.sync.log'].create({
            'name': 'ZZ rileva', 'sync_type': 'detect_marketplaces', 'state': 'running'})

    def _detect(self, *marketplace_ids):
        client = SimpleNamespace(get_marketplace_participations=lambda: [
            {'name': f'ZZ {i}', 'code': i[-2:], 'marketplace_id': i, 'is_participating': True}
            for i in marketplace_ids])
        with patch.object(self.env.cr, 'commit'):
            return SyncEngine(self.env, client).detect_active_marketplaces(self.log)

    def test_off_stays_off_and_is_reported(self):
        self.on.active = True
        activated, _created, not_confirmed = self._detect('ZZON', 'ZZOFF')
        self.assertEqual((activated, not_confirmed), ([], []))
        self.assertFalse(self.off.active)
        self.assertIn('SPENTO IN ODOO: ZZ Spento', self.log.log_lines)

    def test_unknown_is_added_off(self):
        self.on.active = True
        _activated, created, _not_confirmed = self._detect('ZZON', 'ZZNEW')
        self.assertEqual(created, ['EW'])
        new = self.Marketplace.search([('marketplace_id', '=', 'ZZNEW')])
        self.assertEqual(len(new), 1)
        self.assertFalse(new.active)
        self.assertIn('AGGIUNTO SPENTO', self.log.log_lines)

    def test_not_confirmed_stays_on(self):
        self.on.active = True
        self.assertEqual(self._detect('ZZOFF')[2], ['ZA'])
        self.assertTrue(self.on.active)

    def test_first_setup_activates_confirmed(self):
        activated = self._detect('ZZON', 'ZZOFF')[0]
        self.assertEqual(activated, ['ZA', 'ZS'])
        self.assertTrue(self.on.active and self.off.active)
