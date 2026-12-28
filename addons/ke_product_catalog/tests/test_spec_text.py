"""Specifiche dalla descrizione del fornitore (2026-11-28): casi veri dai cataloghi."""
from odoo.tests import TransactionCase, tagged

from odoo.addons.ke_product_catalog.spec_text import ColorLexicon, color_tail, specs_from_text, value_sort_key


def _flat(specs):
    return {c: (round(v[1], 3), v[2]) if v[0] == 'num' else v[1] for c, v in specs.items()}


@tagged('post_install', '-at_install')
class TestSpecText(TransactionCase):

    def test_purefishing_sap_descriptions(self):
        self.assertEqual(_flat(specs_from_text('3D NEEDLE JIG 17CM 60G S PBS')),
                         {'length': (17.0, 'cm'), 'weight': (60.0, 'g')}, '"3D" non è un diametro')
        self.assertEqual(_flat(specs_from_text('3D NEEDLEFISH PULSET14CM12G S BCUDA 2p1P')),
                         {'length': (14.0, 'cm'), 'weight': (12.0, 'g')})
        self.assertEqual(_flat(specs_from_text('SILENCER MONO 0.18MM 150M 2.69KG FADE')),
                         {'diameter': (0.18, 'mm'), 'length': (150.0, 'm'), 'breaking_strength': (2.69, 'kg')},
                         '0,18 mm e 150 m, non "MM 150"; i kg di un filo sono il carico')
        self.assertEqual(_flat(specs_from_text('BALL JIGHEAD 4/0 25G 25PCS BULK')),
                         {'weight': (25.0, 'g'), 'hook_size': '4/0', 'pieces': '25'})
        self.assertEqual(_flat(specs_from_text('BEAST X SPINNING ROD 2.13M 7-28G 2PCS')),
                         {'length': (2.13, 'm'), 'casting_weight': '7-28 g', 'sections': '2'}, 'canna: 2 sezioni')

    def test_diameter_symbol_after_number(self):
        """Sbirulino SEKUR (2026-12-23): varianti "0,12 Ø"; "Ø20" delle compresse e "3D" non sono diametri di filo."""
        self.assertEqual(_flat(specs_from_text('0,12 Ø')), {'diameter': (0.12, 'mm')})
        self.assertEqual(_flat(specs_from_text('Ø 0,30')), {'diameter': (0.3, 'mm')})
        self.assertNotIn('diameter', specs_from_text('20 Ø'))
        self.assertNotIn('diameter', specs_from_text('3D Ø'))

    def test_italian_suppliers_unit_before_number(self):
        self.assertEqual(_flat(specs_from_text('FF GT SPINNING MT.2,43 GR.5-20')),
                         {'length': (2.43, 'm'), 'casting_weight': '5-20 g'})
        self.assertEqual(_flat(specs_from_text('M.Filo Erre Tre Mt.1000 D.0,180')),
                         {'diameter': (0.18, 'mm'), 'length': (1000.0, 'm')})
        self.assertEqual(_flat(specs_from_text('Millenium Trx 4 4.25 M.4-8 Gr.')),
                         {'length': (4.25, 'm'), 'casting_weight': '4-8 g'})
        self.assertEqual(_flat(specs_from_text('TF XPS SINKING PLUS mt.150/10b * 0,16')),
                         {'diameter': (0.16, 'mm'), 'length': (150.0, 'm')})
        self.assertEqual(_flat(specs_from_text('R.PRO CORSARO*F*ZPK*100mm/14g*5pcs')),
                         {'length': (10.0, 'cm'), 'weight': (14.0, 'g'), 'pieces': '5'})
        self.assertEqual(_flat(specs_from_text('THUNDER SQUID JIG COL. RED/BLUE MIS. 3')), {'color': 'RED/BLUE'})
        self.assertEqual(_flat(specs_from_text('CAV.ACC.YELLOW FIN CM.45 KG.15')),
                         {'length': (45.0, 'cm'), 'breaking_strength': (15.0, 'kg')})

    def test_no_false_measures(self):
        for text in ('SCAT.POLY MOD.F005 MM.180X80X45', 'PLASTIC BOX SIZE 14X10X3,4 CM',
                     'SCAT.X144P GIR.NICH.MOSC.ITAL.M. 4', 'Bobina Artis 3000'):
            self.assertEqual(specs_from_text(text), {}, text)
        self.assertNotIn('length', specs_from_text('STEEL WIND * S812M (2472|35g)'), 'codice modello')
        self.assertEqual(_flat(specs_from_text('GENIKELP-L/662M 10-30G CBO')), {'casting_weight': '10-30 g'},
                         '"662M" è un modello di canna, non 662 m')
        self.assertEqual(_flat(specs_from_text('SGS2 SH.GAME 9FT/2.74M M ML 7-24G 2SEC')),
                         {'length': (2.74, 'm'), 'casting_weight': '7-24 g', 'sections': '2'})
        self.assertEqual(_flat(specs_from_text('Bullet weights - 5 gram - 5pcs')), {'weight': (5.0, 'g'), 'pieces': '5'})
        self.assertEqual(_flat(specs_from_text('LF GAURA PRO CAST MT.4,20 GR.180')),
                         {'length': (4.2, 'm'), 'casting_weight': '180 g'}, 'canna senza la parola "canna"')
        self.assertEqual(_flat(specs_from_text('SABIKY*#04/0.37-0.33*20bx6h')), {'hook_size': '04'})
        self.assertNotIn('hook_size', specs_from_text("Loomis & Franklin SX EURONYMPH  10'/#2-3"))
        # Canne e mulinelli da mosca: "#7" è la classe della coda (Libbraggio), non la misura dell'amo.
        for text, rating in (("12'0/#7\"", '#7'), ("9'#8", '#8'), ("9'6'' #4/5", '#4/5'), ("10'6 #7/8\"", '#7/8'),
                             ('MUL. LMF FLY REEL ADR #2/3', '#2/3'), ("10'/#2-3", '#2-3'), ('#4-5', '#4-5')):
            self.assertEqual(_flat(specs_from_text(text, ['hook_size', 'line_rating'])), {'line_rating': rating}, text)
        self.assertEqual(_flat(specs_from_text('C01 2.5g/#04 10bx2pcs', ['hook_size', 'line_rating'])),
                         {'hook_size': '04'}, 'esca: "/#04" è l\'amo')
        self.assertNotIn('hook_size', specs_from_text('#2.5 – IKW'), 'totanara: #2.5 è la misura')
        self.assertEqual(_flat(specs_from_text('2xTREBLE #8/9kg/30cm', ['hook_size', 'line_rating'])),
                         {'hook_size': '8'}, '"#8/9kg": amo 8 e 9 kg, non una classe')
        self.assertEqual(_flat(specs_from_text('150 MT – Ø 0,16 - kg 4,5', ['diameter'])), {'diameter': (0.16, 'mm')})
        self.assertEqual(_flat(specs_from_text('OVAL 10bx6pz #1/4,7x10mm', ['hook_size', 'line_rating'])),
                         {'hook_size': '1'}, 'stopper: "#1/4" non è una classe da mosca')
        # Il numero prima di "Pz." non è dei pezzi: "Pz." ha il suo.
        self.assertEqual(_flat(specs_from_text('Sz.5 Lb 200 Pz.3', ['pieces'])), {'pieces': '3'})
        self.assertEqual(_flat(specs_from_text('Tl-11 Size 10-20 Pz.15', ['pieces'])), {'pieces': '15'})
        self.assertEqual(_flat(specs_from_text('TAKE MIMETIC SP.X MT.100 DI.0,18')),
                         {'length': (100.0, 'm'), 'diameter': (0.18, 'mm')})
        self.assertEqual(_flat(specs_from_text('ZZ 2,10 35g', rod=True)), {'casting_weight': '35 g'})

    def test_color_codes_learned_from_the_file(self):
        self.assertEqual(color_tail('3D NEEDLE JIG 15CM 40G S PFGD PHP'), 'S PFGD PHP')
        self.assertEqual(color_tail('CRAFT CANNIBAL PT 6.5CM 4G ROACH 50PCS'), 'ROACH')
        self.assertEqual(color_tail('Bobina Artis 3000'), '', 'senza misure niente sigla')
        lexicon = ColorLexicon()
        lexicon.learn('3D NEEDLE JIG 15CM 40G S PFGD PHP', 'Pink Flash Glow Dots Photo Print')
        lexicon.learn('XX 8CM 5G ROACH', 'Roach')
        lexicon.learn('YY 8CM 5G S B', 'Blue')
        lexicon.learn('ZZ 8CM 5G S B', 'Black')
        self.assertEqual(lexicon.lookup('3D NEEDLE JIG 9CM 20G S PFGD PHP')[0], 'Pink Flash Glow Dots Photo Print')
        self.assertEqual(lexicon.lookup('CRAFT CANNIBAL PT 6.5CM 4G ROACH 50PCS')[0], 'Roach')
        self.assertEqual(lexicon.lookup('3D NEEDLE JIG 9CM 20G S PBS'), (None, 'S PBS'), 'sigla mai spiegata')
        self.assertIsNone(lexicon.lookup('WW 8CM 5G S B')[0], 'sigla con due colori diversi: non si usa')
        self.assertEqual(lexicon.lookup('ROD 2.13M 7-28G Spin'), (None, ''), 'non assomiglia a una sigla di colore')
        lexicon.teach('MAC AYU', 'Mackerel Ayu')
        lexicon.teach('S B', 'Blue')
        self.assertEqual(lexicon.lookup('3D NEEDLE JIG 15CM 40G S MAC AYU')[0], 'Mackerel Ayu',
                         'sigla del dizionario anche con la lettera dell\'azione davanti')
        self.assertEqual(lexicon.lookup('WW 8CM 5G S B')[0], 'Blue', 'il dizionario vale sopra le sigle imparate')
        self.assertIsNone(lexicon.lookup('GRAVITY RUNNER 10CM 37G FS MAC AYU PHP')[0], 'sigla diversa ("… PHP")')

    def test_value_sort_key(self):
        """Valori in ordine di grandezza, non di creazione (2026-11-29)."""
        def ordered(values, code=None):
            return sorted(values, key=lambda v: value_sort_key(v, code))
        self.assertEqual(ordered(['15 cm', '9 cm', '17 cm', '6 cm']), ['6 cm', '9 cm', '15 cm', '17 cm'])
        self.assertEqual(ordered(['0,25 mm', '0,3 mm', '0,12 mm', '0,053 mm']),
                         ['0,053 mm', '0,12 mm', '0,25 mm', '0,3 mm'])
        self.assertEqual(ordered(['1 kg', '500 g', '20 - 60 g']), ['20 - 60 g', '500 g', '1 kg'])
        self.assertEqual(ordered(['Rosa', '10 g', 'Blue Green']), ['10 g', 'Blue Green', 'Rosa'])
        self.assertEqual(ordered(['1/0', '4', '2/0', '1', '10', '#6'], 'hook_size'),
                         ['10', '#6', '4', '1', '1/0', '2/0'])


@tagged('post_install', '-at_install')
class TestSpecsFromVariantNames(TransactionCase):
    """La parte che cambia tra i nomi delle varianti, letta secondo la categoria del sito (2026-12-01)."""

    def test_remainder_by_category(self):
        from odoo.addons.ke_product_catalog.models.product_family_spec_names import remainder_specs
        self.assertEqual(remainder_specs('Pesca / Ami / Acque interne',
                                         ['Micro Barb 10bx15pz 12', 'Micro Barb 10bx15pz 14', 'Micro Barb 10bx15pz 08']),
                         ('hook_size', ['12', '14', '8']))
        self.assertEqual(remainder_specs('Pesca / Mulinelli / Frizione anteriore', ['S.20', 'S.30', '8.000']),
                         ('size', ['20', '30', '8.000']))
        self.assertEqual(remainder_specs('Pesca / Esche artificiali / Hard baits',
                                         ['BSRD 80mm/24,5g 5pcs', 'BAR 80mm/24,5g 5pcs']), ('color', ['BSRD', 'BAR']))
        self.assertEqual(remainder_specs('Pesca / Esche artificiali / Hard baits', ['S', 'M', 'L']),
                         ('size', ['S', 'M', 'L']), 'S/M/L sono taglie, non colori')
        self.assertIsNone(remainder_specs('Pesca / Esche artificiali / Jigs', ['Gr.90', 'Gr.150']),
                          'con cifre non è un colore')
        self.assertIsNone(remainder_specs('Pesca / Mulinelli', ['4500', '4500 SPARE SPOOL', '5500']),
                          'mulinelli e bobine mescolati: niente')

    def test_rings_and_beads_diameter(self):
        """Anelli e perline (2026-12-28): il numero è il diametro in mm; egi sempre "3,0"."""
        from odoo.addons.ke_product_catalog.models.product_family_spec_names import bead_diameter, remainder_specs
        self.assertEqual(remainder_specs('Pesca / Minuteria / Split ring', ['5', '6', '10'],
                                         name='Lineaeffe ANELLINE TAGL. INOX DIAM.MM'), ('diameter', ['5', '6', '10']))
        self.assertEqual(remainder_specs('Pesca / Minuteria / Perline', ['10', '12', '7']), ('diameter', ['10', '12', '7']))
        self.assertEqual(remainder_specs('Pesca / Minuteria / Girelle', ['4', '6', '2/0'], name='LF SC.X144P.GIR.'),
                         ('size', ['4', '6', '2/0']), 'girelle: misura')
        self.assertEqual(bead_diameter('5'), ('num', 5.0, 'mm', 1))
        self.assertEqual(remainder_specs('Pesca / Esche artificiali / Egi', ['2,5', '3', '3.5']),
                         ('size', ['2,5', '3,0', '3,5']), 'egi sempre con un decimale')
        self.assertEqual(remainder_specs('Pesca / Esche artificiali / Egi', ['S.2,5', 'S.3,0']), ('size', ['2,5', '3,0']))

    def test_buoyancy_out_of_color(self):
        """Trabucco R.PRO (2026-12-23): "HRH F", "S PRH" → colore HRH/PRH e galleggiamento a parte."""
        from odoo.addons.ke_product_catalog.models.product_family_spec_names import (
            buoyancy_split, remainder_specs, remainders)
        parts = remainders(['HRH F 21.5g/135mm 5pcs', 'CEF F 21.5g/135mm 5pcs', 'S PRH 21.5g/135mm 5pcs'])
        buoys, rests = buoyancy_split(parts)
        self.assertEqual(buoys, ['Floating', 'Floating', 'Sinking'])
        self.assertEqual(remainder_specs('Pesca / Esche artificiali / Hard baits', None, parts=rests),
                         ('color', ['HRH', 'CEF', 'PRH']))
        self.assertEqual(buoyancy_split(remainders(['BLUE SARDINE S 30g', 'IWASHI F 30g']))[1],
                         ['BLUE SARDINE', 'IWASHI'])
        # "S" da sola è il codice colore (Blaster F); tutte F: niente da separare.
        self.assertIsNone(buoyancy_split(['S', 'HSP', 'BLK']))
        self.assertIsNone(buoyancy_split(['HRH F', 'CEF F']))

    def test_old_name_specs_removed(self):
        """2026-12-28: "Misura 5" della regola di prima va via quando i nomi danno "Diametro 5 mm"; manuali restano."""
        Categ = self.env['product.category']
        pesca = Categ.create({'name': 'Pesca'})
        ring = Categ.create({'name': 'Split ring', 'parent_id': Categ.create({'name': 'Minuteria', 'parent_id': pesca.id}).id})
        attr = self.env['product.attribute'].create({'name': 'ZZ Variante', 'value_ids': [
            (0, 0, {'name': '5'}), (0, 0, {'name': '6'}), (0, 0, {'name': '10'})]})
        tmpl = self.env['product.template'].create({'name': 'ZZ ANELLINE INOX DIAM.MM', 'categ_id': ring.id, 'attribute_line_ids': [
            (0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})]})
        Key = self.env['ke.product.spec.key'].sudo()
        size = Key._ensure('size', {'it_IT': 'Misura', 'en_US': 'Size'}, 50)
        color = Key._ensure('color', {'it_IT': 'Colore', 'en_US': 'Color'}, 60)
        Spec = self.env['ke.product.spec']
        for variant in tmpl.product_variant_ids:
            Spec.create({'product_tmpl_id': tmpl.id, 'product_id': variant.id, 'key_id': size.id, 'source': 'name',
                         'value': variant.product_template_attribute_value_ids.name})
        manual = Spec.create({'product_tmpl_id': tmpl.id, 'product_id': tmpl.product_variant_ids[0].id,
                              'key_id': color.id, 'source': 'manual', 'value': 'Inox'})
        stats = tmpl.ke_specs_from_variant_names()
        self.assertEqual(stats['removed'], 3)
        codes = Spec.search([('product_tmpl_id', '=', tmpl.id)]).mapped('key_id.code')
        self.assertNotIn('size', codes)
        self.assertEqual(Spec.search_count([('product_tmpl_id', '=', tmpl.id), ('key_id.code', '=', 'diameter')]), 3)
        self.assertTrue(manual.exists(), 'i valori manuali non si toccano')
        # Famiglia con attributi delle specifiche: le righe "Nome della variante" restano (colore dopo un'unione).
        tmpl.ke_apply_variant_attributes(['diameter'])
        colors = Spec.create([{'product_tmpl_id': tmpl.id, 'product_id': v.id, 'key_id': color.id, 'source': 'name',
                               'value': 'BLU'} for v in tmpl.product_variant_ids[1:]])
        self.assertEqual(tmpl.ke_specs_from_variant_names()['removed'], 0)
        self.assertTrue(all(colors.exists()))

    def test_weight_sets_keep_every_weight(self):
        """Set di 4 piombi (2026-12-18): "50g-60g-75g-100g" non è "50 g"."""
        from odoo.addons.ke_product_catalog.models.product_family_spec_names import weight_set
        self.assertEqual(weight_set('50g-60g-75g-100g'), '50 - 60 - 75 - 100 g')
        self.assertEqual(weight_set('125g - 150g - 175g - 200g'), '125 - 150 - 175 - 200 g')
        self.assertEqual(weight_set('10-20-30 gr'), '10 - 20 - 30 g')
        for text in ('7-28 g', '10g - 20g', '2,13 m – Light – 2 - 10 g – 2', '100-50-20 g', '8059-016-722', '50 g', ''):
            self.assertIsNone(weight_set(text), text)
        attr = self.env['product.attribute'].create({'name': 'ZZ Stile', 'value_ids': [
            (0, 0, {'name': '10g - 20g - 30g - 40g'}), (0, 0, {'name': '50g-60g-75g-100g'})]})
        tmpl = self.env['product.template'].create({'name': 'ZZ Piombi', 'attribute_line_ids': [
            (0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})]})
        tmpl.ke_specs_from_variant_names()
        tmpl.ke_apply_variant_attributes(['weight'])
        self.assertEqual(tmpl.product_variant_ids.product_template_attribute_value_ids.mapped('name'),
                         ['10 - 20 - 30 - 40 g', '50 - 60 - 75 - 100 g'])

    def test_c4_price_list(self):
        """Fotolistino C4 (2026-12-01): taglia, durezza, montaggio, spessore."""
        from odoo.addons.ke_product_catalog.spec_rules import parse_spec
        self.assertEqual(_flat(specs_from_text('Pinne UP AUREA soft - tg.36/37 - smontata', ['size', 'stiffness'])),
                         {'size': '36/37', 'stiffness': 'SOFT'})
        self.assertEqual(specs_from_text('Pinne UP soft - tg.36/37')['assembly'][1], ['assembled'])
        self.assertEqual(specs_from_text('Pinne FBG 20 UP black-36/37 - smontate')['assembly'][1], ['unassembled'])
        self.assertEqual(_flat(specs_from_text('Guanti ZERO DRY 2.0mm ML')), {'size': 'ML', 'thickness': (2.0, 'mm')},
                         'neoprene: spessore, niente diametro')
        self.assertEqual(_flat(specs_from_text('Muta CAMOSKIN MED 3mm giacca - tg.1', ['size'])), {'size': '1'})
        self.assertEqual(parse_spec('stiffness', ['25.0']), ('text_all', '25'))
        self.assertEqual(parse_spec('stiffness', ['MEDIUM / SOFT']), ('text_all', 'MEDIUM/SOFT'))
        self.assertIsNone(parse_spec('stiffness', ['5 mm']))
        self.assertEqual(parse_spec('thickness', ['5 mm']), ('num', 5.0, 'mm', 1))
        self.assertEqual(_flat(specs_from_text('Coltello RONIN nero')), {}, '"Col" di "Coltello" non è un colore')
        self.assertEqual(_flat(specs_from_text('Muta CAMOSKIN STONE 5mm giacca - tg.1')),
                         {'thickness': (5.0, 'mm'), 'size': '1'}, 'muta: i mm sono lo spessore')
