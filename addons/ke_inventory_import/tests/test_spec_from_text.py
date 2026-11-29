"""Arricchimento: specifiche dalla descrizione dove le colonne sono vuote (2026-11-28, 3D Needle Jig)."""
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.ke_inventory_import.models.enrich import do_enrich


@tagged('post_install', '-at_install')
class TestSpecFromText(TransactionCase):

    def setUp(self):
        super().setUp()
        patcher = patch.object(self.env.cr, 'commit', lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        Tmpl = self.env['product.template']
        self.full = Tmpl.create({'name': 'ZZN jig 15', 'default_code': 'ZZN-73219'}).product_variant_id
        self.taught = Tmpl.create({'name': 'ZZN jig 9 pfgd', 'default_code': 'ZZN-73241'}).product_variant_id
        self.unknown = Tmpl.create({'name': 'ZZN jig 9 pbs', 'default_code': 'ZZN-73243'}).product_variant_id
        self.other = Tmpl.create({'name': 'ZZN jig 15 pfgd', 'default_code': 'ZZN-73201'}).product_variant_id

    def _run(self, mapping, dry_run=False, color_codes=''):
        text = ('SAP;SAP Description;Color;Bait Length (cm);Bait Weight - Grams\n'
                '73219;3D NEEDLE JIG 15CM 40G S FULL GLOW;Full Glow;15 cm;40 g\n'
                '73201;3D NEEDLE JIG 15CM 40G S PFGD PHP;Pink Flash Glow Dots Photo Print;15 cm;40 g\n'
                '73241;3D NEEDLE JIG 9CM 20G S PFGD PHP;;;\n'
                '73243;3D NEEDLE JIG 9CM 20G S PBS;;;\n')
        job = self.env['inventory.import.job'].create({'enrich_only': True, 'delimiter': ';', 'dry_run': dry_run})
        do_enrich(job, self.env, text, dict(
            delimiter=';', enrich_only=True, dry_run=dry_run, match_ean=False, spec_text_lang='en_GB',
            weight_unit='kg', volume_unit='cm', code_prefix='ZZN-', color_codes=color_codes,
            enrich_mapping=[{'column': c, 'target': t, 'default': '', 'spec': s, 'lang': ''} for c, t, s in mapping]),
            self.env.cr)
        return job.error_log

    def _specs(self, variant):
        specs = self.env['ke.product.spec'].search([('product_tmpl_id', '=', variant.product_tmpl_id.id)])
        return {s.key_id.code: s.with_context(lang='en_US').value for s in specs}

    MAPPING = [('SAP', 'default_code', ''), ('Color', '_spec', 'color'), ('Bait Length (cm)', '_spec', 'length'),
               ('Bait Weight - Grams', '_spec', 'weight'), ('SAP Description', '_spec_text', '')]

    def test_missing_specs_from_description_and_color_codes(self):
        log = self._run(self.MAPPING)
        self.assertEqual(self._specs(self.full), {'color': 'Full Glow', 'length': '15 cm', 'weight': '40 g'},
                         'colonne piene: valgono loro')
        self.assertEqual(self._specs(self.taught),
                         {'color': 'Pink Flash Glow Dots Photo Print', 'length': '9 cm', 'weight': '20 g'},
                         'misure dalla descrizione, colore dalla sigla spiegata da un\'altra riga')
        self.assertEqual(self._specs(self.unknown), {'length': '9 cm', 'weight': '20 g'}, '"S PBS": nessun colore')
        self.assertIn('Specifiche dalla descrizione (dove le colonne erano vuote): ', log)
        self.assertIn('"S PBS" 1', log)

    def test_color_codes_dictionary(self):
        log = self._run(self.MAPPING, color_codes='Sigle dei colori\nPBS = Pink Belly Sardine\n')
        self.assertEqual(self._specs(self.unknown)['color'], 'Pink Belly Sardine', 'sigla dal dizionario del preset')
        self.assertNotIn('"S PBS"', log, 'sigla spiegata: non più fra quelle da spiegare')

    def test_only_the_chosen_spec_and_dry_run(self):
        mapping = self.MAPPING[:-1] + [('SAP Description', '_spec_text', 'length')]
        log = self._run(mapping, dry_run=True)
        self.assertFalse(self._specs(self.taught), 'solo verifica: niente scritto')
        self.assertIn('Lunghezza 2', log)
        self._run(mapping)
        self.assertEqual(self._specs(self.taught), {'length': '9 cm'}, 'solo la specifica scelta sulla colonna')

    def test_presets_get_the_description_line(self):
        Preset = self.env['inventory.mapping.preset']
        Preset._ke_create_supplier_presets()
        trabucco = Preset.search([('name', '=', 'Trabucco (catalogo)')], limit=1)
        trabucco.line_ids.filtered(lambda l: l.target == '_spec_text').unlink()
        Preset._ke_add_spec_text_lines()
        self.assertEqual(trabucco.line_ids.filtered(lambda l: l.target == '_spec_text').csv_column,
                         'Descrizione Articolo')

    def test_purefishing_preset_gets_the_color_codes(self):
        Preset = self.env['inventory.mapping.preset']
        Preset._ke_create_purefishing_enrich_preset()
        pf = Preset.search([('name', '=', Preset._PUREFISHING_ENRICH['name'])], limit=1)
        pf.color_codes = False
        Preset._ke_add_spec_text_lines()
        self.assertIn('MAC AYU = Mackerel Ayu', pf.color_codes)
        pf.color_codes = 'MAC AYU = Mackerel Ayu\nPBS = Pink Belly Sardine'
        Preset._ke_add_spec_text_lines()
        self.assertIn('PBS', pf.color_codes, 'dizionario già scritto: non si tocca')
