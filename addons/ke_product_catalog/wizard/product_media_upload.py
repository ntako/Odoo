"""
"Carica immagini" nella scheda Galleria (2026-12-22, chiesto dall'utente): più file insieme, salvati in Odoo
come righe della galleria (fonte Manuale), in coda a quelle che ci sono. Dalla scheda di una variante vanno a
quella variante; dal prodotto, all'intero prodotto o alla variante scelta.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError


class ProductMediaUpload(models.TransientModel):
    _name = 'ke.product.media.upload'
    _description = 'Carica immagini nella galleria'

    product_tmpl_id = fields.Many2one('product.template', 'Prodotto', required=True, readonly=True)
    product_id = fields.Many2one(
        'product.product', 'Variante', domain="[('product_tmpl_id', '=', product_tmpl_id)]",
        help='Vuoto: immagini dell\'intero prodotto, valide per tutte le varianti.')
    attachment_ids = fields.Many2many('ir.attachment', string='Immagini')

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        model, res_id = self.env.context.get('active_model'), self.env.context.get('active_id')
        if model == 'product.product' and res_id:
            variant = self.env['product.product'].browse(res_id)
            vals.update(product_tmpl_id=variant.product_tmpl_id.id, product_id=variant.id)
        elif model == 'product.template' and res_id:
            vals['product_tmpl_id'] = res_id
        return vals

    def action_upload(self):
        self.ensure_one()
        images = self.attachment_ids.filtered(lambda a: (a.mimetype or '').startswith('image/'))
        if not images:
            raise UserError('Scegli almeno un\'immagine (JPG, PNG, WEBP…).')
        Media = self.env['ke.product.media']
        sequence = Media._next_sequence(self.product_tmpl_id, self.product_id)
        rows = []
        for index, attachment in enumerate(images.sorted('id')):
            rows.append({
                'product_tmpl_id': self.product_tmpl_id.id, 'product_id': self.product_id.id or False,
                'image_1920': attachment.datas, 'source': 'manual', 'source_ref': attachment.name,
                'sequence': sequence + index * 10,
            })
        Media.create(rows)
        self.attachment_ids.unlink()
        return {'type': 'ir.actions.act_window_close'}
