"""Proposte di famiglia dal catalogo del fornitore (2026-11-20)."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestFamilyProposal(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Proposal = self.env['ke.product.family.proposal']
        # Le varianti di altri prodotti del database (dati demo o reali) non devono contare.
        self.env['product.product'].search([('ke_supplier_family_ref', '!=', False)]).write(
            {'ke_supplier_family_ref': False})
        attr = self.env['product.attribute'].create({
            'name': 'ZZF Modello', 'value_ids': [(0, 0, {'name': n}) for n in ('A', 'B', 'C', 'D')]})
        self.mixed = self.env['product.template'].create({
            'name': 'ZZF Berkley PowerBait',
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})]})

    def _simple(self, name, ref):
        tmpl = self.env['product.template'].create({'name': name})
        tmpl.product_variant_id.write({'ke_supplier_family_ref': ref, 'ke_supplier_family_name': f'Fam {ref}'})
        return tmpl

    def _by_ref(self):
        return {p.family_ref: p for p in self.Proposal.search([('state', '=', 'pending')])}

    def test_merge_split_and_untouched(self):
        a, b, c, d = self.mixed.product_variant_ids
        # Prodotto misto: 3 varianti della famiglia F1, 1 di F2.
        (a | b | c).write({'ke_supplier_family_ref': 'F1', 'ke_supplier_family_name': 'PowerBait Fry'})
        d.write({'ke_supplier_family_ref': 'F2', 'ke_supplier_family_name': 'Power Hawg'})
        # F3: sparsa su due prodotti semplici. F4: già a posto (un prodotto, da sola).
        w1, w2 = self._simple('ZZF Whiplash 0,10', 'F3'), self._simple('ZZF Whiplash 0,12', 'F3')
        self._simple('ZZF Beast', 'F4')

        self.Proposal.propose()
        props = self._by_ref()
        self.assertNotIn('F4', props, 'famiglia già a posto: nessuna proposta')
        self.assertEqual(props['F3'].kind, 'merge')
        self.assertEqual(props['F3'].tmpl_ids, w1 | w2)
        self.assertEqual(props['F3'].target_tmpl_id, w1, 'a parità di varianti il prodotto più vecchio')
        # Nel prodotto misto F1 è la famiglia principale: lo tiene; F2 ne avrà uno nuovo.
        self.assertEqual(props['F1'].kind, 'split')
        self.assertEqual(props['F1'].target_tmpl_id, self.mixed)
        self.assertEqual(props['F2'].kind, 'split')
        self.assertFalse(props['F2'].target_tmpl_id)
        self.assertFalse(props['F2'].certain)
        self.assertEqual(props['F2'].variant_ids, d)

    def test_discarded_stays_discarded_until_something_changes(self):
        self._simple('ZZF Sick 1', 'F5')
        w2 = self._simple('ZZF Sick 2', 'F5')
        self.Proposal.propose()
        self._by_ref()['F5'].action_discard()
        self.Proposal.propose()
        self.assertNotIn('F5', self._by_ref(), 'scartata e niente è cambiato')
        self._simple('ZZF Sick 3', 'F5')
        self.Proposal.propose()
        self.assertEqual(self._by_ref()['F5'].tmpl_count, 3, 'nuova variante: la proposta torna')
        self.assertIn(w2, self._by_ref()['F5'].tmpl_ids)

    def test_loose_variants_are_reported(self):
        a, b, c, d = self.mixed.product_variant_ids
        (a | b).write({'ke_supplier_family_ref': 'F6'})
        self._simple('ZZF Fuori', 'F6')
        self.Proposal.propose()
        warnings = self._by_ref()['F6'].warnings or ''
        self.assertIn('non sono nel file del fornitore', warnings)
        self.assertIn('2 in "ZZF Berkley PowerBait"', warnings)


@tagged('post_install', '-at_install')
class TestFamilyByName(TransactionCase):
    """Proposte "Stesso nome" (2026-12-23): stessa marca, stesso nome a parte colore o misura."""

    def setUp(self):
        super().setUp()
        self.Proposal = self.env['ke.product.family.proposal']
        # Solo i prodotti del test: gli altri del database non devono formare gruppi.
        self.env['product.template'].search([('name', 'not like', 'ZZN')]).write({'sale_ok': False})
        self.brand = self.env['ke.product.brand'].create({'name': 'ZZN Akami'})

    def _p(self, name, code, brand=None):
        return self.env['product.template'].create({
            'name': name, 'default_code': code, 'ke_brand_id': (brand or self.brand).id})

    def _by_name(self):
        return self.Proposal.search([('state', '=', 'pending'), ('source', '=', 'name')])

    def test_same_name_becomes_merge_proposal_and_applies(self):
        a = self._p('ZZN Akami Wild 190 Long Jerk Minnow 34GR COL TOFU', 'AKA-190001')
        b = self._p('ZZN Akami Wild 190 Long Jerk Minnow 34GR COL STM', 'AKA-190002')
        self._p('ZZN Akami Wild 140 Long Jerk Minnow 20GR COL STM', 'AKA-140001')   # altro modello, da solo
        self.Proposal.propose()
        prop = self._by_name()
        self.assertEqual(len(prop), 1)
        self.assertEqual(prop.kind, 'merge')
        self.assertEqual(prop.tmpl_ids, a | b)
        self.assertEqual(prop.name, 'ZZN Akami Wild 190 Long Jerk Minnow')
        self.assertTrue(prop.certain, prop.warnings)
        self.assertIn('AKA-190001  →  34GR COL TOFU', prop.labels_preview)

        variants = a.product_variant_ids | b.product_variant_ids
        prop.action_apply()
        self.assertEqual(prop.state, 'applied', prop.apply_error)
        family = prop.target_tmpl_id
        self.assertEqual(variants.product_tmpl_id, family)
        self.assertEqual(family.name, 'ZZN Akami Wild 190 Long Jerk Minnow')
        self.assertEqual(sorted(variants.mapped(lambda v: v.product_template_attribute_value_ids.name)),
                         ['34GR COL STM', '34GR COL TOFU'])
        self.assertFalse((a | b).filtered('active') - family, 'l\'altro prodotto archiviato')
        self.Proposal.propose()
        self.assertFalse(self._by_name(), 'già una famiglia: niente da proporre')
        self.assertFalse(self.Proposal.search([('state', '=', 'pending'), ('tmpl_ids', 'in', family.ids)]),
                         'nemmeno da separare')

    def test_import_name_refs_count_as_no_family(self):
        """Lineaeffe/Tubertini: l'import scrive un codice "N:<nome>" per articolo, diverso per ogni colore."""
        a = self._p('ZZN Akami Otsune CM10,50 GR31 C726 MIR', 'LIN-726')
        b = self._p('ZZN Akami Otsune CM10,50 GR31 C727 PINK', 'LIN-727')
        a.product_variant_id.ke_supplier_family_ref = 'N:otsune cm10,50 gr31 c726 mir'
        b.product_variant_id.ke_supplier_family_ref = 'N:otsune cm10,50 gr31 c727 pink'
        self.Proposal.propose()
        prop = self._by_name()
        self.assertEqual(prop.tmpl_ids, a | b)
        prop.action_apply()
        self.assertEqual(prop.state, 'applied', prop.apply_error)
        self.Proposal.propose()
        self.assertFalse(self.Proposal.search([('state', '=', 'pending'), ('tmpl_ids', 'in', prop.target_tmpl_id.ids)]),
                         'codice famiglia comune: niente da separare dopo')

    def test_existing_families_untouched(self):
        attr = self.env['product.attribute'].create({'name': 'ZZN Colore', 'value_ids': [(0, 0, {'name': 'A'}), (0, 0, {'name': 'B'})]})
        fam = self.env['product.template'].create({
            'name': 'ZZN Akami Jig 20 g', 'ke_brand_id': self.brand.id,
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})]})
        self._p('ZZN Akami Jig 30 g', 'AKA-J30')
        self.Proposal.propose()
        self.assertFalse(self._by_name(), 'solo prodotti semplici: %s' % fam.name)

    def test_different_codes_warn_and_discard_sticks(self):
        self._p('ZZN Akami Polpara 150 g', 'AKA-1')
        self._p('ZZN Akami Polpara 200 g', 'XYZ-99887')
        self.Proposal.propose()
        prop = self._by_name()
        self.assertFalse(prop.certain)
        self.assertIn('Codici diversi', prop.warnings)
        prop.action_discard()
        self.Proposal.propose()
        self.assertFalse(self._by_name(), 'scartata e niente è cambiato')

    def test_no_brand_or_supplier_family_not_grouped(self):
        for name in ('ZZN Senza marca 150 g', 'ZZN Senza marca 200 g'):
            self.env['product.template'].create({'name': name})
        x = self._p('ZZN Akami Totanara 2.5', 'AKA-25')
        self._p('ZZN Akami Totanara 3.0', 'AKA-30')
        x.product_variant_id.ke_supplier_family_ref = 'F-TOT'   # famiglia del fornitore: la decide lei
        self.Proposal.propose()
        self.assertFalse(self._by_name())

    def test_amazon_null_ignored(self):
        """DTD da Amazon: "Null" dove mancava il dato non entra nel nome della famiglia né delle varianti."""
        dtd = self.env['ke.product.brand'].create({'name': 'ZZN DTD'})
        self._p('ZZN DTD Totanara Null Diamond Glavoc 7CM Orange', 'SUDP-10614-O', dtd)
        self._p('ZZN DTD Totanara Diamond Glavoc 8CM Green', 'SUDP-10614-G', dtd)
        self.Proposal.propose()
        prop = self._by_name()
        self.assertEqual(prop.name, 'ZZN DTD Totanara Diamond Glavoc')
        self.assertNotIn('Null', prop.labels_preview)
