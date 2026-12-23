"""Attributi veri delle varianti (2026-11-27): un attributo per specifica, varianti mai ricreate."""
from odoo.tests import TransactionCase, tagged

from odoo.addons.ke_product_catalog.spec_rules import SPEC_KEYS


@tagged('post_install', '-at_install')
class TestFamilyAttributes(TransactionCase):

    def setUp(self):
        super().setUp()
        self.env['res.lang']._activate_lang('it_IT')
        Key = self.env['ke.product.spec.key']
        self.keys = {c: Key._ensure(c, SPEC_KEYS[c][1], SPEC_KEYS[c][0])
                     for c in ('length', 'rod_power', 'casting_weight')}
        attr = self.env['product.attribute'].create({'name': 'ZZA Variante composta', 'create_variant': 'always'})
        rows = (('2,10 m', '2.10 m', 'M', '10-30 g'), ('2,10 m', '2.10 m', 'MH', '20-50 g'),
                ('2,40 m', '2.40 m', 'M', '10-30 g'), ('2,40 m', '2.40 m', 'MH', '20-50 g'))
        values = self.env['product.attribute.value'].create(
            [{'attribute_id': attr.id, 'name': f'{r[0]} – {r[2]} – {r[3]}'} for r in rows])
        self.tmpl = self.env['product.template'].create({
            'name': 'ZZA Canna spinning', 'type': 'consu',
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, values.ids)]})]})
        self.variants = self.tmpl.product_variant_ids
        self.variants.write({'ke_supplier_family_ref': 'ZZA-1', 'ke_supplier_family_name': 'ZZA Canna'})
        for n, (variant, (it_len, en_len, power, cast)) in enumerate(zip(self.variants, rows)):
            variant.write({'default_code': f'ZZA-{n}', 'barcode': f'800000000{n:04d}'})
            for lang, length in (('it_IT', it_len), ('en_US', en_len)):
                self.tmpl._ke_set_specs({self.keys['length']: length, self.keys['rod_power']: power,
                                         self.keys['casting_weight']: cast}, 'supplier', lang, variant=variant)
        self.Proposal = self.env['ke.product.attribute.proposal']

    def _values(self, variant, lang='it_IT'):
        return [p.with_context(lang=lang).name for p in variant.product_template_attribute_value_ids.sorted(
            lambda p: p.attribute_line_id.sequence)]

    def _proposal(self):
        self.Proposal.propose()
        return self.Proposal.search([('product_tmpl_id', '=', self.tmpl.id), ('state', '=', 'pending')])

    def test_proposal_and_apply_keep_the_variants(self):
        proposal = self._proposal()
        self.assertEqual(len(proposal), 1)
        self.assertEqual(proposal.codes, 'length,rod_power', 'la grammatura va con la potenza: non serve')
        self.assertIn('Lunghezza: 2,10 m, 2,40 m', proposal.proposed)
        self.assertIn('ZZA Variante composta', proposal.current)
        proposal.with_context(ke_attr_foreground=True).action_apply()
        self.assertEqual(proposal.state, 'applied', proposal.apply_error)
        lines = self.tmpl._ke_variant_attribute_lines().sorted('sequence')
        self.assertEqual([l.attribute_id.with_context(lang='it_IT').name for l in lines], ['Lunghezza', 'Potenza'])
        self.assertEqual(lines.attribute_id.mapped('ke_spec_code'), ['length', 'rod_power'])
        self.assertEqual(self.tmpl.product_variant_ids, self.variants, 'stesse varianti')
        self.assertEqual([self._values(v) for v in self.variants],
                         [['2,10 m', 'M'], ['2,10 m', 'MH'], ['2,40 m', 'M'], ['2,40 m', 'MH']])
        self.assertEqual(self._values(self.variants[0], 'en_US'), ['2.10 m', 'M'])
        self.assertEqual(self.variants.mapped('barcode'), [f'800000000{n:04d}' for n in range(4)])
        self.tmpl._create_variant_ids()
        self.assertEqual(self.tmpl.with_context(active_test=False).product_variant_ids, self.variants,
                         'nessuna variante nuova o archiviata')
        self.assertFalse(self._proposal(), 'già i suoi attributi: nessuna proposta')

    def test_values_sorted_by_size(self):
        """Valori dell'attributo in ordine di grandezza anche se creati in un altro ordine (2026-11-29)."""
        attr = self.tmpl._ke_spec_attribute('length')
        Value = self.env['product.attribute.value']
        for name in ('3,00 m', '1,80 m'):
            Value.create({'attribute_id': attr.id, 'name': name})
        proposal = self._proposal()
        proposal.with_context(ke_attr_foreground=True).action_apply()
        self.assertEqual(proposal.state, 'applied', proposal.apply_error)
        names = attr.with_context(lang='it_IT').value_ids.sorted().mapped('name')
        self.assertEqual(names, ['1,80 m', '2,10 m', '2,40 m', '3,00 m'])
        line = self.tmpl.attribute_line_ids.filtered(lambda l: l.attribute_id == attr)
        self.assertEqual(line.with_context(lang='it_IT').product_template_value_ids.sorted().mapped('name'),
                         ['2,10 m', '2,40 m'])

    def test_discarded_not_proposed_again(self):
        self._proposal().action_discard()
        self.assertFalse(self._proposal())

    def test_new_variant_in_multi_attribute_family(self):
        self.tmpl.ke_apply_variant_attributes(['length', 'rod_power'])
        new = self.tmpl.ke_family_add_variants([({'default_code': 'ZZA-NEW'}, 'ZZA-NEW')])
        self.assertEqual(len(new), 1)
        self.assertEqual(len(self.tmpl.product_variant_ids), 5, 'una sola variante, nessuna combinazione incrociata')
        self.assertEqual(self._values(new), ['ZZA-NEW', 'n.d.'])
        with_specs = self.tmpl.ke_family_add_variants([({'default_code': 'ZZA-N2'}, 'ZZA-N2', {
            'length': {'it_IT': '2,70 m', 'en_US': '2.70 m'}, 'rod_power': {'en_US': 'H'}})])
        self.assertEqual(self._values(with_specs), ['2,70 m', 'H'])
        again = self.tmpl.ke_family_add_variants([({'default_code': 'ZZA-N3'}, 'x', {
            'length': {'en_US': '2.70 m'}, 'rod_power': {'en_US': 'H'}})])
        self.assertEqual(len(self.tmpl.product_variant_ids), 7)
        self.assertNotEqual(self._values(again), self._values(with_specs), 'stessa combinazione: resa diversa')
        self.tmpl._create_variant_ids()
        self.assertEqual(len(self.tmpl.with_context(active_test=False).product_variant_ids), 7)

    def test_supplier_names_fill_values_of_new_variant(self):
        self.tmpl.ke_apply_variant_attributes(['length', 'rod_power'])
        new = self.tmpl.ke_family_add_variants([({'default_code': 'ZZA-NEW'}, 'ZZA-NEW')])
        new.write({'ke_supplier_family_ref': 'ZZA-1', 'ke_supplier_family_name': 'ZZA Canna'})
        for lang, length in (('it_IT', '2,70 m'), ('en_US', '2.70 m')):
            self.tmpl._ke_set_specs({self.keys['length']: length, self.keys['rod_power']: 'H',
                                     self.keys['casting_weight']: '30-80 g'}, 'supplier', lang, variant=new)
        self.tmpl.ke_apply_supplier_names(rename_product=False)
        self.assertEqual(self._values(new), ['2,70 m', 'H'], '"n.d." sostituito dalla specifica')
        self.assertEqual(len(self.tmpl._ke_variant_attribute_lines()), 2)

    def test_apply_refused_when_specs_missing(self):
        self.env['ke.product.spec'].search([('product_id', '=', self.variants[0].id),
                                            ('key_id', '=', self.keys['rod_power'].id)]).unlink()
        with self.assertRaisesRegex(Exception, 'manca la specifica'):
            self.tmpl.ke_apply_variant_attributes(['length', 'rod_power'])
        self.assertEqual(len(self.tmpl._ke_variant_attribute_lines()), 1, 'niente a metà')

    def test_no_proposal_when_two_variants_have_identical_specs(self):
        twin = self.variants[1]
        for lang, length in (('it_IT', '2,10 m'), ('en_US', '2.10 m')):
            self.tmpl._ke_set_specs({self.keys['length']: length, self.keys['rod_power']: 'M',
                                     self.keys['casting_weight']: '10-30 g'}, 'supplier', lang, variant=twin)
        skipped = []
        self.Proposal.with_context(ke_attr_skipped=skipped).propose()
        self.assertFalse(self.Proposal.search([('product_tmpl_id', '=', self.tmpl.id)]),
                         'stesso articolo due volte: nessuna proposta che poi non si può applicare')
        self.assertIn(self.tmpl.id, skipped)


@tagged('post_install', '-at_install')
class TestAttributeChange(TransactionCase):
    """Cambia attributo (2026-12-23): un attributo Amazon diventa quello di una specifica."""

    def setUp(self):
        super().setUp()
        self.env['res.lang']._activate_lang('it_IT')
        self.weight_attr = self.env['product.template']._ke_spec_attribute('weight')
        self.amazon = self.env['product.attribute'].create({'name': 'ZZC Taglia', 'create_variant': 'always'})

    def _family(self, names):
        values = self.env['product.attribute.value'].create(
            [{'attribute_id': self.amazon.id, 'name': n} for n in names])
        return self.env['product.template'].create({
            'name': 'ZZC Piombo', 'type': 'consu',
            'attribute_line_ids': [(0, 0, {'attribute_id': self.amazon.id, 'value_ids': [(6, 0, values.ids)]})]})

    def _wizard(self, tmpl, dry_run):
        return self.env['ke.product.attribute.change.wizard'].with_context(
            active_model='product.template', active_ids=tmpl.ids).create({
                'source_id': self.amazon.id, 'target_id': self.weight_attr.id, 'dry_run': dry_run})

    def test_size_becomes_weight(self):
        tmpl = self._family(['150 GR', '175 Gr'])
        variants = tmpl.product_variant_ids
        wizard = self._wizard(tmpl, True)
        wizard.action_run()
        self.assertIn('150 GR → 150 g', wizard.result)
        self.assertEqual(tmpl._ke_variant_attribute_lines().attribute_id, self.amazon, 'solo verifica')
        wizard = self._wizard(tmpl, False)
        wizard.action_run()
        self.assertIn('1 prodotti cambiati', wizard.result)
        self.assertEqual(tmpl._ke_variant_attribute_lines().attribute_id, self.weight_attr)
        self.assertEqual(tmpl.product_variant_ids, variants, 'stesse varianti')
        self.assertEqual(sorted(variants.product_template_attribute_value_ids.with_context(lang='it_IT').mapped('name')),
                         ['150 g', '175 g'])

    def test_same_value_twice_refused(self):
        tmpl = self._family(['150 GR', '150 Gr'])
        wizard = self._wizard(tmpl, False)
        wizard.action_run()
        self.assertIn('resterebbero uguali', wizard.result)
        self.assertEqual(tmpl._ke_variant_attribute_lines().attribute_id, self.amazon)

    def test_pieces_never_an_attribute(self):
        """Pezzi per confezione (2026-12-23): mai attributo, nemmeno se è l'unica specifica che distingue."""
        Key = self.env['ke.product.spec.key']
        pieces = Key._ensure('pieces', SPEC_KEYS['pieces'][1], SPEC_KEYS['pieces'][0])
        tmpl = self._family(['A', 'B'])
        for n, variant in enumerate(tmpl.product_variant_ids, 5):
            tmpl._ke_set_specs({pieces: str(n)}, 'supplier', 'en_US', variant=variant)
        proposals = self.env['ke.product.attribute.proposal']
        proposals.propose()
        self.assertFalse(proposals.search([('product_tmpl_id', '=', tmpl.id), ('state', '=', 'pending')]))
