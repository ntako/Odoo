from collections import defaultdict

from odoo import api, fields, models

# Priorità delle fonti (2026-11-17): una fonte non sovrascrive i valori di una più affidabile.
# "Nome della variante" (2026-12-01): letta dal nome, sopra Amazon e sotto il fornitore.
SOURCE_RANK = {'amazon': 1, 'name': 2, 'supplier': 3, 'manual': 4}


class ProductSpecKey(models.Model):
    """
    Una specifica tecnica (es. "Rapporto di recupero", "Diametro"), con il
    nome nelle lingue del catalogo (2026-11-17). Indipendente dalla fonte:
    i valori arrivano da Amazon, dai fornitori o a mano. "Mostra sul sito"
    decide se finisce nella scheda prodotto dei canali di vendita.
    """
    _name = 'ke.product.spec.key'
    _description = 'Specifica tecnica'
    _order = 'sequence, id'

    name = fields.Char('Specifica', required=True, translate=True)
    code = fields.Char(
        'Codice', required=True, index=True,
        help='Identificativo stabile usato da chi importa (es. gear_ratio).')
    sequence = fields.Integer('Ordine', default=10)
    website_visible = fields.Boolean(
        'Mostra sul sito', default=True,
        help='Tolta, la specifica resta in Odoo ma non va nelle schede dei canali di vendita.')
    active = fields.Boolean(default=True)
    value_count = fields.Integer('Prodotti', compute='_compute_value_count')

    _code_uniq = models.Constraint('unique(code)', 'Esiste già una specifica con questo codice.')

    def _compute_value_count(self):
        counts = {k.id: n for k, n in self.env['ke.product.spec']._read_group(
            [('key_id', 'in', self.ids)], ['key_id'], ['product_tmpl_id:count_distinct'])}
        for key in self:
            key.value_count = counts.get(key.id, 0)

    @api.model
    def _ensure(self, code, labels, sequence=10):
        """La specifica con questo codice, creata se manca; labels: {lingua: nome}, la prima è la principale."""
        key = self.with_context(active_test=False).search([('code', '=', code)], limit=1)
        if key:
            return key
        langs = set(self.env['res.lang'].search([]).mapped('code'))
        # Lingua principale: la prima attiva (database nuovo: magari solo l'inglese, it_IT non c'è ancora).
        first_lang = next((l for l in labels if l in langs), 'en_US')
        first_label = labels.get(first_lang) or next(iter(labels.values()))
        key = self.with_context(lang=first_lang).create({'code': code, 'name': first_label, 'sequence': sequence})
        for lang, label in labels.items():
            if lang in langs and lang != first_lang:
                key.with_context(lang=lang).name = label
        return key


class ProductSpec(models.Model):
    """
    Valore di una specifica per un prodotto o per una sua variante (nelle
    famiglie diametro, carico, misura cambiano da variante a variante). Il
    valore è tradotto; ogni fonte aggiorna solo i valori suoi e mai quelli
    scritti a mano.
    """
    _name = 'ke.product.spec'
    _description = 'Specifica tecnica del prodotto'
    _order = 'product_tmpl_id, sequence, key_id, product_id'

    product_tmpl_id = fields.Many2one(
        'product.template', string='Prodotto', required=True, index=True, ondelete='cascade')
    product_id = fields.Many2one(
        'product.product', string='Variante', index=True, ondelete='cascade',
        domain="[('product_tmpl_id', '=', product_tmpl_id)]",
        help='Vuoto: vale per tutte le varianti del prodotto.')
    key_id = fields.Many2one('ke.product.spec.key', string='Specifica', required=True, index=True,
                             ondelete='cascade')
    value = fields.Char('Valore', required=True, translate=True)
    source = fields.Selection(
        [('amazon', 'Amazon'), ('name', 'Nome della variante'), ('supplier', 'Fornitore'), ('manual', 'Manuale')],
        string='Fonte', required=True, default='manual')
    sequence = fields.Integer(related='key_id.sequence', store=True)
    website_visible = fields.Boolean(related='key_id.website_visible')
    # Nella scheda, al posto del nome intero della variante (2026-12-01): "Ø 0.16 – Cristal – 300mt", non
    # "[MGP-MNO-16300C] Namaka Ocean - Filo da Pesca … (Ø 0.16 …)".
    variant_label = fields.Char('Variante (breve)', compute='_compute_variant_label')
    scope_label = fields.Char('Vale per', compute='_compute_variant_label')

    @api.depends('product_id')
    def _compute_variant_label(self):
        for spec in self:
            variant = spec.product_id
            spec.variant_label = (', '.join(n for n in variant.product_template_attribute_value_ids.mapped('name') if n)
                                  or variant.default_code or '') if variant else 'Tutte le varianti'
            spec.scope_label = 'Questa variante' if variant else 'Tutte le varianti'

    _spec_uniq = models.Constraint(
        'UNIQUE NULLS NOT DISTINCT (product_tmpl_id, product_id, key_id)',
        'Questa specifica ha già un valore per il prodotto (o la variante).')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('product_id') and not vals.get('product_tmpl_id'):
                vals['product_tmpl_id'] = self.env['product.product'].browse(vals['product_id']).product_tmpl_id.id
        return super().create(vals_list)


class ProductProduct(models.Model):
    _inherit = 'product.product'

    # Scheda della variante (2026-12-01): solo le sue specifiche e quelle del prodotto che valgono anche per lei, non
    # quelle delle altre varianti (la scheda variante riusa i campi del prodotto: mostrava le righe di tutte).
    ke_variant_spec_ids = fields.Many2many('ke.product.spec', string='Specifiche della variante',
                                           compute='_compute_ke_variant_spec_ids')

    def _compute_ke_variant_spec_ids(self):
        Spec = self.env['ke.product.spec']
        for variant in self:
            if not variant.id or not variant.product_tmpl_id:
                variant.ke_variant_spec_ids = Spec
                continue
            specs = Spec.search([('product_tmpl_id', '=', variant.product_tmpl_id.id), '|',
                                 ('product_id', '=', variant.id), ('product_id', '=', False)])
            own = specs.filtered('product_id').key_id
            variant.ke_variant_spec_ids = specs.filtered(lambda s: s.product_id or s.key_id not in own)


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    ke_spec_ids = fields.One2many('ke.product.spec', 'product_tmpl_id', string='Specifiche tecniche')

    def _ke_merge_common_specs(self):
        """
        Specifiche uguali su tutte le varianti → una riga sul prodotto (2026-12-01). La sync Amazon legge un ASIN per
        variante e scriveva ogni specifica sulla variante, anche quelle comuni ("Tipo di filo: Monofilo" ripetuto su
        tutte le 45 varianti di Namaka Ocean: 285 righe). Chi legge le specifiche prende quella della variante, se no
        quella del prodotto: spostare sul prodotto un valore identico su tutte le varianti attive (stessa fonte, stesse
        traduzioni) non cambia nessun valore. Se il prodotto ha già la riga: si tolgono solo le righe delle varianti
        uguali a quella (stesso valore e fonte); con un valore diverso non si tocca niente. Ritorna le righe tolte.
        """
        removed = 0
        templates = self.filtered(lambda t: len(t.product_variant_ids) > 1)
        for start in range(0, len(templates), 500):
            removed += templates[start:start + 500]._ke_merge_common_specs_batch()
        return removed

    def _ke_merge_common_specs_batch(self):
        self.env.flush_all()
        cr = self.env.cr
        active = {t.id: set(t.product_variant_ids.ids) for t in self}
        cr.execute("""SELECT id, product_tmpl_id, product_id, key_id, value::text, source FROM ke_product_spec
                       WHERE product_tmpl_id = ANY(%s)""", (list(active),))
        on_product, on_variants = {}, defaultdict(list)
        for rid, tid, vid, kid, value, source in cr.fetchall():
            if not vid:
                on_product[tid, kid] = (value, source)
            elif vid in active[tid]:
                on_variants[tid, kid].append((rid, value, source))
        drop, create = [], []
        for (tid, kid), rows in on_variants.items():
            current = on_product.get((tid, kid))
            if current:
                drop += [rid for rid, value, source in rows if (value, source) == current]
            elif len(rows) == len(active[tid]) and len({(value, source) for _r, value, source in rows}) == 1:
                create.append((tid, kid, rows[0][1], rows[0][2]))
                drop += [rid for rid, _v, _s in rows]
        if create:
            Spec = self.env['ke.product.spec'].sudo()
            new = Spec.create([{'product_tmpl_id': tid, 'key_id': kid, 'value': '-', 'source': source}
                               for tid, kid, _value, source in create])
            self.env.flush_all()
            for rec, (_tid, _kid, value, _source) in zip(new, create):
                cr.execute('UPDATE ke_product_spec SET value = %s::jsonb WHERE id = %s', (value, rec.id))
        if drop:
            cr.execute('DELETE FROM ke_product_spec WHERE id = ANY(%s)', (drop,))
        if create or drop:
            self.env['ke.product.spec'].invalidate_model()
            self.invalidate_recordset(['ke_spec_ids'])
        return len(drop) - len(create)

    def _ke_set_specs(self, values, source, lang, variant=None):
        """
        Scrive le specifiche di una fonte. values: {spec.key: valore}; valore
        vuoto = la fonte non ce l'ha più (si toglie, se era sua). Non tocca i
        valori di una fonte più affidabile (manuale > fornitore > Amazon).
        Ritorna il numero di valori cambiati.
        """
        self.ensure_one()
        Spec = self.env['ke.product.spec'].with_context(lang=lang)
        existing = {s.key_id.id: s for s in Spec.search([
            ('product_tmpl_id', '=', self.id), ('product_id', '=', variant.id if variant else False)])}
        # Valori salvati per lingua, senza il ripiego di Odoo sull'inglese di base:
        # confrontando col valore mostrato, una lingua il cui valore coincideva
        # col ripiego non veniva mai scritta e poi mostrava quello en_US
        # ("11.2 kg" in italiano, 2026-11-17).
        raw = {}
        if existing:
            self.env.flush_all()
            self.env.cr.execute('SELECT id, value FROM ke_product_spec WHERE id = ANY(%s)',
                                ([r.id for r in existing.values()],))
            raw = {rid: (val or {}).get(lang) for rid, val in self.env.cr.fetchall()}
        changed = 0
        for key, value in values.items():
            row = existing.get(key.id)
            value = (value or '').strip()
            if row and SOURCE_RANK.get(row.source, 0) > SOURCE_RANK.get(source, 0):
                continue
            if not value:
                if row and row.source == source:
                    row.unlink()
                    changed += 1
                continue
            if not row:
                Spec.create({'product_tmpl_id': self.id, 'product_id': variant.id if variant else False,
                             'key_id': key.id, 'value': value, 'source': source})
                changed += 1
            elif raw.get(row.id) != value or row.source != source:
                # Il valore letto in questa lingua può essere il ripiego en_US: se è uguale, Odoo salta la
                # scrittura (la lingua non veniva mai salvata e ogni import la riscriveva, 2026-11-29).
                row.invalidate_recordset(['value'])
                row.write({'value': value, 'source': source})
                changed += 1
        return changed
