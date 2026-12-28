import csv
import io
from unittest.mock import patch

from odoo.tests import Form, TransactionCase, tagged

from odoo.addons.ke_inventory_import.models.enrich import do_enrich

HEADER = ['SAP', 'SAP Description', 'Master code', 'Master Description', 'Category', 'SubCategory', 'Product Type', 'Water Type', 'Color',
          'Gear Ratio', 'Bearing Count', 'Max Drag', 'Reel Handle Position', 'Advertised Diameter',
          'Break Strength', 'Advertised Length', 'EAN/UPC',
          'Each Dimension - Length', 'Each Dimension - Width', 'Each Dimension - Height',
          'Each Dimension - Unit of Dimension', 'Each Dimension - Gross Weight', 'Each Dimension - Unit of Weight',
          'UK\nCopy', 'UKBullets', 'IT\nCopy', 'IT\nBullets', 'DE\nCopy', 'DE\nBullets']


@tagged('post_install', '-at_install')
class TestSupplierCatalog(TransactionCase):
    """Arricchimento dal catalogo Pure Fishing col preset predefinito (2026-11-17)."""

    def setUp(self):
        super().setUp()
        for code in ('it_IT', 'de_DE', 'en_GB'):
            self.env['res.lang']._activate_lang(code)
        patcher = patch.object(self.env.cr, 'commit', lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        Preset = self.env['inventory.mapping.preset']
        Preset.search([('name', '=', 'Pure Fishing EMEA (arricchimento)')]).unlink()
        Preset._ke_create_purefishing_enrich_preset()   # con le lingue attivate qui sopra
        self.preset = Preset.search([('name', '=', 'Pure Fishing EMEA (arricchimento)')])
        self.reel = self.env['product.template'].create({'name': 'ZZF Mulinello', 'default_code': 'PFS-9636736+'})
        self.berkley = self.env['ke.product.brand'].find_or_create('Berkley')   # in una copia della produzione c'è già
        self.line = self.env['product.template'].create({'name': 'ZZF Treccia malata', 'barcode': '036282999998',
                                                        'ke_brand_id': self.berkley.id})
        self.rows = [
            {'SAP': '9636736', 'SAP Description': 'BEAST 200', 'Category': 'Reels',
             'SubCategory': 'Spinning Reels', 'Water Type': 'Freshwater', 'Color': 'Grey/Red',
             'Gear Ratio': '7.3:1', 'Bearing Count': '8', 'Max Drag': '25lb|11.3kg',
             'Reel Handle Position': 'Interchangeable', 'EAN/UPC': '020282038110',
             'Each Dimension - Length': ' 14.3 ', 'Each Dimension - Width': ' 16.4 ',
             'Each Dimension - Height': ' 9.3 ', 'Each Dimension - Unit of Dimension': 'CM',
             'Each Dimension - Gross Weight': ' 0.38 ', 'Each Dimension - Unit of Weight': 'KG',
             'UK\nCopy': 'No compromises.', 'UKBullets': '_8 bearings_Gear ratio 7.3:1',
             'IT\nCopy': 'Nessun compromesso.', 'IT\nBullets': '8 cuscinetti_Rapporto 7,3:1',
             'DE\nCopy': 'Keine Kompromisse.', 'DE\nBullets': '_8 Kugellager'},
            {'SAP': '9999999', 'Master Description': 'Sick Braid', 'Category': 'Line', 'SubCategory': 'Superline', 'Advertised Diameter': '0.16 mm',
             'Break Strength': '40lb|18.1kg', 'Advertised Length': '150m', 'EAN/UPC': '0036282999998'},
            {'SAP': '1111111', 'Category': 'Reels', 'EAN/UPC': '000000000017'},
        ]

    def _run(self, dry_run=False):
        out = io.StringIO()
        w = csv.DictWriter(out, fieldnames=HEADER, delimiter=';')
        w.writeheader()
        w.writerows(self.rows)
        job = self.env['inventory.import.job'].new({'preset_id': self.preset.id})
        job._onchange_preset_id()
        self.assertTrue(job.enrich_only)
        job = self.env['inventory.import.job'].create({
            'enrich_only': True, 'code_prefix': job.code_prefix, 'match_ean': job.match_ean,
            'delimiter': ';', 'dry_run': dry_run,
            'mapping_line_ids': [(0, 0, {'target': l.target, 'csv_column': l.csv_column, 'sequence': l.sequence,
                                         'spec_key_id': l.spec_key_id.id, 'lang_code': l.lang_code})
                                 for l in job.mapping_line_ids]})
        options = dict(delimiter=';', enrich_only=True, dry_run=dry_run, code_prefix='PFS-', match_ean=True,
                       spec_text_lang='en_GB', weight_unit='kg', volume_unit='cm',
                       enrich_mapping=[{'column': l.csv_column or '', 'target': l.target, 'default': '',
                                        'spec': l.spec_key_id.code or '', 'lang': l.lang_code or ''}
                                       for l in job.mapping_line_ids.sorted('sequence')])
        do_enrich(job, self.env, out.getvalue(), options, self.env.cr)
        return job.error_log

    def _specs(self, tmpl, lang='it_IT'):
        return {s.key_id.code: s.value for s in tmpl.with_context(lang=lang).ke_spec_ids}

    def test_dry_run_writes_nothing(self):
        result = self._run(dry_run=True)
        self.assertIn('abbinate a prodotti Odoo: 2', result)
        self.assertIn('non in Odoo: 1', result)
        self.assertFalse(self.reel.ke_spec_ids)
        self.assertFalse(self.reel.ke_supplier_ref)

    def test_texts_specs_dims_and_matching(self):
        self._run()
        reel = self.reel.with_context(lang='it_IT')
        self.assertEqual(reel.ke_supplier_ref, '9636736')
        self.assertEqual(reel.ke_supplier_category, 'Reels / Spinning Reels')
        self.assertEqual(reel.ke_supplier_copy, 'Nessun compromesso.')
        self.assertEqual(reel.ke_supplier_bullets, '8 cuscinetti\nRapporto 7,3:1')
        self.assertEqual(self.reel.with_context(lang='de_DE').ke_supplier_copy, 'Keine Kompromisse.')
        self.assertEqual(self.reel.with_context(lang='en_US').ke_supplier_copy, 'No compromises.')
        specs = self._specs(self.reel)
        self.assertEqual(specs['gear_ratio'], '7,3:1')
        self.assertEqual(specs['max_drag'], '11,3 kg', 'la parte metrica di "25lb|11.3kg"')
        self.assertEqual(specs['hand'], 'Ambidestro')
        self.assertEqual(specs['technique'], 'Spinning')
        self.assertEqual(specs['water'], 'Acqua dolce')
        self.assertEqual(self._specs(self.reel, 'en_GB')['color'], 'Grey/Red')
        self.assertEqual(self._specs(self.reel, 'de_DE')['gear_ratio'], '7,3:1')
        line = self._specs(self.line)
        self.assertEqual((line['diameter'], line['breaking_strength'], line['length'], line['line_type']),
                         ('0,16 mm', '18,1 kg', '150 m', 'Trecciato'), 'abbinato per EAN (zeri iniziali)')
        if 'product_length' in self.reel._fields:
            self.assertEqual(self.reel.product_length, 14.3)
        self.assertAlmostEqual(self.reel.weight, 0.38)

    def test_priority_manual_over_supplier_over_amazon(self):
        Key = self.env['ke.product.spec.key']
        ratio = Key._ensure('gear_ratio', {'it_IT': 'Rapporto di recupero'})
        drag = Key._ensure('max_drag', {'it_IT': 'Frizione massima'})
        self.reel._ke_set_specs({ratio: '6,2:1', drag: '9 kg'}, 'amazon', 'it_IT')
        self.env['ke.product.spec'].search([('product_tmpl_id', '=', self.reel.id), ('key_id', '=', drag.id)]) \
            .with_context(lang='it_IT').write({'value': '12 kg', 'source': 'manual'})
        self.reel.weight = 1.5
        self._run()
        specs = self._specs(self.reel)
        self.assertEqual(specs['gear_ratio'], '7,3:1', 'il fornitore prevale su Amazon')
        self.assertEqual(specs['max_drag'], '12 kg', 'il valore manuale resta')
        self.reel._ke_set_specs({ratio: '6,2:1'}, 'amazon', 'it_IT')
        self.assertEqual(self._specs(self.reel)['gear_ratio'], '7,3:1', 'Amazon non sovrascrive il fornitore')
        self.assertEqual(self.reel.weight, 1.5, 'peso già presente: non cambia')

    def test_website_uses_supplier_text_of_the_language(self):
        self.reel.with_context(lang='it_IT').description_sale = '<p>Testo Amazon</p>'
        self._run()
        texts = self.reel.with_context(lang='it_IT')._ke_web_proposal()
        self.assertIn('Nessun compromesso.', texts['ke_web_description'])
        self.assertIn('<li>8 cuscinetti</li>', texts['ke_web_description'])
        self.assertNotIn('Amazon', texts['ke_web_description'])
        de = self.reel._ke_web_texts_lang('de_DE', 'it_IT')
        self.assertIn('Keine Kompromisse.', de.get('description', ''))

    def test_site_name_from_supplier_name(self):
        """Nome sul sito: marca + nome commerciale + tipo nella lingua (formato B, 2026-11-17)."""
        self._run()
        self.assertEqual(self.line.ke_supplier_name, 'Sick Braid')
        self.assertEqual(self.line.with_context(lang='it_IT')._ke_web_texts()['name'],
                         'Berkley Sick Braid – Filo trecciato')
        self.assertEqual(self.line._ke_web_texts_lang('de_DE', 'it_IT').get('name'),
                         'Berkley Sick Braid – Geflochtene Schnur')
        self.line.with_context(lang='it_IT').ke_web_name = 'Nome scelto a mano'
        self.assertEqual(self.line.with_context(lang='it_IT')._ke_web_texts()['name'], 'Nome scelto a mano')

    def test_family_common_name(self):
        from odoo.addons.ke_inventory_import.models.enrich import _common_name
        self.assertEqual(_common_name(['Flex Pike Deadbait', 'Flex Zander', 'Flex Zander']), 'Flex')
        self.assertEqual(_common_name(['Sick Braid', 'Sick Braid']), 'Sick Braid')
        self.assertEqual(_common_name(['Gulp! Crabby', 'Pulse Goby', 'Pulse Goby']), 'Pulse Goby')

    def test_archived_products_are_left_alone(self):
        """Prodotti archiviati: non abbinati, non arricchiti, non riattivati (2026-11-17)."""
        self.line.active = False
        result = self._run()
        self.assertFalse(self.line.active)
        self.assertFalse(self.line.ke_supplier_name)
        self.assertFalse(self.line.with_context(active_test=False).ke_spec_ids)
        self.assertIn('abbinate a prodotti Odoo: 1', result)


    # --- Famiglia del fornitore sulla variante (2026-11-20) ---

    def test_family_on_variants_code_beats_ean(self):
        self.reel.barcode = '036282000002'
        other = self.env['product.template'].create({'name': 'ZZF Altro', 'barcode': '036282000001'})
        self.rows[0].update({'Master code': '1641516', 'Master Description': 'Beast\u2122 200 Low Profile Reel'})
        self.rows[1].update({'Master code': '1578680'})
        self.rows += [
            # stesso EAN del mulinello, ma il mulinello è abbinato per codice: resta della sua famiglia
            {'SAP': '4444444', 'Master code': '9000002', 'EAN/UPC': '036282000002'},
            # un EAN su due righe con famiglie diverse: ambiguo, non si scrive
            {'SAP': '2222222', 'Master code': '9000000', 'EAN/UPC': '036282000001'},
            {'SAP': '3333333', 'Master code': '9000001', 'EAN/UPC': '036282000001'},
        ]
        result = self._run()
        self.assertEqual(self.reel.product_variant_id.ke_supplier_family_ref, '1641516')
        self.assertEqual(self.reel.product_variant_id.ke_supplier_family_name, 'Beast\u2122 200 Low Profile Reel')
        self.assertEqual(self.line.product_variant_id.ke_supplier_family_ref, '1578680')
        self.assertFalse(other.product_variant_id.ke_supplier_family_ref)
        self.assertIn('Famiglie del fornitore: 2 famiglie per 2 varianti', result)
        self.assertIn('1 varianti con famiglie diverse', result)

    def test_existing_preset_gets_family_columns(self):
        self.preset.line_ids.filtered(lambda l: l.target.startswith('_supplier_family') or l.target == '_brand').unlink()
        self.env['inventory.mapping.preset']._ke_add_purefishing_family_lines()
        cols = {l.target: l.csv_column for l in self.preset.line_ids}
        self.assertEqual(cols.get('_brand'), 'Brand')
        self.assertEqual(cols.get('_supplier_family_ref'), 'Master code')
        self.assertEqual(cols.get('_supplier_family_name'), 'Master Description')
        size = self.preset.line_ids.filtered(lambda l: l.spec_key_id.code == 'size')
        self.assertIn('Reel Size', size.mapped('csv_column'))
        self.env['inventory.mapping.preset']._ke_add_purefishing_family_lines()
        self.assertEqual(len(self.preset.line_ids.filtered(lambda l: l.spec_key_id.code == 'size')), len(size),
                         'di nuovo: nessun doppione')

    def test_free_text_replaces_amazon_translations(self):
        """Colore del fornitore (solo inglese) sopra un colore Amazon tradotto male: uguale in ogni lingua."""
        key = self.env['ke.product.spec.key'].search([('code', '=', 'color')], limit=1)
        if not key:
            from odoo.addons.ke_product_catalog.spec_rules import SPEC_KEYS
            key = self.env['ke.product.spec.key']._ensure('color', SPEC_KEYS['color'][1], SPEC_KEYS['color'][0])
        self.reel._ke_set_specs({key: 'Limone posteriore'}, 'amazon', 'it_IT')
        self.reel._ke_set_specs({key: 'Lemon Back'}, 'amazon', 'en_US')
        self.rows[0]['Color'] = 'Lemon Back'
        self._run()
        self.assertEqual(self._specs(self.reel, 'it_IT')['color'], 'Lemon Back')
        self.assertEqual(self._specs(self.reel, 'de_DE')['color'], 'Lemon Back')

    def test_code_as_name_replaced_by_file_name(self):
        """Nome uguale al codice (2026-12-21): prende la descrizione del file; un nome vero non si tocca."""
        Tmpl = self.env['product.template']
        bare = Tmpl.create({'name': 'PFS-7770001', 'default_code': 'PFS-7770001', 'ke_supplier_name': 'PFS-7770001'})
        partial = Tmpl.create({'name': 'PFS-7770002', 'default_code': 'PFS-7770002'})
        partial.with_context(lang='it_IT').name = 'Nome scritto a mano'
        named = Tmpl.create({'name': 'Nome vero', 'default_code': 'PFS-7770003', 'ke_supplier_name': 'Nome vero'})
        no_text = Tmpl.create({'name': 'PFS-7770004', 'default_code': 'PFS-7770004'})
        master = Tmpl.create({'name': 'PFS-7770005', 'default_code': 'PFS-7770005', 'ke_supplier_name': 'PFS-7770005'})
        by_ean = Tmpl.create({'name': 'ZZF-1', 'default_code': 'ZZF-1', 'barcode': '0036282999981'})
        self.rows = [{'SAP': '7770001', 'SAP Description': 'BALL JIGHEAD 1/0  10G X3 pack'},
                     {'SAP': '7770002', 'SAP Description': 'SANDEEL V2'},
                     {'SAP': '7770003', 'SAP Description': 'ALTRO NOME'},
                     {'SAP': '7770004', 'SAP Description': '7770004'},
                     {'SAP': '7770005', 'SAP Description': 'SCB 200', 'Master Description': 'Beast Reel'},
                     {'SAP': '7770006', 'SAP Description': 'PER EAN', 'EAN/UPC': '0036282999981'}]
        name = lambda t, lang='en_US': t.with_context(lang=lang).name
        log = self._run(dry_run=True)
        self.assertIn('da rinominare con il nome del file: 4', log)
        self.assertEqual(name(bare), 'PFS-7770001', 'la verifica non scrive')
        log = self._run()
        self.assertIn('rinominati con il nome del file: 4', log)
        self.assertEqual(name(bare), 'BALL JIGHEAD 1/0 10G X3 pack')
        self.assertEqual(name(bare, 'it_IT'), 'BALL JIGHEAD 1/0 10G X3 pack')
        self.assertEqual(bare.ke_supplier_name, 'BALL JIGHEAD 1/0 10G X3 pack')
        self.assertEqual(name(partial), 'SANDEEL V2')
        self.assertEqual(name(partial, 'it_IT'), 'Nome scritto a mano')
        self.assertEqual((name(named), named.ke_supplier_name), ('Nome vero', 'Nome vero'))
        self.assertEqual(name(no_text), 'PFS-7770004')
        self.assertEqual(name(master), 'Beast Reel', 'il nome commerciale vale più della descrizione tecnica')
        self.assertEqual(name(by_ean), 'PER EAN', 'anche riconosciuto per EAN')
        self.assertNotIn('con il nome del file', self._run(), 'la seconda volta non c\'è più niente da fare')

    def test_old_preset_gets_name_column(self):
        """Preset creato prima della colonna del nome: la riceve all'aggiornamento, una volta sola."""
        self.preset.line_ids.filtered(lambda l: l.target == 'name').unlink()
        for _i in range(2):
            self.env['inventory.mapping.preset']._ke_add_purefishing_family_lines()
            self.assertEqual(self.preset.line_ids.filtered(lambda l: l.target == 'name').mapped('csv_column'),
                             ['SAP Description'])


@tagged('post_install', '-at_install')
class TestSpecZero(TransactionCase):
    """File Pure Fishing di novembre 2026 (2026-11-24): "0" vuol dire "nessun dato"."""

    def test_zero_is_no_value(self):
        from odoo.addons.ke_product_catalog.spec_rules import parse_spec
        for code in ('bearings', 'guides', 'hooks', 'gear_ratio', 'length'):
            for zero in ('0', '0.0', '0,00', ' 0 '):
                self.assertIsNone(parse_spec(code, [zero]), f'{code} {zero!r}')
        self.assertEqual(parse_spec('bearings', ['0', '8']), ('text_all', '8'), 'vale la colonna successiva')
        self.assertEqual(parse_spec('bearings', ['10']), ('text_all', '10'))


@tagged('post_install', '-at_install')
class TestEnrichPrices(TransactionCase):
    """Aggiornamento in blocco di prezzo di vendita e costo dall'arricchimento (2026-11-27)."""

    def setUp(self):
        super().setUp()
        patcher = patch.object(self.env.cr, 'commit', lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        Tmpl = self.env['product.template']
        self.priced = Tmpl.create({'name': 'ZZP Canna', 'default_code': 'ZZP-1', 'list_price': 50.0})
        self.unpriced = Tmpl.create({'name': 'ZZP Amo', 'default_code': 'ZZP-2', 'list_price': 0.0})
        attr = self.env['product.attribute'].create({'name': 'ZZP Misura', 'value_ids': [
            (0, 0, {'name': 'S'}), (0, 0, {'name': 'M'})]})
        self.family = Tmpl.create({'name': 'ZZP Guanto', 'list_price': 20.0, 'attribute_line_ids': [
            (0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})]})
        self.small, self.medium = self.family.product_variant_ids
        self.small.default_code, self.medium.default_code = 'ZZP-3', 'ZZP-4'
        self.priced.product_variant_id.standard_price = 9.0   # a mano: fonte "manuale"

    def _run(self, overwrite_price=False, overwrite_cost=False, dry_run=False):
        job = self.env['inventory.import.job'].create({'enrich_only': True, 'delimiter': ';', 'dry_run': dry_run})
        listino = 'Codice;Vendita;Costo\nZZP-1;59,90;12\nZZP-2;3,50;1\nZZP-3;24;\nZZP-4;0;\nZZP-9;10;5\n'
        do_enrich(job, self.env, listino, dict(
            delimiter=';', enrich_only=True, dry_run=dry_run, match_ean=False, spec_text_lang='en_GB',
            weight_unit='kg', volume_unit='cm', supplier_tag='ZZP',
            overwrite_list_price=overwrite_price, overwrite_cost=overwrite_cost,
            enrich_mapping=[{'column': c, 'target': t, 'default': '', 'spec': '', 'lang': ''} for c, t in (
                ('Codice', 'default_code'), ('Vendita', 'list_price'), ('Costo', 'standard_price'))]),
            self.env.cr)
        return job.error_log

    def test_without_overwrite_only_missing(self):
        log = self._run()
        self.assertEqual(self.priced.list_price, 50.0, 'prezzo già presente: resta')
        self.assertEqual(self.unpriced.list_price, 3.5, 'prezzo a 0: scritto')
        self.assertEqual(self.priced.product_variant_id.standard_price, 9.0, 'costo manuale: resta')
        self.assertEqual(self.unpriced.product_variant_id.standard_price, 1.0)
        self.assertIn('Prezzi di vendita scritti o cambiati (varianti): 1; 2 diversi dal file', log)
        self.assertIn('Costi scritti o cambiati (varianti): 1; 1 diversi dal file', log)

    def test_overwrite_prices_and_costs(self):
        log = self._run(overwrite_price=True, overwrite_cost=True)
        self.assertEqual(self.priced.list_price, 59.9)
        self.assertEqual(self.priced.product_variant_id.standard_price, 12.0, 'con la spunta anche il manuale')
        self.assertEqual(self.priced.product_variant_id.ke_cost_source, 'supplier')
        self.assertEqual((self.small.lst_price, self.small.ke_list_price), (24.0, 24.0), 'prezzo della variante')
        self.assertEqual(self.family.list_price, 20.0, 'la famiglia non cambia')
        self.assertEqual(self.medium.lst_price, 20.0, 'prezzo 0 nel file: niente')
        self.assertIn('Prezzi di vendita scritti o cambiati (varianti): 3', log)

    def test_dry_run_counts_without_writing(self):
        log = self._run(overwrite_price=True, dry_run=True)
        self.assertEqual((self.priced.list_price, self.unpriced.list_price, self.small.lst_price), (50.0, 0.0, 20.0))
        self.assertIn('Prezzi di vendita da scrivere (varianti): 3', log)


@tagged('post_install', '-at_install')
class TestEnrichVendorPricelist(TransactionCase):
    """Listino del fornitore dall'arricchimento: riga di listino e costo dalla stessa colonna (2026-11-27)."""

    def setUp(self):
        super().setUp()
        patcher = patch.object(self.env.cr, 'commit', lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.vendor = self.env['res.partner'].create({'name': 'ZZV Fornitore', 'is_company': True,
                                                      'supplier_rank': 1})
        Tmpl = self.env['product.template']
        self.new = Tmpl.create({'name': 'ZZV Nuovo', 'default_code': 'ZZV-1'}).product_variant_id
        self.listed = Tmpl.create({'name': 'ZZV A listino', 'default_code': 'ZZV-2'}).product_variant_id
        self.manual = Tmpl.create({'name': 'ZZV Costo a mano', 'default_code': 'ZZV-3'}).product_variant_id
        self.manual.standard_price = 4.0    # dal magazzino o a mano: fonte "manuale"
        Seller = self.env['product.supplierinfo']
        self.base = Seller.create({'partner_id': self.vendor.id, 'product_tmpl_id': self.listed.product_tmpl_id.id,
                                   'product_id': self.listed.id, 'price': 7.0, 'product_code': 'VECCHIO'})
        self.promo = Seller.create({'partner_id': self.vendor.id, 'product_tmpl_id': self.listed.product_tmpl_id.id,
                                    'product_id': self.listed.id, 'price': 5.0, 'date_start': '2026-12-01',
                                    'date_end': '2026-12-31'})

    def _run(self, text, prefix='ZZV-', dry_run=False, overwrite_cost=False):
        job = self.env['inventory.import.job'].create({'enrich_only': True, 'delimiter': ';', 'dry_run': dry_run})
        do_enrich(job, self.env, text, dict(
            delimiter=';', enrich_only=True, dry_run=dry_run, match_ean=False, spec_text_lang='en_GB',
            weight_unit='kg', volume_unit='cm', code_prefix=prefix, vendor_id=self.vendor.id,
            overwrite_cost=overwrite_cost,
            enrich_mapping=[{'column': c, 'target': t, 'default': '', 'spec': '', 'lang': ''}
                            for c, t in (('Codice', 'default_code'), ('Netto', 'standard_price'))]), self.env.cr)
        return job.error_log

    def _sellers(self, variant):
        return self.env['product.supplierinfo'].search([('partner_id', '=', self.vendor.id),
                                                        ('product_id', '=', variant.id)], order='id')

    def test_code_of_other_listing_kept(self):
        """Stesso articolo in due listini (2026-12-22): il codice del primo resta, il secondo usa la sua riga in Acquisto."""
        self.new.write({'ke_supplier_code': 'A100', 'ke_supplier_tag': 'OTH-'})       # dal listino di un altro fornitore
        self.listed.write({'ke_supplier_code': 'B200', 'ke_supplier_tag': 'OTH-'})
        self.manual.ke_supplier_code = '3'                                           # a mano, uguale al file
        text = 'Codice;Netto\n1;10,50\nVECCHIO;8\n3;6\n'
        dry = self._run(text, dry_run=True)
        self.assertIn("codice di un altro listino, lasciato com'era: 2 (es. ZZV-1 (OTH- A100), ZZV-2 (OTH- B200))", dry)
        log = self._run(text)
        self.assertIn("codice di un altro listino, lasciato com'era: 2", log)
        self.assertEqual((self.new.ke_supplier_code, self.new.ke_supplier_tag), ('A100', 'OTH-'))
        self.assertEqual((self.listed.ke_supplier_code, self.listed.ke_supplier_tag), ('B200', 'OTH-'))
        self.assertEqual((self.manual.ke_supplier_code, self.manual.ke_supplier_tag), ('3', 'ZZV-'))
        self.assertEqual(self._sellers(self.new).product_code, '1', 'il codice di questo fornitore va in Acquisto')
        self.assertEqual(self.base.price, 8.0, '"VECCHIO" ritrovato dalla riga in Acquisto, senza prefisso né EAN')
        self.assertEqual(self.promo.price, 5.0)

    def test_creates_updates_and_keeps_promotions(self):
        log = self._run('Codice;Netto\n1;10,50\n1;10,50\n2;8\n3;6\n')
        new = self._sellers(self.new)
        self.assertEqual(len(new), 1, 'stessa variante due volte nel file: una riga')
        self.assertEqual((new.price, new.product_code, new.product_tmpl_id), (10.5, '1', self.new.product_tmpl_id))
        self.assertEqual((self.base.price, self.base.product_code), (8.0, '2'), 'riga base aggiornata')
        self.assertEqual(self.promo.price, 5.0, 'promozione con date: non toccata')
        self.assertEqual(self.new.standard_price, 10.5, 'costo mancante: dal listino')
        self.assertEqual(self.manual.standard_price, 4.0, 'costo manuale: resta')
        self.assertEqual(self._sellers(self.manual).price, 6.0, 'il listino si aggiorna comunque')
        self.assertIn('Listino fornitore ZZV Fornitore: righe create 2, aggiornate 1', log)
        again = self._run('Codice;Netto\n1;10,50\n')
        self.assertIn('righe create 0, aggiornate 0', again)
        self.assertEqual(len(self._sellers(self.new)), 1)

    def test_odoo_codes_in_file_do_not_become_supplier_codes(self):
        self._run('Codice;Netto\nZZV-2;9\n', prefix='')
        self.assertEqual((self.base.price, self.base.product_code), (9.0, 'VECCHIO'))

    def test_dry_run_counts_without_writing(self):
        log = self._run('Codice;Netto\n1;10,50\n2;8\n', dry_run=True)
        self.assertIn('righe da creare 1, da aggiornare 1', log)
        self.assertFalse(self._sellers(self.new))
        self.assertEqual(self.base.price, 7.0)

    def test_ean_of_an_article_matched_by_code_is_skipped(self):
        """Listino Fonderia (2026-11-27): "AMZPALLI12-25" (non in Odoo) ha l'EAN di "AMZ30.2-50"."""
        self.listed.barcode = '2000000000017'
        alone = self.env['product.template'].create({'name': 'ZZV solo EAN', 'barcode': '2000000000024'}).product_variant_id
        job = self.env['inventory.import.job'].create({'enrich_only': True, 'delimiter': ';', 'dry_run': False})
        do_enrich(job, self.env, 'Codice;EAN;Netto\n2;2000000000017;3,224\n99;2000000000017;91,875\n98;2000000000024;5\n',
                  dict(delimiter=';', enrich_only=True, dry_run=False, match_ean=True, spec_text_lang='en_GB',
                       weight_unit='kg', volume_unit='cm', code_prefix='ZZV-', vendor_id=self.vendor.id,
                       enrich_mapping=[{'column': c, 'target': t, 'default': '', 'spec': '', 'lang': ''} for c, t in (
                           ('Codice', 'default_code'), ('EAN', 'barcode'), ('Netto', 'standard_price'))]), self.env.cr)
        self.assertEqual((self.base.price, self.base.product_code), (3.224, '2'), 'vale la riga del suo codice')
        self.assertEqual(self._sellers(alone).price, 5.0, 'per EAN, se nessuna riga lo prende per codice: sì')
        self.assertIn('EAN di un articolo che un\'altra riga del file riconosce per codice, saltate: 1 (es. 99 → ZZV-2)',
                      job.error_log)

    def _run_gross(self, text, dry_run=False):
        job = self.env['inventory.import.job'].create({'enrich_only': True, 'delimiter': ';', 'dry_run': dry_run})
        do_enrich(job, self.env, text, dict(
            delimiter=';', enrich_only=True, dry_run=dry_run, match_ean=False, spec_text_lang='en_GB',
            weight_unit='kg', volume_unit='cm', code_prefix='ZZV-', vendor_id=self.vendor.id,
            supplier_discount='30+10', discount_rules='TR-080: 43\nTR-090 = 50+30',
            enrich_mapping=[{'column': c, 'target': t, 'default': '', 'spec': '', 'lang': ''} for c, t in (
                ('Codice', 'default_code'), ('Prezzo', 'standard_price'), ('Descrizione', '_pack_qty'),
                ('Gruppo', '_discount_group'))]), self.env.cr)
        return job.error_log

    def test_gross_price_list_pack_and_discounts(self):
        """Listino lordo (2026-11-27): prezzo ÷ pezzi della confezione nella riga, sconto nella riga, costo netto."""
        from odoo.addons.ke_inventory_import.models.enrich import _discount
        self.assertEqual(_discount('50+10'), 55.0)
        self.assertEqual(_discount(''), 0.0)
        from odoo.addons.ke_inventory_import.models.enrich import _pack
        line = [{'column': 'UM', 'target': '_pack_qty', 'default': '', 'spec': '', 'lang': ''}]
        self.assertEqual([_pack({'UM': um}, line) for um in ('CF4', 'C10', 'PZ', 'CP', '6', '')], [4, 10, 1, 1, 6, 1])
        descs = ('HISASHI HOOK 3282 * 10bx15pz * 08', 'MAX PLUS LINE * PHANTOM 10b/150mt * 0,50',
                 'SF XPS SURF TAPER LINE SC*6bx250mt*0,20/0,50', 'PROSURF MINI-TRAVE IMPACT*SMALL*3pcsx10b',
                 'mt.1000/2b*0,40', 'MUL.JADE-LINE RD 1BB C/FILO M.10', 'VIGOR CARP 1B.B. 2BOB', 'AIRTEK * 30/L * 10pcs',
                 'GENIUS * P/ROUBA SIMPLE 2pcs', 'METHOD M/20gr*2pcsX5bl')
        self.assertEqual([_pack({'UM': d}, line) for d in descs], [10, 10, 6, 10, 2, 1, 1, 10, 1, 5])
        # Sigle per esteso (2026-12-21): blister, bobine, confezioni; "2BOB" di un mulinello no.
        descs = ('TREBLE HOOKS*RED*10bl.*5hx#2/0', 'AERO SP. LD METHOD MOULD*S*10bl', 'MAZZ. CEFALO 1 N.5 AMI 10bl*5hx#02',
                 'S-FORCE SINKING mt. 300*5 bob*0,20', 'DIAM.RACE-PRO mt1000*6bob/012', 'TRIUMPH LINE 0,12* 10 bob',
                 'XPS POLE POTS SET*2pzx10conf', 'K-KARP DT POWER BRAID*500yds/5*30lb/0.24',
                 'K-KARP DT POWER BRAID*1500yds/1*30lb/0.24', 'CG * XPOWER BRAIDED *80lbs/300yds*6',
                 'R. AREA GAME HOOK * 10130BL * 10bx15pz * 06', 'DYNA-TEX FUSION*110yds/10b*0.20/15lb', 'KIT 3 pz CARP 46T')
        self.assertEqual([_pack({'UM': d}, line) for d in descs], [10, 10, 10, 5, 6, 10, 10, 5, 1, 6, 10, 10, 1])
        text = ('Codice;Prezzo;Descrizione;Gruppo\n'
                '1;50;HISASHI HOOK 10026 * 04*0.26/200FC*10b/10pcs;TR-080\n'
                '2;65,40;SF XPS SURF CAST. mt. 300/6b * 0,18;TR-090\n'
                '3;20;Canna;TR-050\n')
        log = self._run_gross(text)
        new, listed = self._sellers(self.new), self.base
        self.assertEqual((new.price, new.discount), (5.0, 43.0), 'ami: 50 € ÷ 10 bustine, sconto del gruppo')
        self.assertAlmostEqual(self.new.standard_price, 2.85, places=2)
        self.assertEqual((listed.price, listed.discount), (10.9, 65.0), 'fili: 65,40 ÷ 6 bobine, 50+30')
        self.assertAlmostEqual(self.listed.standard_price, 3.815, places=2)
        manual = self._sellers(self.manual)
        self.assertEqual((manual.price, manual.discount), (20.0, 37.0), 'senza gruppo: sconto del fornitore 30+10')
        self.assertEqual(self.manual.standard_price, 4.0, 'costo manuale: resta')
        self.assertIn('2 righe divise per i pezzi della confezione; sconto del fornitore 37%, sconto del gruppo su 2 '
                      'righe (2 gruppi)', log)
        again = self._run_gross(text, dry_run=True)
        self.assertIn('righe da creare 0, da aggiornare 0', again)
        self.assertIn('Costi da scrivere (varianti): 0', again)

    def test_packagings_from_price_list(self):
        """Confezioni dal listino (2026-12-21): imballo sul prodotto, prezzo di una confezione = prezzo del file."""
        text = ('Codice;Prezzo;Descrizione;Gruppo\n'
                '1;23;T-FORCE COMP. STRONG mt 25*10 bob*0,08;TR-090\n3;20;Canna;TR-050\n')
        self.assertIn('Confezioni da aggiungere ai prodotti: 1; EAN di confezione da registrare: 0',
                      self._run_gross(text, dry_run=True))
        self.assertFalse(self.new.uom_ids)
        self.assertIn('Confezioni aggiunte ai prodotti: 1', self._run_gross(text))
        pack = self.new.uom_ids
        self.assertEqual((pack.name, pack.relative_factor, pack.relative_uom_id), ('Confezione da 10', 10, self.new.uom_id))
        self.assertFalse(self.manual.uom_ids, 'canna: nessuna confezione')
        self.env.user.group_ids |= self.env.ref('uom.group_uom')
        order = self.env['purchase.order'].create({'partner_id': self.vendor.id})
        with Form(order) as form, form.order_line.new() as line:
            line.product_id = self.new
            line.product_uom_id = pack
            self.assertEqual((line.price_unit, line.discount), (23.0, 65.0), 'come nel listino e in fattura')
        self.assertNotIn('Confezioni', self._run_gross(text), 'seconda volta: niente da fare')

    def _run_packs(self, text, dry_run=False):
        job = self.env['inventory.import.job'].create({'enrich_only': True, 'delimiter': ';', 'dry_run': dry_run})
        preset = self.env['inventory.mapping.preset'].search([('name', '=', 'Pure Fishing EMEA (confezioni)')])
        do_enrich(job, self.env, text, dict(
            delimiter=';', enrich_only=True, dry_run=dry_run, match_ean=True, spec_text_lang='en_GB',
            weight_unit='kg', volume_unit='cm', code_prefix='ZZV-',
            enrich_mapping=[{'column': l.csv_column, 'target': l.target, 'default': '', 'spec': '', 'lang': ''}
                            for l in preset.line_ids]), self.env.cr)
        return job.error_log

    def test_pack_eans(self):
        """EAN della confezione da una colonna: mai quello del pezzo, di un altro articolo, o di una "da 1"."""
        self.new.barcode = '028632022740'
        self.manual.barcode = '8000000000019'
        cost = self.new.standard_price
        text = ('SAP;EAN/UPC;Case Quantity;UPC for Case Pack\n'
                '1;028632022740;6;30028632022741\n2;;5;8000000000019\n3;8000000000019;1;18000000000016\n')
        dry = self._run_packs(text, dry_run=True)
        self.assertIn('Confezioni da aggiungere ai prodotti: 2; EAN di confezione da registrare: 1', dry)
        self.assertFalse(self.new.product_uom_ids)
        log = self._run_packs(text)
        self.assertIn('EAN di confezione già usati da un altro articolo, non registrati: 1 (es. 8000000000019 (ZZV-2))', log)
        link = self.new.product_uom_ids
        self.assertEqual((link.barcode, link.uom_id.relative_factor), ('30028632022741', 6))
        self.assertFalse(self.manual.product_uom_ids | self.listed.product_uom_ids)
        self.assertFalse(self.manual.uom_ids)
        self.assertEqual(self.new.standard_price, cost, 'solo confezioni: i costi non cambiano')
        again = self._run_packs(text)
        self.assertIn('ai prodotti: 0; EAN di confezione registrati: 0', again)
        self.assertEqual(self.new.product_uom_ids, link)

    def test_case_and_carton(self):
        """Pure Fishing (2026-12-22): scatola e cartone nella stessa riga, ognuno con i suoi pezzi."""
        self.new.barcode = '028632022740'
        text = ('SAP;EAN/UPC;Trade Pack Qty;Case Quantity;UPC for Case Pack;Carton Quantity;UPC for Carton\n'
                '1;028632022740;3;6;30028632022741;144;20028632022744\n')
        log = self._run_packs(text)
        self.assertIn('Confezioni aggiunte ai prodotti: 2; EAN di confezione registrati: 2', log)
        self.assertEqual({(l.barcode, l.uom_id.relative_factor) for l in self.new.product_uom_ids},
                         {('30028632022741', 6), ('20028632022744', 144)}, '"Trade Pack Qty" non conta')
        self.assertEqual(sorted(self.new.uom_ids.mapped('relative_factor')), [6, 144])

    def test_pack_ean_other_qty(self):
        """EAN già registrato con un'altra quantità: si lascia, si segnala, e niente confezione "da N" senza EAN."""
        self.new.barcode = '028632022740'
        five = self.env['uom.uom'].create({'name': 'Confezione da 5', 'relative_factor': 5,
                                           'relative_uom_id': self.new.uom_id.id})
        self.new.product_tmpl_id.uom_ids = five
        link = self.env['product.uom'].create({'product_id': self.new.id, 'uom_id': five.id,
                                               'barcode': '30028632022741'})
        text = 'SAP;EAN/UPC;Case Quantity;UPC for Case Pack\n1;028632022740;10;30028632022741\n'
        log = self._run_packs(text, dry_run=True)
        self.assertIn('già registrati con un\'altra quantità, lasciati com\'erano: 1 (es. 30028632022741 (ZZV-1: da 5, '
                      'nel file da 10))', log)
        self._run_packs(text)
        self.assertEqual((self.new.product_uom_ids, link.uom_id, self.new.uom_ids), (link, five, five))

    def test_pack_preset_upgrade(self):
        """Il preset del 2026-12-21 ("Trade Pack Qty") si aggiorna; uno cambiato a mano no."""
        Preset = self.env['inventory.mapping.preset']
        preset = Preset.search([('name', '=', 'Pure Fishing EMEA (confezioni)')])
        old = Preset._PF_PACK_FIELDS_OLD
        preset.line_ids = [(5, 0, 0)] + [(0, 0, {'csv_column': c, 'target': g, 'sequence': i}) for i, (c, g) in
                                         enumerate(old, 1)]
        Preset._ke_create_purefishing_pack_preset()
        self.assertEqual([(l.csv_column, l.target) for l in preset.line_ids.sorted('sequence')],
                         Preset._PF_PACK_FIELDS)
        preset.line_ids[-1].unlink()
        changed = [(l.csv_column, l.target) for l in preset.line_ids]
        Preset._ke_create_purefishing_pack_preset()
        self.assertEqual([(l.csv_column, l.target) for l in preset.line_ids], changed)

    def test_tubertini_packs(self):
        """Tubertini (2026-12-28): "Confezione Q.ty" = pezzi della scatola, con lo stesso EAN del pezzo; codice "…XX"."""
        Preset = self.env['inventory.mapping.preset']
        preset = Preset.search([('name', '=', 'Tubertini (confezioni)')])
        self.assertEqual([(l.csv_column, l.target) for l in preset.line_ids.sorted('sequence')], Preset._TUB_PACK_FIELDS)
        self.assertFalse(preset.brand_name, 'la marca non si tocca')
        catalog = Preset.search([('name', '=', 'Tubertini (catalogo)')])
        self.assertIn(('Confezione Q.ty', '_pack_content'), [(l.csv_column, l.target) for l in catalog.line_ids])

        self.new.barcode = '8053831480369'
        cost, name = self.new.standard_price, self.new.name
        job = self.env['inventory.import.job'].create({'enrich_only': True, 'delimiter': ';'})
        text = ('Codice;Descrizione;Barcode EAN13;Confezione Q.ty\n'
                '1XX;Galleggiante;8053831480369;10\n2;Canna;;1\n3;Strano;;-1\n')
        do_enrich(job, self.env, text, dict(
            delimiter=';', enrich_only=True, dry_run=False, match_ean=True, code_prefix='ZZV-', code_suffix='XX',
            enrich_mapping=[{'column': l.csv_column, 'target': l.target, 'default': '', 'spec': '', 'lang': ''}
                            for l in preset.line_ids]), self.env.cr)
        pack = self.new.uom_ids
        self.assertEqual((pack.name, pack.relative_factor), ('Confezione da 10', 10))
        self.assertFalse(self.new.product_uom_ids, 'stesso EAN del pezzo: nessun EAN di confezione')
        self.assertFalse(self.listed.uom_ids | self.manual.uom_ids, 'da 1 o -1: nessuna confezione')
        self.assertEqual((self.new.standard_price, self.new.name), (cost, name), 'solo confezioni')
        self.assertIn('Confezioni aggiunte ai prodotti: 1', job.error_log)

    def test_symbol_codes_are_skipped(self):
        """Fotolistino C4 (2026-11-27): "-" al posto del codice non abbina un articolo "ZZV--"."""
        dash = self.env['product.template'].create({'name': 'ZZV trattino', 'default_code': 'ZZV--'}).product_variant_id
        log = self._run('Codice;Netto\n-;324\n-;290\n1;10\n')
        self.assertFalse(self._sellers(dash))
        self.assertEqual(dash.standard_price, 0.0)
        self.assertIn('abbinate a prodotti Odoo: 1', log)
        self.assertIn('Righe con un codice senza lettere né cifre (es. "-"), saltate: 2', log)

    def test_repeated_code_counted_once_and_conflicts_reported(self):
        text = 'Codice;Netto\n1;131,25\n2;8\n1;118\n'
        check = self._run(text, dry_run=True)
        self.assertIn('righe da creare 1, da aggiornare 1', check)
        self.assertIn('Costi da scrivere (varianti): 2', check)
        self.assertIn('Stesso articolo su più righe con prezzi diversi: 1, vale l\'ultima riga (es. ZZV-1 131.25 e 118)',
                      check)
        log = self._run(text)
        self.assertIn('righe create 1, aggiornate 1', log)
        self.assertEqual((self._sellers(self.new).price, self.new.standard_price), (118.0, 118.0))
        again = self._run(text, dry_run=True)
        self.assertIn('Costi da scrivere (varianti): 0', again, 'già importato: la riga a 131,25 non conta')
        self.assertIn('righe da creare 0, da aggiornare 0', again)
        self.assertIn('Stesso articolo su più righe con prezzi diversi: 1', again, 'l\'avviso resta')


@tagged('post_install', '-at_install')
class TestCostFromPurchases(TransactionCase):
    """Costo medio dagli acquisti (2026-11-27): fonte "Acquisti" e listini che non rivalutano il magazzino."""

    def setUp(self):
        super().setUp()
        if 'cost_method' not in self.env['product.product']._fields:
            self.skipTest('senza stock_account')
        patcher = patch.object(self.env.cr, 'commit', lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.vendor = self.env['res.partner'].create({'name': 'ZZA Fornitore', 'is_company': True, 'supplier_rank': 1})
        self.avco = self.env['product.category'].create({'name': 'ZZA Costo medio', 'property_cost_method': 'average'})
        Tmpl = self.env['product.template']
        mk = lambda code: Tmpl.create({'name': code, 'default_code': code, 'is_storable': True,
                                       'categ_id': self.avco.id}).product_variant_id
        self.stocked, self.empty, self.bought = mk('ZZA-1'), mk('ZZA-2'), mk('ZZA-3')
        stock = self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1).lot_stock_id
        self.env['stock.quant']._update_available_quantity(self.stocked, stock, 5)
        self.stocked.with_context(ke_cost_source='supplier').standard_price = 9.0

    def _run(self, text, overwrite_cost=False):
        job = self.env['inventory.import.job'].create({'enrich_only': True, 'delimiter': ';', 'dry_run': False})
        do_enrich(job, self.env, text, dict(
            delimiter=';', enrich_only=True, dry_run=False, match_ean=False, spec_text_lang='en_GB',
            weight_unit='kg', volume_unit='cm', code_prefix='ZZA-', vendor_id=self.vendor.id,
            overwrite_cost=overwrite_cost,
            enrich_mapping=[{'column': c, 'target': t, 'default': '', 'spec': '', 'lang': ''}
                            for c, t in (('Codice', 'default_code'), ('Netto', 'standard_price'))]), self.env.cr)
        return job.error_log

    def test_odoo_average_cost_is_purchase_source(self):
        self.bought.with_context(disable_auto_revaluation=True).standard_price = 7.5   # come dopo un ricevimento
        self.assertEqual(self.bought.ke_cost_source, 'purchase')
        self.empty.standard_price = 3.0
        self.empty.with_context(disable_auto_revaluation=True).standard_price = 3.0   # rettifica: costo uguale
        self.assertEqual(self.empty.ke_cost_source, 'manual', 'costo non cambiato: la fonte resta')

    def test_price_list_never_revalues_average_cost_stock(self):
        self.bought.with_context(disable_auto_revaluation=True).standard_price = 7.5
        log = self._run('Codice;Netto\n1;12\n2;4\n3;8\n', overwrite_cost=True)
        self.assertEqual(self.stocked.standard_price, 9.0, 'giacenza a costo medio: nemmeno con la spunta')
        self.assertEqual(self.empty.standard_price, 4.0, 'senza giacenza e senza costo: stima dal listino')
        self.assertEqual(self.bought.standard_price, 8.0, 'senza giacenza: la spunta "Sovrascrivi" vale ancora')
        self.assertIn('1 con giacenza a costo medio lasciati com\'erano', log)
        sellers = self.env['product.supplierinfo'].search([('partner_id', '=', self.vendor.id)])
        self.assertEqual(sorted(sellers.mapped('price')), [4.0, 8.0, 12.0], 'il listino del fornitore sì, sempre')

    def test_price_list_keeps_purchase_cost(self):
        self.bought.with_context(disable_auto_revaluation=True).standard_price = 7.5
        self._run('Codice;Netto\n3;8\n')
        self.assertEqual((self.bought.standard_price, self.bought.ke_cost_source), (7.5, 'purchase'))

    def _receive(self, product, qty, price):
        """Ricevimento dal fornitore: con un ordine d'acquisto se c'è purchase_stock, se no un movimento semplice."""
        if 'purchase.order' in self.env and 'purchase_line_id' in self.env['stock.move']._fields:
            po = self.env['purchase.order'].create({'partner_id': self.vendor.id, 'order_line': [
                (0, 0, {'product_id': product.id, 'product_qty': qty, 'price_unit': price / 0.8, 'discount': 20.0})]})
            po.button_confirm()
            picking = po.picking_ids
        else:
            wh = self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1)
            picking = self.env['stock.picking'].create({
                'picking_type_id': wh.in_type_id.id, 'location_id': self.env.ref('stock.stock_location_suppliers').id,
                'location_dest_id': wh.lot_stock_id.id, 'move_ids': [(0, 0, {
                    'product_id': product.id, 'product_uom_qty': qty, 'price_unit': price,
                    'location_id': self.env.ref('stock.stock_location_suppliers').id,
                    'location_dest_id': wh.lot_stock_id.id})]})
            picking.action_confirm()
        picking.move_ids.quantity = qty
        picking.button_validate()

    def test_first_purchase_values_zero_cost_stock(self):
        """5 pz a costo 0 + 10 ricevuti a 8 € (10 € sconto 20%): costo 8, non 5,33."""
        self.stocked.with_context(ke_cost_source='manual').standard_price = 0.0
        self._receive(self.stocked, 10, 8.0)
        self.assertEqual(self.stocked.qty_available, 15)
        self.assertAlmostEqual(self.stocked.standard_price, 8.0, places=2)
        self.assertEqual(self.stocked.ke_cost_source, 'purchase')

    def test_average_unchanged_when_cost_known(self):
        """Costo già presente: la regola non interviene, è la media normale (5 a 9 € + 10 a 8 € = 8,33)."""
        self._receive(self.stocked, 10, 8.0)
        self.assertAlmostEqual(self.stocked.standard_price, (5 * 9.0 + 10 * 8.0) / 15, places=2)

    def test_landed_cost_after_first_purchase_valuation(self):
        """Costo 0 → primo acquisto a 8 € → trasporto 30 € sui 10 ricevuti: (5×8 + 80 + 30) / 15 = 10."""
        if 'stock.landed.cost' not in self.env or 'purchase_line_id' not in self.env['stock.move']._fields:
            self.skipTest('senza stock_landed_costs e purchase_stock')
        # Come in produzione: giacenza da una rettifica d'inventario e costo 0, tutti e due di giorni prima.
        from datetime import timedelta
        from odoo import fields
        past = fields.Datetime.now() - timedelta(days=2)
        product = self.env['product.template'].create({
            'name': 'ZZA-4', 'default_code': 'ZZA-4', 'is_storable': True, 'categ_id': self.avco.id}).product_variant_id
        product.with_context(valuation_date=past).standard_price = 0.0
        stock = self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1).lot_stock_id
        self.env['stock.quant'].with_context(inventory_mode=True).create({
            'product_id': product.id, 'location_id': stock.id, 'inventory_quantity': 5}).action_apply_inventory()
        moves = self.env['stock.move'].search([('product_id', '=', product.id)])
        moves.write({'date': past})
        moves.move_line_ids.write({'date': past})
        self.stocked = product
        self._receive(self.stocked, 10, 8.0)
        picking = self.env['stock.picking'].search([('product_id', '=', self.stocked.id),
                                                    ('picking_type_code', '=', 'incoming')], order='id desc', limit=1)
        service = self.env['product.product'].create({'name': 'ZZA Trasporto', 'type': 'service',
                                                      'landed_cost_ok': True})
        landed = self.env['stock.landed.cost'].create({'picking_ids': [(6, 0, picking.ids)], 'cost_lines': [(0, 0, {
            'product_id': service.id, 'name': 'Trasporto', 'price_unit': 30.0, 'split_method': 'equal'})]})
        landed.compute_landed_cost()
        landed.button_validate()
        self.assertAlmostEqual(self.stocked.standard_price, 10.0, places=2)


@tagged('post_install', '-at_install')
class TestRowFamiliesHeader(TransactionCase):
    """C4 (2026-12-01): la riga di intestazione è la famiglia anche se la riga ha un suo valore nella colonna."""

    def test_header_wins(self):
        from odoo.addons.ke_inventory_import.models.catalog_create import RowFamilies
        lines = {'_supplier_family_name': [{'column': 'MODELLO'}]}
        fam = RowFamilies(lambda t: lines.get(t, []), {}, lambda row, l: row.get(l['column'], ''))
        self.assertIsNone(fam.of({'MODELLO': 'PINNE UP'}, ''))
        self.assertEqual(fam.of({'MODELLO': 'SOFT'}, '0PC4UPS36C'), ('N:pinne up', 'PINNE UP'))
        self.assertEqual(fam.of({'MODELLO': ''}, '0PC4UPS38C'), ('N:pinne up', 'PINNE UP'))
        self.assertEqual(fam.of({'MODELLO': '5 mm'}, '0WC4X5'), ('N:pinne up', 'PINNE UP'))
        self.assertEqual(fam.of({'MODELLO': 'nero'}, '0X1'), ('N:pinne up', 'PINNE UP'))
        self.assertIsNone(fam.of({'MODELLO': 'SLEEVES'}, ''))
        self.assertEqual(fam.of({'MODELLO': 'Portachiavi Apneista carbonio'}, '0ACC000001'),
                         ('N:portachiavi apneista carbonio', 'Portachiavi Apneista carbonio'),
                         'sotto un\'intestazione generica un nome vero resta la famiglia della riga')
        fresh = RowFamilies(lambda t: lines.get(t, []), {}, lambda row, l: row.get(l['column'], ''))
        self.assertEqual(fresh.of({'MODELLO': 'Mistral'}, '0SNC4MIS'), ('N:mistral', 'Mistral'),
                         'senza intestazione vale la riga')


@tagged('post_install', '-at_install')
class TestFamilyCodeLine(TransactionCase):
    """Famiglie dal nome divise per linea di codice (2026-12-01): stesso nome E stessa linea."""

    def test_line_splits_name_families(self):
        from odoo.addons.ke_inventory_import.models.catalog_create import RowFamilies, line_names
        lines = {'name': [{'column': 'D'}]}
        fam = RowFamilies(lambda t: lines.get(t, []), {'family_from_name': True,
                                                       'family_code_regex': r'^(\d{3}-\d{2})-'},
                          lambda row, l: row.get(l['column'], ''))
        a = fam.of({'D': 'AKURA.20 Bx15ami 7000*2/0'}, '025-05-008')
        b = fam.of({'D': 'AKURA.20 B.x15ami 7000*01'}, '025-05-010')
        c = fam.of({'D': 'AKURA.20 B.x15ami 6001*02'}, '025-10-020')
        self.assertEqual(a[0], b[0])
        self.assertNotEqual(a[0], c[0], 'stesso nome, linea diversa: famiglie diverse')
        d = fam.of({'D': 'PULSE * SPIN MASTER * 2102'}, '125-40-010')
        e = fam.of({'D': 'PULSE LAKE SENSE * 4008L'}, '125-40-020')
        self.assertNotEqual(d[0], e[0], 'nomi diversi nella stessa linea restano divisi')
        names = line_names(fam.line_items)
        self.assertEqual(names[a[0]], 'AKURA.20 Bx15ami 7000')
        self.assertEqual(names[c[0]], 'AKURA.20 B.x15ami 6001')


@tagged('post_install', '-at_install')
class TestC4ColorsAndGarments(TransactionCase):
    """C4 (2026-12-01): colori dello stesso modello in un padre, giacca e pantalone separati."""

    def test_color_and_garment(self):
        from odoo.addons.ke_inventory_import.models.catalog_create import RowFamilies, split_color
        self.assertEqual(split_color('MELTEMI BLU FLUOcon reggi cinghiolo'), ('MELTEMI con reggi cinghiolo', 'BLU FLUO'))
        self.assertEqual(split_color('Maschera SKYLINE arancio antifog'), ('Maschera SKYLINE antifog', 'arancio'))
        self.assertEqual(split_color('Portachiavi Apneista carbonio'), ('Portachiavi Apneista carbonio', ''))
        lines = {'_supplier_family_name': [{'column': 'M'}], 'name': [{'column': 'D'}]}
        fam = RowFamilies(lambda t: lines.get(t, []), {}, lambda row, l: row.get(l['column'], ''))
        fam.of({'M': 'RESPIRATORI'}, '')
        self.assertEqual(fam.of({'M': 'MELTEMI BIANCO con reggi cinghiolo'}, 'X1')[1], 'MELTEMI con reggi cinghiolo')
        self.assertEqual(fam.color, 'BIANCO')
        fam.of({'M': 'MUTA VERTICAL UP UOMO'}, '')
        self.assertEqual(fam.of({'M': '3 mm', 'D': 'Muta VERTICAL UP 3mm HW pant. uomo - tg.1'}, 'X2')[1],
                         'MUTA VERTICAL UP UOMO - Pantalone')
        self.assertEqual(fam.of({'M': '3 mm', 'D': 'Muta VERTICAL UP 3mm giacca uomo - tg.1'}, 'X3')[1],
                         'MUTA VERTICAL UP UOMO - Giacca')
