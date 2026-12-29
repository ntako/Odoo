"""
Annunci sulla variante sbagliata (2026-12-10): lo SKU senza "+" è il codice di un'altra variante della
famiglia (TRA-034-82-650+ sulla variante 1500). Regola negli import (annuncio e righe ordine) e wizard
che corregge i dati esistenti; i casi dubbi restano dove sono.
"""
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine


class _Client:
    def __init__(self, marketplace_id):
        self.marketplace_id = marketplace_id


@tagged('post_install', '-at_install')
class TestListingVariantFix(TransactionCase):

    def _family(self, codes):
        attr = self.env['product.attribute'].create({'name': 'ZZ Misura %s' % codes[0]})
        values = self.env['product.attribute.value'].create(
            [{'name': c, 'attribute_id': attr.id} for c in codes])
        tmpl = self.env['product.template'].create({
            'name': 'ZZ Famiglia %s' % codes[0], 'type': 'consu', 'is_storable': True,
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, values.ids)]})],
        })
        variants = {}
        for v in tmpl.product_variant_ids:
            code = v.product_template_attribute_value_ids.name
            v.default_code = code
            variants[code] = v
        return variants

    def setUp(self):
        super().setUp()
        self.mp = self.env.ref('ke_amazon_sync.amazon_marketplace_it')
        self.mp.active = True
        self.Listing = self.env['ke.amazon.listing']
        self.v = self._family(['ZZ-82-150', 'ZZ-82-650'])
        self.listing = self.Listing.create({
            'product_id': self.v['ZZ-82-150'].id, 'marketplace_id': self.mp.id, 'sku': 'ZZ-82-650+',
            'asin': 'B0ZZ000001'})
        partner = self.env['res.partner'].create({'name': 'ZZ'})
        self.order = self.env['sale.order'].create({
            'partner_id': partner.id, 'x_amazon_order_id': 'ZZ-1', 'x_amazon_marketplace_id': self.mp.id,
            'order_line': [(0, 0, {'product_id': self.v['ZZ-82-150'].id, 'name': 'MANTIS 6500 da Amazon',
                                   'price_unit': 40.98, 'product_uom_qty': 1, 'x_amazon_sku': 'ZZ-82-650+'})],
        })

    def test_rule(self):
        right = self.Listing._right_variant_for_sku
        self.assertEqual(right(self.v['ZZ-82-150'], 'ZZ-82-650+'), self.v['ZZ-82-650'])
        self.assertEqual(right(self.v['ZZ-82-150'], 'ZZ-82-150+'), self.v['ZZ-82-150'])
        self.assertEqual(right(self.v['ZZ-82-150'], 'ALTRO-1'), self.v['ZZ-82-150'], 'nessuna variante con quel codice')
        dup = self._family(['ZZ-DUP', 'ZZ-DUP.'])
        self.assertEqual(right(dup['ZZ-DUP.'], 'ZZ-DUP+'), dup['ZZ-DUP.'], 'codici quasi uguali: dubbio')
        cross = self._family(['ZZ-X-104', 'ZZ-X-105'])
        self.Listing.create({'product_id': cross['ZZ-X-104'].id, 'marketplace_id': self.mp.id, 'sku': 'ZZ-X-105'})
        self.assertEqual(right(cross['ZZ-X-105'], 'ZZ-X-104'), cross['ZZ-X-105'], 'incrociati: dubbio')

    def test_import_puts_listing_and_order_line_on_right_variant(self):
        engine = SyncEngine(self.env, _Client(self.mp.marketplace_id))
        self.listing.unlink()
        engine._upsert_listing(self.v['ZZ-82-150'], {'sku': 'ZZ-82-650+', 'asin': 'B0ZZ000001', 'status': 'BUYABLE'})
        listing = self.Listing.search([('sku', '=', 'ZZ-82-650+')])
        self.assertEqual(listing.product_id, self.v['ZZ-82-650'])
        self.assertFalse(listing.manual_product)
        self.v['ZZ-82-150'].x_amazon_sku = 'ZZ-82-650+'   # SKU finito sulla variante sbagliata
        self.assertEqual(engine._find_amazon_product_variant('ZZ-82-650+', 'B0ZZ000001'), self.v['ZZ-82-650'])

    def test_manual_listing_not_moved_by_import(self):
        self.listing.write({'manual_product': True})
        engine = SyncEngine(self.env, _Client(self.mp.marketplace_id))
        engine._upsert_listing(self.v['ZZ-82-150'], {'sku': 'ZZ-82-650+', 'status': 'BUYABLE'})
        self.assertEqual(self.listing.product_id, self.v['ZZ-82-150'])

    def test_wizard_fixes_listing_and_order_lines(self):
        Wizard = self.env['ke.amazon.listing.variant.fix']
        wiz = Wizard.create({})
        line = wiz.line_ids.filtered(lambda l: l.listing_id == self.listing)
        self.assertEqual(line.target_id, self.v['ZZ-82-650'])
        self.assertEqual(line.order_line_count, 1)
        self.v['ZZ-82-150'].x_amazon_sku = 'ZZ-82-650+'
        wiz.action_apply()
        self.assertEqual(self.listing.product_id, self.v['ZZ-82-650'])
        self.assertFalse(self.listing.manual_product, 'regola, non scelta a mano')
        sol = self.order.order_line
        self.assertEqual(sol.product_id, self.v['ZZ-82-650'])
        self.assertEqual(sol.price_unit, 40.98, 'prezzo Amazon non ricalcolato')
        self.assertEqual(sol.name, 'MANTIS 6500 da Amazon')
        self.assertEqual(self.v['ZZ-82-650'].x_amazon_sku, 'ZZ-82-650+')
        self.assertFalse(self.v['ZZ-82-150'].x_amazon_sku)
        self.assertIn('Righe ordine corrette: <b>1</b>', str(wiz.result))
        self.assertFalse(Wizard.create({}).line_ids.filtered(lambda l: l.listing_id == self.listing),
                         'secondo giro: niente da correggere')

    def test_wizard_lists_doubtful(self):
        dup = self._family(['ZZ-DUP', 'ZZ-DUP.'])
        dl = self.Listing.create({'product_id': dup['ZZ-DUP.'].id, 'marketplace_id': self.mp.id, 'sku': 'ZZ-DUP+'})
        wiz = self.env['ke.amazon.listing.variant.fix'].create({})
        self.assertIn(dl, wiz.doubtful_ids.listing_id)
        self.assertNotIn(dl, wiz.line_ids.listing_id)
        wiz.action_apply()
        self.assertEqual(dl.product_id, dup['ZZ-DUP.'])

    # 2026-12-29: variante giusta in un'altra famiglia (LNF-NM99990008+ su LNF-2990010), annunci abbinati a
    # mano rispettati anche dalle righe ordine, scheda "SKU di un altro codice".

    def _single(self, code):
        return self.env['product.template'].create({
            'name': 'ZZ %s' % code, 'default_code': code, 'type': 'consu', 'is_storable': True,
        }).product_variant_id

    def test_rule_other_family(self):
        right = self.Listing._right_variant_for_sku
        wrong, cap = self._single('ZZ-2990010'), self._single('ZZ-NM9999')
        self.assertEqual(right(wrong, 'ZZ-NM9999+'), cap)
        # La variante attuale ha annunci col proprio codice: due SKU sulla stessa pagina, resta dov'è.
        greys, shakespeare = self._single('ZZ-1326000'), self._single('ZZ-1600406')
        self.Listing.create({'product_id': greys.id, 'marketplace_id': self.mp.id, 'sku': 'ZZ-1326000+'})
        self.assertEqual(right(greys, 'ZZ-1600406+'), greys)
        # Due prodotti attivi con lo stesso codice: nessuna scelta.
        self._single('ZZ-DOPPIO').product_tmpl_id.copy({'default_code': 'ZZ-DOPPIO'})
        self.assertEqual(right(wrong, 'ZZ-DOPPIO'), wrong)
        # Un prodotto archiviato non conta.
        old = self._single('ZZ-ARCH')
        old.active = False
        self.assertEqual(right(wrong, 'ZZ-ARCH+'), wrong)

    def test_order_line_other_family_and_manual(self):
        engine = SyncEngine(self.env, _Client(self.mp.marketplace_id))
        wrong, cap = self._single('ZZ-2990010'), self._single('ZZ-NM9999')
        wrong.x_amazon_sku = 'ZZ-NM9999+'   # SKU rimasto sulla variante sbagliata dopo la riorganizzazione
        self.assertEqual(engine._find_amazon_product_variant('ZZ-NM9999+', ''), cap)
        engine._upsert_listing(wrong, {'sku': 'ZZ-NM9999+', 'status': 'BUYABLE'})
        self.assertEqual(self.Listing.search([('sku', '=', 'ZZ-NM9999+')]).product_id, cap)
        # Annuncio abbinato a mano: anche le righe ordine vanno lì.
        self.listing.write({'manual_product': True})
        self.assertEqual(engine._find_amazon_product_variant('ZZ-82-650+', 'B0ZZ000001'), self.v['ZZ-82-150'])

    def test_wizard_other_family_and_check(self):
        wrong, cap = self._single('ZZ-2990010'), self._single('ZZ-NM9999')
        moved = self.Listing.create({'product_id': wrong.id, 'marketplace_id': self.mp.id, 'sku': 'ZZ-NM9999+'})
        greys, shakespeare = self._single('ZZ-1326000'), self._single('ZZ-1600406')
        self.Listing.create({'product_id': greys.id, 'marketplace_id': self.mp.id, 'sku': 'ZZ-1326000+'})
        same_page = self.Listing.create({'product_id': greys.id, 'marketplace_id': self.mp.id, 'sku': 'ZZ-1600406+'})
        spider = self._single('ZZPF-1450398')
        typo = self.Listing.create({'product_id': spider.id, 'marketplace_id': self.mp.id, 'sku': 'ZZPF-1450396'})
        svs = self._single('ZZSV54874')
        prefix = self.Listing.create({'product_id': svs.id, 'marketplace_id': self.mp.id, 'sku': 'ZZSAV-54874'})
        dot = self._single('ZZ-1532034.')
        near = self.Listing.create({'product_id': dot.id, 'marketplace_id': self.mp.id, 'sku': 'ZZ-1532034+'})

        wiz = self.env['ke.amazon.listing.variant.fix'].create({})
        line = wiz.line_ids.filtered(lambda l: l.listing_id == moved)
        self.assertEqual(line.target_id, cap)
        self.assertTrue(line.other_family)
        self.assertIn(same_page, wiz.doubtful_ids.listing_id)
        self.assertEqual(wiz.doubtful_ids.filtered(lambda l: l.listing_id == same_page).target_id, shakespeare)
        self.assertEqual({l.listing_id: l.difference for l in wiz.check_ids},
                         {typo: 'code', prefix: 'prefix'}, 'il punto finale è un doppione, non un altro codice')
        self.assertNotIn(near, (wiz.line_ids | wiz.doubtful_ids | wiz.check_ids).listing_id)
        self.assertEqual(wiz.check_ids[0].listing_id, typo, '"Altro codice" prima')
        self.assertEqual(wiz.check_ids[0].marketplaces, self.mp.code)

        wrong.x_amazon_sku = 'ZZ-NM9999+'
        wiz.action_apply()
        self.assertEqual(moved.product_id, cap)
        self.assertEqual(cap.x_amazon_sku, 'ZZ-NM9999+')
        self.assertFalse(wrong.x_amazon_sku)
        self.assertEqual(same_page.product_id, greys, 'i dubbi restano dove sono')
        self.assertEqual(typo.product_id, spider)
