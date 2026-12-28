"""
Attributi veri delle varianti (2026-11-27).

Fin qui una famiglia aveva UN attributo che crea varianti: quello della specifica che le distingue
("Diametro"), o "Variante" con un valore composto quando ne servivano di più ("2,51 m – Medium Heavy –
20 - 60 g"). Scelta dell'utente: un attributo per specifica (Lunghezza, Potenza, Grammatura di lancio),
come i negozi di pesca; su PrestaShop un menu a tendina per attributo.

Proposte (ke.product.attribute.proposal) da rivedere come quelle di categoria: per ogni famiglia le
specifiche minime che rendono diverse le varianti (_ke_pick_label_keys, solo fornitore o manuali), se
non sono già i suoi attributi. "Applica" (ke_apply_variant_attributes) cambia gli attributi SENZA
ricreare le varianti: stesso product.product, quindi giacenze, ASIN, codici, EAN e combinazioni
PrestaShop restano (l'export aggiorna i valori delle combinazioni).

Varianti nuove in una famiglia con più attributi (Full Import Amazon, import cataloghi):
ke_family_add_variants crea UNA variante con un valore per attributo (dalla sua specifica, se c'è;
se no l'etichetta sul primo attributo e "n.d." sugli altri), mai le combinazioni incrociate che Odoo
genererebbe da solo. Quando poi arrivano le specifiche, "Nomi dal catalogo fornitore" sistema i valori.
"""
from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..spec_rules import SPEC_KEYS
from ..spec_text import value_sort_key
from .product_family_move import NO_AUTO_VARIANTS, QUIET

# Specifiche che non diventano mai attributi delle varianti (2026-12-23, utente): i pezzi per confezione cambiano con
# la misura e non servono da scegliere; il tipo di acqua è una caratteristica del prodotto ("Mare"), non una scelta.
NOT_VARIANT_SPECS = {'pieces', 'water'}


def variant_specs(values):
    """{variante: {codice: valore}} senza le specifiche che non diventano attributi."""
    return {v: {c: x for c, x in specs.items() if c not in NOT_VARIANT_SPECS} for v, specs in values.items()}


# Valore di un attributo che la variante nuova non sa ancora (nessuna specifica): uno per lingua.
MISSING = {'it_IT': 'n.d.', 'en_US': 'n/a', 'en_GB': 'n/a', 'es_ES': 'n.d.', 'fr_FR': 'n.d.', 'de_DE': 'k.A.'}
# Codice della specifica dal nome inglese dell'attributo (attributi creati prima di ke_spec_code).
_CODE_BY_EN = {labels.get('en_US', '').casefold(): code for code, (_seq, labels) in SPEC_KEYS.items()
               if labels.get('en_US')}


class ProductAttribute(models.Model):
    _inherit = 'product.attribute'

    ke_spec_code = fields.Char(
        'Specifica', index=True, copy=False,
        help='Codice della specifica tecnica che questo attributo rappresenta (es. length): i valori delle '
             'varianti vengono da lì.')

    def _ke_code(self):
        """Specifica dell'attributo: quella salvata o, per gli attributi più vecchi, dal nome inglese."""
        self.ensure_one()
        return self.ke_spec_code or _CODE_BY_EN.get((self.with_context(lang='en_US').name or '').casefold(), '')

    def _ke_sort_values(self):
        """
        Valori degli attributi delle specifiche in ordine di grandezza (sequenza 1, 2, 3…), che è l'ordine
        nella scheda, nei nomi delle varianti e nei menu delle combinazioni su PrestaShop (2026-11-29).
        Nomi letti in SQL (migliaia di valori per attributo); scrive solo le sequenze che cambiano. Durante
        "Applica" su più proposte (contesto ke_attr_sort_later: un set) si rimanda alla fine del lotto.
        """
        later = self.env.context.get('ke_attr_sort_later')
        if later is not None:
            later.update(self.ids)
            return
        changed = []
        for attr in self:
            code = attr._ke_code()
            if not code:
                continue
            self.env.flush_all()
            self.env.cr.execute("SELECT id, name->>'en_US', sequence FROM product_attribute_value "
                                "WHERE attribute_id = %s", (attr.id,))
            rows = sorted(self.env.cr.fetchall(), key=lambda r: (value_sort_key(r[1], code), r[0]))
            changed += [(vid, seq) for seq, (vid, _name, current) in enumerate(rows, 1) if current != seq]
        if changed:
            # In SQL: un valore nuovo sposta tutti quelli dopo, e la write ORM costa ~2 ms l'una (controlli
            # sulle varianti che lo usano). La sequenza decide solo l'ordine: nessun campo calcolato da rifare.
            for start in range(0, len(changed), 5000):
                chunk = changed[start:start + 5000]
                self.env.cr.execute(
                    "UPDATE product_attribute_value v SET sequence = c.seq FROM (VALUES %s) AS c(id, seq) "
                    "WHERE v.id = c.id" % ','.join(['(%s, %s)'] * len(chunk)),
                    [x for pair in chunk for x in pair])
            self.env['product.attribute.value'].invalidate_model(['sequence'])
            self.env['product.template.attribute.value'].invalidate_model()


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    @api.model
    def _ke_spec_attribute(self, code):
        """Attributo (che crea varianti) della specifica 'code': trovato per codice o per nome, o creato."""
        Attr = self.env['product.attribute'].with_context(lang='en_US')
        attr = Attr.search([('ke_spec_code', '=', code), ('create_variant', '=', 'always')], limit=1)
        if attr:
            return attr
        labels = SPEC_KEYS[code][1] if code in SPEC_KEYS else {'en_US': code}
        name = labels.get('en_US') or labels.get('en_GB') or code
        attr = Attr.search([('name', '=', name), ('create_variant', '=', 'always'),
                            ('ke_spec_code', 'in', (False, ''))], limit=1)
        if not attr:
            attr = Attr.create({'name': name, 'create_variant': 'always'})
            self._ke_write_translations(attr, {l: labels.get(l) for l in self._ke_name_langs()} | {'en_US': name})
        attr.ke_spec_code = code
        return attr

    @api.model
    def _ke_value_labels(self, value, langs):
        """{lingua: testo} di un valore di specifica, con il ripiego inglese dove una lingua manca."""
        value = value or {}
        en = (value.get('en_US') or next(iter(value.values()), '') or '').strip()
        return {lang: (value.get(lang) or en).strip() for lang in langs} | {'en_US': en}

    def _ke_variant_attribute_lines(self):
        return self.attribute_line_ids.filtered(lambda l: l.attribute_id.create_variant != 'no_variant')

    def _ke_variant_attribute_ids(self):
        """Attributi che creano varianti sulle righe del prodotto, anche archiviate (quelli che "Applica" cambia)."""
        return self.with_context(active_test=False).attribute_line_ids.attribute_id.filtered(
            lambda a: a.create_variant != 'no_variant').ids

    def _ke_has_spec_attributes(self):
        """Famiglia con più attributi delle specifiche (quelli messi da ke_apply_variant_attributes)."""
        lines = self._ke_variant_attribute_lines()
        return len(lines) > 1 and any(l.attribute_id.ke_spec_code for l in lines)

    def _create_variant_ids(self):
        """
        Odoo crea una variante per ogni combinazione dei valori delle righe attributo: con più attributi
        (Lunghezza × Potenza) farebbe nascere varianti fantasma per le combinazioni che il fornitore non ha
        (7 varianti vere → 20 nel test). Su queste famiglie le varianti le aggiungono solo l'import dei
        cataloghi, il Full Import Amazon e le proposte (una per volta, ke_family_add_variants): qui niente.
        """
        managed = self.filtered(lambda t: t._ke_has_spec_attributes())
        return super(ProductTemplate, self - managed)._create_variant_ids()

    # ------------------------------------------------------------------
    # Applicazione
    # ------------------------------------------------------------------

    def ke_apply_variant_attributes(self, codes):
        """
        Attributi della famiglia = un attributo per specifica in 'codes' (nell'ordine), valori dalle specifiche
        delle varianti. Le varianti restano le stesse. Ritorna le varianti cambiate. UserError se non si può.
        """
        self.ensure_one()
        tmpl = self.with_context(**NO_AUTO_VARIANTS, **QUIET)
        variants = tmpl.product_variant_ids
        if len(variants) < 2:
            raise UserError(f'"{self.name}": meno di due varianti')
        if self.has_dynamic_attributes():
            raise UserError(f'"{self.name}" ha attributi con varianti create su richiesta')
        old_lines = tmpl._ke_variant_attribute_lines()
        archived = self.with_context(active_test=False).product_variant_ids.filtered(
            lambda v: not v.active and v.product_template_attribute_value_ids & old_lines.product_template_value_ids)
        if archived:
            raise UserError(f'"{self.name}": varianti archiviate usano gli attributi attuali '
                            f'({", ".join(archived.mapped("display_name")[:3])})')
        langs = self._ke_name_langs()
        values = self._ke_variant_spec_values()
        plan = {}
        for code in codes:
            for variant in variants:
                labels = self._ke_value_labels(values[variant].get(code), langs)
                if not labels['en_US']:
                    raise UserError(f'{variant.display_name}: manca la specifica "{code}"')
                plan.setdefault(code, {})[variant] = labels
        if len({tuple(plan[c][v]['en_US'].casefold() for c in codes) for v in variants}) < len(variants):
            raise UserError(f'"{self.name}": con queste specifiche due varianti resterebbero uguali')

        Value = self.env['product.attribute.value'].with_context(lang='en_US')
        Line = self.env['product.template.attribute.line'].with_context(**NO_AUTO_VARIANTS)
        new_ptavs = {v: [] for v in variants}
        kept = Line.browse()
        for sequence, code in enumerate(codes, 1):
            attr = self._ke_spec_attribute(code)
            known = self._ke_raw_values(attr)
            value_of = {}
            for variant in variants:
                labels = plan[code][variant]
                found = known.get(labels['en_US'])
                if found:
                    value, raw = Value.browse(found[0]), found[1]
                else:
                    value, raw = Value.create({'attribute_id': attr.id, 'name': labels['en_US']}), \
                        {'en_US': labels['en_US']}
                if any(labels.get(l) and raw.get(l) != labels[l] for l in labels):
                    self._ke_write_translations(value, labels)
                    raw = dict(labels)
                known[labels['en_US']] = (value.id, raw)
                value_of[variant] = value
            all_values = Value.browse({v.id for v in value_of.values()})
            line = tmpl.with_context(active_test=False).attribute_line_ids.filtered(lambda l: l.attribute_id == attr)[:1]
            if line:
                line.write({'active': True, 'sequence': sequence, 'value_ids': [(4, v.id) for v in all_values]})
            else:
                line = Line.create({'product_tmpl_id': tmpl.id, 'attribute_id': attr.id, 'sequence': sequence,
                                    'value_ids': [(6, 0, all_values.ids)]})
            kept |= line
            ptav = {p.product_attribute_value_id: p for p in line.product_template_value_ids}
            for variant in variants:
                new_ptavs[variant].append(ptav[value_of[variant]].id)
        changed = variants.filtered(lambda v: set(v.product_template_attribute_value_ids.ids) != set(new_ptavs[v]))
        try:
            # Tutte insieme, un salvataggio; una alla volta solo se due varianti si scambiano i valori.
            with self.env.cr.savepoint():
                for variant in changed:
                    variant.product_template_attribute_value_ids = [(6, 0, new_ptavs[variant])]
                self.env.flush_all()
        except Exception:   # noqa: BLE001 — unicità della combinazione durante uno scambio
            self.env.invalidate_all()
            for variant in changed.with_context(**NO_AUTO_VARIANTS):
                variant.product_template_attribute_value_ids = [(6, 0, new_ptavs[variant])]
                self.env.flush_all()
        kept.attribute_id._ke_sort_values()
        for line in old_lines - kept:
            self._ke_drop_values(line, line.product_template_value_ids, archive_line=True)
        tmpl._ke_prune_attribute_values()
        if changed:
            tmpl._ke_variants_renamed(changed)
        return changed

    @api.model
    def _ke_raw_values(self, attr):
        """{nome inglese: (id, {lingua: nome})} dei valori di un attributo, letti una volta."""
        self.env.flush_all()
        self.env.cr.execute("SELECT id, name->>'en_US', name FROM product_attribute_value WHERE attribute_id = %s "
                            "ORDER BY id", (attr.id,))
        known = {}
        for vid, en_name, raw in self.env.cr.fetchall():
            known.setdefault(en_name, (vid, raw or {}))
        return known

    # ------------------------------------------------------------------
    # Varianti nuove in una famiglia con più attributi
    # ------------------------------------------------------------------

    def _ke_add_variants_multi(self, lines, items):
        """
        Una variante per item, con un valore per riga attributo: dalla specifica dell'item (items:
        (valori, etichetta) o (valori, etichetta, {codice: {lingua: valore}})), se no l'etichetta sul primo
        attributo e "n.d." sugli altri. Mai combinazioni incrociate.
        """
        self.ensure_one()
        tmpl = self.with_context(**NO_AUTO_VARIANTS)
        lines = lines.sorted(lambda l: (l.sequence, l.id))
        langs = self._ke_name_langs()
        Value = self.env['product.attribute.value'].with_context(lang='en_US')
        Product = self.env['product.product'].with_context(**NO_AUTO_VARIANTS)
        taken = {frozenset(v.product_template_attribute_value_ids.product_attribute_value_id.ids)
                 for v in tmpl.with_context(active_test=False).product_variant_ids}
        known = {line: self._ke_raw_values(line.attribute_id) for line in lines}
        created = Product.browse()
        for item in items:
            vals, label = item[0], item[1]
            specs = item[2] if len(item) > 2 else {}
            label = label or vals.get('default_code') or vals.get('barcode') or 'Variante'
            from_spec = {line: self._ke_value_labels(specs.get(line.attribute_id._ke_code()), langs) for line in lines}
            missing = [line for line in lines if not from_spec[line]['en_US']]
            code = vals.get('default_code') or ''
            for attempt in (label, f'{label} ({code})' if code else None, f'{label} (#{len(taken) + 1})'):
                if not attempt:
                    continue
                chosen = {}
                for line in lines:
                    if line in missing:
                        # L'etichetta sul primo attributo che non si conosce, "n.d." sugli altri.
                        text = attempt if line == missing[0] else None
                        chosen[line] = ({l: text for l in langs} | {'en_US': text}) if text else \
                            ({l: MISSING.get(l, 'n/a') for l in langs} | {'en_US': MISSING['en_US']})
                    else:
                        chosen[line] = from_spec[line]
                if not missing and attempt != label:
                    # Tutti i valori dalle specifiche ma combinazione già usata: il codice sul primo attributo.
                    first = lines[0]
                    chosen[first] = {l: f'{t} ({attempt[len(label):].strip(" ()")})' for l, t in chosen[first].items()}
                values = []
                for line in lines:
                    labels = chosen[line]
                    found = known[line].get(labels['en_US'])
                    if found:
                        value = Value.browse(found[0])
                    else:
                        value = Value.create({'attribute_id': line.attribute_id.id, 'name': labels['en_US']})
                        if any(labels.get(l) != labels['en_US'] for l in labels):
                            self._ke_write_translations(value, labels)
                        known[line][labels['en_US']] = (value.id, labels)
                    values.append((line, value))
                if frozenset(v.id for _l, v in values) not in taken:
                    break
            taken.add(frozenset(v.id for _l, v in values))
            ptav_ids = []
            for line, value in values:
                if value not in line.value_ids:
                    line.with_context(**NO_AUTO_VARIANTS).write({'value_ids': [(4, value.id)]})
                ptav = line.product_template_value_ids.filtered(lambda p: p.product_attribute_value_id == value)
                ptav_ids.append(ptav.id)
            created |= Product.create(dict(vals, product_tmpl_id=tmpl.id,
                                           product_template_attribute_value_ids=[(6, 0, ptav_ids)]))
        if created:
            lines.attribute_id._ke_sort_values()
        return created


class ProductAttributeProposal(models.Model):
    _name = 'ke.product.attribute.proposal'
    _description = 'Proposta di attributi delle varianti'
    _order = 'brand_id, tmpl_name, id'

    product_tmpl_id = fields.Many2one('product.template', 'Prodotto', readonly=True, index=True, ondelete='cascade')
    tmpl_name = fields.Char('Nome', readonly=True)
    brand_id = fields.Many2one('ke.product.brand', 'Marca', readonly=True)
    codes = fields.Char('Specifiche', readonly=True, help='Codici delle specifiche, nell\'ordine degli attributi.')
    current = fields.Char('Oggi', readonly=True)
    proposed = fields.Char('Proposta', readonly=True)
    variant_count = fields.Integer('Varianti', readonly=True)
    attribute_count = fields.Integer('Attributi proposti', readonly=True)
    on_ps = fields.Boolean('Già su PrestaShop', readonly=True)
    state = fields.Selection([('pending', 'Da valutare'), ('applied', 'Applicata'), ('discarded', 'Scartata')],
                             string='Stato', default='pending', required=True, index=True)
    apply_error = fields.Char('Errore', readonly=True)

    # ------------------------------------------------------------------
    # Azioni
    # ------------------------------------------------------------------

    _BACKGROUND_FROM = 30

    def action_apply(self):
        """Applica le proposte scelte, una per volta e ognuna per intero o niente (savepoint)."""
        todo = self.filtered(lambda p: p.state == 'pending')
        if len(todo) > self._BACKGROUND_FROM and not self.env.context.get('ke_attr_foreground'):
            return todo._apply_in_background()
        done, errors = 0, []
        commit = self.env.context.get('ke_attr_commit')
        # Riordino dei valori una volta per attributo, a fine lotto (rifatto a ogni proposta era metà del tempo).
        to_sort = set()
        self = self.with_context(ke_attr_sort_later=to_sort)
        # "Prodotti collegati" dell'attributo (product_tmpl_ids, salvato): Odoo lo ricalcola leggendo tutte le
        # righe dell'attributo a ogni proposta (il vecchio "Variante" ne ha migliaia: 40% del tempo). Ricalcolato
        # una volta ogni _APPLY_CHUNK proposte per gli attributi toccati (2026-11-29).
        Attr = self.env['product.attribute']
        tmpl_ids_field = Attr._fields['product_tmpl_ids']
        all_attrs = Attr.with_context(active_test=False).search([('create_variant', '!=', 'no_variant')])
        ids = todo.ids
        for start in range(0, len(ids), self._APPLY_CHUNK):
            touched = set()
            with self.env.protecting([tmpl_ids_field], all_attrs):
                for rec_id in ids[start:start + self._APPLY_CHUNK]:
                    ok, error = self.browse(rec_id)._apply_one(touched)
                    done += ok
                    if error:
                        errors.append(error)
                    if commit:
                        self.env.cr.commit()
                        self.env.invalidate_all()
            self.env.add_to_compute(tmpl_ids_field, Attr.browse(touched).exists())
            self.env.flush_all()
            if commit:
                self.env.cr.commit()
        Attr.browse(to_sort).exists().with_context(ke_attr_sort_later=None)._ke_sort_values()
        if commit:
            self.env.cr.commit()
        message = f'{done} famiglie con gli attributi nuovi.' + (
            ' Non applicate: ' + ' | '.join(errors[:10]) if errors else '')
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': 'Proposte di attributi', 'type': 'warning' if errors else 'success',
                           'sticky': bool(errors), 'message': message,
                           'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}}}

    _APPLY_CHUNK = 50

    def _apply_one(self, touched):
        """Una proposta, per intero o niente. touched: si aggiunge gli attributi con varianti. (1|0, errore)"""
        self.ensure_one()
        tmpl = self.product_tmpl_id
        label = self.tmpl_name or tmpl.display_name
        codes = (self.codes or '').split(',')
        touched.update(tmpl._ke_variant_attribute_ids())
        try:
            if not tmpl.active:
                raise UserError('prodotto archiviato')
            now = tmpl._ke_pick_label_keys(variant_specs(tmpl._ke_variant_spec_values()))
            if now != codes:
                raise UserError('le specifiche sono cambiate dal calcolo, premi "Calcola proposte"')
            with self.env.cr.savepoint():
                tmpl.ke_apply_variant_attributes(codes)
                self.write({'state': 'applied', 'apply_error': False})
        except Exception as exc:   # noqa: BLE001 — una proposta che fallisce non ferma le altre
            self.write({'apply_error': str(exc)[:500]})
            return 0, f'{label}: {exc}'
        finally:
            touched.update(tmpl._ke_variant_attribute_ids())
        return 1, None

    def _apply_in_background(self):
        import logging
        import threading
        import odoo
        from odoo.modules.registry import Registry
        ids, dbname, uid, context = self.ids, self.env.cr.dbname, self.env.uid, dict(self.env.context)

        def run():
            with Registry(dbname).cursor() as cr:
                env = odoo.api.Environment(cr, uid, dict(context, ke_attr_foreground=True, ke_attr_commit=True))
                try:
                    env['ke.product.attribute.proposal'].browse(ids).exists().action_apply()
                    cr.commit()
                except Exception:   # noqa: BLE001
                    cr.rollback()
                    logging.getLogger(__name__).exception('Applicazione proposte di attributi in background fallita')

        threading.Thread(target=run, daemon=True, name='ke_attr_apply').start()
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': 'Proposte di attributi', 'type': 'info', 'sticky': True,
                           'message': f'{len(ids)} proposte in applicazione in background. Ricarica la lista per '
                                      'vedere quelle già "Applicate"; eventuali errori nella colonna "Errore".'}}

    def action_discard(self):
        self.filtered(lambda p: p.state == 'pending').write({'state': 'discarded'})
        return True

    def action_restore(self):
        self.filtered(lambda p: p.state == 'discarded').write({'state': 'pending'})
        return True

    def action_specs_from_names(self):
        """Specifiche dai nomi delle varianti per le famiglie senza attributi delle specifiche, poi le proposte."""
        families = self.env['product.template']._ke_families_without_spec_attributes()
        stats = families.ke_specs_from_variant_names()
        action = self.action_propose_all()
        codes = ', '.join(f'{SPEC_KEYS[c][1]["it_IT"] if c in SPEC_KEYS else c} {n}'
                          for c, n in sorted(stats['by_code'].items(), key=lambda x: -x[1]))
        action['name'] += (f' — dai nomi delle varianti: {stats["values"]} valori in {stats["families"]} famiglie'
                           + (f' ({codes})' if codes else '')
                           + (f'; tolti {stats["removed"]} valori vecchi' if stats.get('removed') else ''))
        return action

    def action_propose_all(self):
        # Niente @api.model: il bottone nell'intestazione della lista passa gli id selezionati.
        skipped = []
        created = self.browse().with_context(ke_attr_skipped=skipped).propose()
        action = self.env['ir.actions.act_window']._for_xml_id('ke_product_catalog.action_ke_attribute_proposal')
        action['name'] = f'Proposte di attributi ({created} da valutare' + (
            f', {len(skipped)} famiglie con varianti che le specifiche non distinguono' if skipped else '') + ')'
        return action

    # ------------------------------------------------------------------
    # Generazione
    # ------------------------------------------------------------------

    @api.model
    def _load(self):
        """
        In due query, per tutte le famiglie attive: varianti attive, specifiche (fornitore o manuali) e
        valori attuali degli attributi che creano varianti.
        """
        self.env.flush_all()
        cr = self.env.cr
        cr.execute("""
            SELECT pp.id, pp.product_tmpl_id FROM product_product pp
              JOIN product_template pt ON pt.id = pp.product_tmpl_id
             WHERE pp.active AND pt.active AND pp.product_tmpl_id IN (
                   SELECT product_tmpl_id FROM product_product WHERE active
                    GROUP BY product_tmpl_id HAVING count(*) > 1)""")
        variants = defaultdict(list)
        for vid, tid in cr.fetchall():
            variants[tid].append(vid)
        cr.execute("""
            SELECT s.product_tmpl_id, s.product_id, k.code, s.value FROM ke_product_spec s
              JOIN ke_product_spec_key k ON k.id = s.key_id
             WHERE s.source IN ('supplier', 'manual', 'name') AND s.product_tmpl_id = ANY(%s)""", (list(variants),))
        common, own = defaultdict(dict), defaultdict(dict)
        for tid, vid, code, value in cr.fetchall():
            if vid:
                own[vid][code] = value or {}
            else:
                common[tid][code] = value or {}
        cr.execute("""
            SELECT c.product_product_id, pa.id, pav.name FROM product_variant_combination c
              JOIN product_template_attribute_value ptav ON ptav.id = c.product_template_attribute_value_id
              JOIN product_attribute pa ON pa.id = ptav.attribute_id AND pa.create_variant != 'no_variant'
              JOIN product_attribute_value pav ON pav.id = ptav.product_attribute_value_id
             WHERE c.product_product_id = ANY(%s)""", ([v for vs in variants.values() for v in vs],))
        current = defaultdict(list)
        for vid, attr_id, name in cr.fetchall():
            current[vid].append((attr_id, name or {}))
        return variants, common, own, current

    @staticmethod
    def _canon(value):
        """Valore di una specifica come lo confronta "Applica" (inglese, se no la prima lingua)."""
        value = value or {}
        return (value.get('en_US') or next(iter(value.values()), '') or '').strip().casefold()

    @staticmethod
    def _summary(pairs_by_attr, limit=6):
        out = []
        for name, values in pairs_by_attr:
            shown = list(dict.fromkeys(values))
            text = ', '.join(shown[:limit]) + ('…' if len(shown) > limit else '')
            out.append(f'{name}: {text}')
        return ' · '.join(out)

    @api.model
    def propose(self):
        """Ricalcola le proposte da valutare (applicate e scartate restano). Ritorna quante ne crea."""
        variants, common, own, current = self._load()
        Tmpl = self.env['product.template']
        Attr = self.env['product.attribute']
        attr_cache = {}

        def attr_info(attr_id):
            if attr_id not in attr_cache:
                attr = Attr.browse(attr_id)
                attr_cache[attr_id] = (attr._ke_code(), attr.with_context(lang='it_IT').name)
            return attr_cache[attr_id]

        decided = {(p.product_tmpl_id.id, p.codes) for p in self.search([('state', '=', 'discarded')])}
        self.search([('state', '=', 'pending')]).unlink()
        vals = []
        for tid, vids in variants.items():
            values = {vid: {**common.get(tid, {}), **own.get(vid, {})} for vid in vids}
            if not any(values.values()):
                continue
            codes = Tmpl._ke_pick_label_keys(variant_specs(values))
            if not codes:
                continue
            # Varianti che le specifiche non distinguono: di solito articoli diversi a cui manca la specifica
            # che li separa (testine dello stesso amo con pesi diversi, peso assente), a volte lo stesso
            # articolo con due codici ("PFS-1404419" e "PFS-1092619."). "Applica" fallirebbe: niente proposta.
            if len({tuple(self._canon(values[vid].get(c)) for c in codes) for vid in vids}) < len(vids):
                self.env.context.get('ke_attr_skipped', []).append(tid)
                continue
            attr_ids = sorted({a for vid in vids for a, _n in current[vid]})
            now_codes = [attr_info(a)[0] for a in attr_ids]
            if sorted(now_codes) == sorted(codes):
                continue                    # già i suoi attributi: i valori li sistemano i nomi dal catalogo
            key = ','.join(codes)
            if (tid, key) in decided:
                continue
            tmpl = Tmpl.browse(tid)
            now = [(attr_info(a)[1], [(n.get('it_IT') or n.get('en_US') or '') for vid in vids
                                      for a2, n in current[vid] if a2 == a]) for a in attr_ids]
            labels = {c: SPEC_KEYS[c][1] if c in SPEC_KEYS else {'en_US': c} for c in codes}
            proposed = [(labels[c].get('it_IT') or labels[c].get('en_US'),
                         [((values[vid].get(c) or {}).get('it_IT') or (values[vid].get(c) or {}).get('en_US') or '')
                          for vid in vids]) for c in codes]
            brand = tmpl.ke_brand_id if 'ke_brand_id' in tmpl._fields else False
            vals.append({
                'product_tmpl_id': tid, 'tmpl_name': tmpl.name, 'brand_id': brand.id if brand else False,
                'codes': key, 'current': self._summary(now) or '—', 'proposed': self._summary(proposed),
                'variant_count': len(vids), 'attribute_count': len(codes),
                'on_ps': bool(tmpl.ps_product_id) if 'ps_product_id' in tmpl._fields else False,
            })
        self.create(vals)
        return len(vals)
