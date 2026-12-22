"""Scheda "Sito web" (2026-11-11): proposta dei testi dai dati del prodotto, solo nei campi vuoti."""
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ke_product_catalog.models.product_website import short_name, slugify


@tagged('post_install', '-at_install')
class TestProductWebsite(TransactionCase):

    def _product(self, **vals):
        brand = self.env['ke.product.brand'].create({'name': 'ZZT DAM'})
        return self.env['product.template'].create(dict({
            'name': 'ZZT DAM Quick 1, Mulinello da pesca, Mulinelli da spinning, il mulinello definitivo',
            'ke_brand_id': brand.id,
            'description_sale': 'Mulinello leggero con corpo in grafite e frizione anteriore precisa.'
                                '<ul><li>Bobina in alluminio</li><li>5 cuscinetti</li><li>Rapporto 5.2:1</li>'
                                '<li>Peso 250 g</li></ul>',
        }, **vals))

    def _propose(self, tmpl):
        """Anteprima e salvataggio di tutte le righe proposte."""
        action = tmpl.action_ke_web_propose()
        if action.get('res_model') == 'ke.web.propose.wizard':
            self.env['ke.web.propose.wizard'].browse(action['res_id']).action_apply()
        return action

    def test_preview_saves_only_checked_lines(self):
        """Proponi testi sito (2026-12-22): niente si scrive finché non si salva; solo le righe spuntate, corrette."""
        tmpl = self._product()
        action = tmpl.action_ke_web_propose()
        self.assertFalse(tmpl.ke_web_name, 'anteprima: ancora niente salvato')
        wizard = self.env['ke.web.propose.wizard'].browse(action['res_id'])
        lines = {line.field_name: line for line in wizard.line_ids}
        self.assertEqual(lines['ke_web_name'].new_value, 'ZZT DAM Quick 1')
        self.assertIn('Bobina in alluminio', lines['ke_web_short_description'].new_preview)
        lines['ke_web_name'].new_value = 'ZZT DAM Quick Uno'
        lines['ke_web_meta_title'].apply = False
        wizard.action_apply()
        self.assertEqual(tmpl.ke_web_name, 'ZZT DAM Quick Uno')
        self.assertFalse(tmpl.ke_web_meta_title, 'riga senza spunta: non salvata')
        self.assertIn('<li>Bobina in alluminio</li>', str(tmpl.ke_web_short_description))
        self.assertEqual(tmpl.action_ke_web_propose()['res_model'], 'ke.web.propose.wizard', 'resta il titolo su Google')

    def test_description_only_from_the_language_own_text(self):
        """Lingua col solo nome tradotto: niente descrizioni dal ripiego di Odoo, che può essere un'altra lingua."""
        self.env['res.lang']._activate_lang('de_DE')
        tmpl = self._product()
        tmpl.with_context(lang='de_DE').name = 'ZZT DAM Quick 1, Angelrolle'
        wizard = self.env['ke.web.propose.wizard'].browse(tmpl.action_ke_web_propose()['res_id'])
        de = set(wizard.line_ids.filtered(lambda line: line.lang == 'de_DE').mapped('field_name'))
        self.assertEqual(de, {'ke_web_name', 'ke_web_meta_title', 'ke_web_slug'})

    def test_helpers(self):
        self.assertEqual(short_name('DAM Quick 1, Mulinello da pesca, Mulinelli da spinning'), 'DAM Quick 1')
        self.assertEqual(short_name('Savage Gear Micro Jig – esca da mare 3 cm'), 'Savage Gear Micro Jig')
        self.assertEqual(short_name('DAM - Mulinello'), 'DAM - Mulinello', 'taglio troppo corto: titolo intero')
        self.assertEqual(slugify('Mulinello Più Leggero 3000 FD!'), 'mulinello-piu-leggero-3000-fd')

    def test_propose_fills_empty_fields(self):
        tmpl = self._product()
        self._propose(tmpl)
        self.assertEqual(tmpl.ke_web_name, 'ZZT DAM Quick 1')
        self.assertEqual(tmpl.ke_web_slug, 'zzt-dam-quick-1')
        self.assertEqual(tmpl.ke_web_meta_title, 'ZZT DAM Quick 1', 'marca già nel nome')
        self.assertTrue(tmpl.ke_web_meta_description.startswith('Mulinello leggero'))
        self.assertLessEqual(tmpl.ke_web_meta_description_len, 160)
        self.assertIn('<li>Bobina in alluminio</li>', str(tmpl.ke_web_short_description))
        self.assertNotIn('Peso 250 g', str(tmpl.ke_web_short_description), 'solo i primi 3 punti')
        self.assertIn('Peso 250 g', str(tmpl.ke_web_description))

    def test_short_description_counter(self):
        """Contatore della descrizione breve (2026-12-22): solo testo, come lo conta PrestaShop."""
        tmpl = self._product(ke_web_short_description='<p>Mulinello</p>\n<ul><li>5 cuscinetti</li></ul>')
        self.assertEqual(tmpl.ke_web_short_description_len, len('Mulinello5 cuscinetti'))

    def test_propose_keeps_manual_texts_and_adds_brand(self):
        tmpl = self._product(name='ZZT Quick 1, Mulinello', ke_web_meta_description='Scritta a mano')
        self._propose(tmpl)
        self.assertEqual(tmpl.ke_web_meta_title, 'ZZT Quick 1 | ZZT DAM')
        self.assertEqual(tmpl.ke_web_meta_description, 'Scritta a mano')
        tmpl.ke_web_name = 'Nome mio'
        self._propose(tmpl)
        self.assertEqual(tmpl.ke_web_name, 'Nome mio')

    def test_bullets_joined_with_dots_and_export_texts(self):
        tmpl = self._product(description_sale='Treccia liscia.<ul><li>• Sottile • Alta resistenza al nodo • 8 filamenti</li></ul>')
        texts = tmpl._ke_web_texts()
        self.assertIn('<li>Sottile</li><li>Alta resistenza al nodo</li><li>8 filamenti</li>', texts['description'])
        self.assertEqual(texts['name'], tmpl.name, 'senza "Nome sul sito" il nome resta quello del prodotto')
        self.assertEqual(texts['slug'], 'zzt-dam-quick-1')
        self.assertFalse(tmpl.ke_web_description, 'la proposta per l\'export non viene salvata')

    def test_propose_per_language(self):
        for code in ('es_ES', 'fr_FR'):
            self.env['res.lang']._activate_lang(code)
        tmpl = self._product()
        tmpl.with_context(lang='es_ES').write({
            'name': 'ZZT DAM Quick 1, Carrete de pesca giratorio',
            'description_sale': 'Carrete ligero con cuerpo de grafito.<ul><li>Bobina de aluminio</li></ul>'})
        self._propose(tmpl.with_context(lang=self.env.lang))
        es = tmpl.with_context(lang='es_ES')
        self.assertTrue(es.ke_web_meta_description.startswith('Carrete ligero'), 'testo spagnolo dalla descrizione spagnola')
        self.assertIn('Bobina de aluminio', str(es.ke_web_short_description))
        raw = tmpl._ke_raw(['ke_web_meta_description'])['ke_web_meta_description']
        self.assertNotIn('fr_FR', raw, 'francese senza testi propri: nessuna copia')
        # una copia della lingua principale conta come vuota e viene rifatta
        primary = tmpl._ke_web_langs()[0]
        es.ke_web_meta_description = tmpl.with_context(lang=primary).ke_web_meta_description
        self._propose(tmpl)
        self.assertTrue(es.ke_web_meta_description.startswith('Carrete ligero'))
        es.ke_web_meta_description = 'Scritta a mano'
        self._propose(tmpl)
        self.assertEqual(es.ke_web_meta_description, 'Scritta a mano')

