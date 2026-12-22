from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestProductMedia(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Media = self.env['ke.product.media']
        self.tmpl = self.env['product.template'].create({'name': 'ZZT galleria', 'type': 'consu'})
        self.variant = self.tmpl.product_variant_id

    def _urls(self, source='amazon'):
        return self.Media.search([
            ('product_tmpl_id', '=', self.tmpl.id), ('source', '=', source),
        ]).sorted('sequence').mapped('url')

    def test_set_creates_in_order(self):
        changed = self.Media._set_source_images(self.tmpl, self.variant, 'amazon', [
            {'url': 'https://x/main.jpg', 'role': 'MAIN', 'width': 1000, 'height': 1000},
            {'url': 'https://x/pt01.jpg', 'role': 'PT01'},
        ], source_ref='Amazon IT')
        self.assertTrue(changed)
        self.assertEqual(self._urls(), ['https://x/main.jpg', 'https://x/pt01.jpg'])
        main = self.Media.search([('url', '=', 'https://x/main.jpg')])
        self.assertEqual((main.role, main.width, main.product_id, main.source_ref),
                         ('MAIN', 1000, self.variant, 'Amazon IT'))
        self.assertEqual(self.variant.ke_media_ids, self.tmpl.ke_media_ids)

    def test_set_replaces_only_its_source_and_is_idempotent(self):
        self.Media.create({'product_tmpl_id': self.tmpl.id, 'url': 'https://f/a.jpg', 'source': 'supplier'})
        images = [{'url': 'https://x/1.jpg', 'role': 'MAIN'}, {'url': 'https://x/2.jpg', 'role': 'PT01'}]
        self.Media._set_source_images(self.tmpl, self.variant, 'amazon', images)
        self.assertFalse(self.Media._set_source_images(self.tmpl, self.variant, 'amazon', images),
                         'stesso elenco: nessuna scrittura')
        self.Media._set_source_images(self.tmpl, self.variant, 'amazon', [{'url': 'https://x/2.jpg', 'role': 'MAIN'}])
        self.assertEqual(self._urls(), ['https://x/2.jpg'])
        self.assertEqual(self.Media.search([('url', '=', 'https://x/2.jpg')]).role, 'MAIN')
        self.assertEqual(self._urls('supplier'), ['https://f/a.jpg'], 'le altre fonti non si toccano')

    def test_empty_list_keeps_existing(self):
        self.Media._set_source_images(self.tmpl, self.variant, 'amazon', [{'url': 'https://x/1.jpg'}])
        self.assertFalse(self.Media._set_source_images(self.tmpl, self.variant, 'amazon', []))
        self.assertEqual(self._urls(), ['https://x/1.jpg'])

    def test_create_from_variant_fills_template(self):
        media = self.Media.create({'product_id': self.variant.id, 'url': 'https://m/1.jpg'})
        self.assertEqual(media.product_tmpl_id, self.tmpl)
        self.assertEqual(media.source, 'manual')

    def test_upload_stores_images_in_gallery(self):
        """"Carica immagini" (2026-12-22): file salvati in Odoo, in coda alla galleria della variante."""
        import base64
        from odoo.exceptions import ValidationError
        pixel = base64.b64encode(base64.b64decode(
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='))
        self.Media.create({'product_tmpl_id': self.tmpl.id, 'product_id': self.variant.id,
                           'url': 'https://x/a.jpg', 'sequence': 30})
        files = self.env['ir.attachment'].create([
            {'name': f'foto{i}.png', 'datas': pixel, 'mimetype': 'image/png'} for i in (1, 2)])
        wizard = self.env['ke.product.media.upload'].with_context(
            active_model='product.product', active_id=self.variant.id).create({'attachment_ids': [(6, 0, files.ids)]})
        self.assertEqual((wizard.product_tmpl_id, wizard.product_id), (self.tmpl, self.variant))
        wizard.action_upload()
        stored = self.variant.ke_media_ids.filtered('image_1920')
        self.assertEqual(stored.mapped('sequence'), [40, 50])
        self.assertEqual(set(stored.mapped('source')), {'manual'})
        self.assertTrue(all(stored.mapped('publish_site')))
        self.assertFalse(files.exists(), 'gli allegati temporanei si tolgono')
        with self.assertRaises(ValidationError):
            self.Media.create({'product_tmpl_id': self.tmpl.id})
