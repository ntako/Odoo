"""
Famiglie del fornitore (2026-11-20).

Le famiglie in Odoo sono nate dalle inserzioni Amazon, che spesso raggruppano
male: la stessa canna in 11 prodotti separati (Whiplash8), oppure un solo
prodotto con 8 esche diverse ("Berkley PowerBait"), o le linee Flex Carp,
Coarse, Pike… come varianti di un unico filo.

Il catalogo del fornitore dice qual è la famiglia di ogni articolo (Pure
Fishing: "Master code" + "Master Description"). L'arricchimento la salva
sulla VARIANTE (ke_supplier_family_ref / ke_supplier_family_name): sulla
variante e non sul prodotto perché oggi un prodotto Odoo può contenere
varianti di famiglie diverse.

Proposte (ke.product.family.proposal), una per famiglia del fornitore le cui
varianti in Odoo non stanno tutte in un prodotto solo, da sole:
- Unisci: le varianti sono sparse su più prodotti Odoo;
- Separa: stanno in un prodotto che contiene anche altre famiglie;
- Riorganizza: tutte e due le cose.
Prodotto di destinazione proposto: tra quelli che ne contengono le varianti,
quello dove questa famiglia è la principale (più varianti); un prodotto va a
una sola famiglia, le altre ne avranno uno nuovo.

"Applica" sposta le varianti (models/product_family_move.py), una proposta
alla volta e per intero o niente.

Stesso nome (2026-12-23): dove il fornitore non dice la famiglia (Amazon, listini Lineaeffe, Tubertini,
Seika, Trabucco; Pure Fishing senza "Master code") ogni colore o misura è un prodotto. Tra i prodotti in
vendita senza famiglia del fornitore, quelli della stessa marca con lo stesso nome a parte colore, peso,
misura (family_by_name.py) diventano una proposta "Unisci" con origine "Stesso nome": il nome della
famiglia è la parte che non cambia, ogni variante prende la parte che cambia ("34GR COL TOFU").
"""
import json
from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError


class ProductProduct(models.Model):
    _inherit = 'product.product'

    ke_supplier_family_ref = fields.Char(
        'Codice famiglia fornitore', index=True, copy=False,
        help='Codice della famiglia a cui l\'articolo appartiene nel catalogo del fornitore '
             '(Pure Fishing: "Master code"). Scritto dall\'arricchimento.')
    ke_supplier_family_name = fields.Char(
        'Famiglia fornitore', copy=False,
        help='Nome della famiglia nel catalogo del fornitore (Pure Fishing: "Master Description").')
    # Codice dell'articolo presso il fornitore (2026-11-20), per variante: il codice Odoo è lo SKU Amazon
    # ripulito (es. TUB-20181) e non coincide col codice del file (20181XX). Dal secondo import l'abbinamento
    # passa da qui. "Fornitore" = etichetta del preset (il prefisso, es. "TUB-"): codici uguali di fornitori
    # diversi restano distinti.
    ke_supplier_code = fields.Char('Codice fornitore (variante)', index=True, copy=False)
    ke_supplier_tag = fields.Char('Fornitore (etichetta)', index=True, copy=False,
                                  help='Prefisso o nome del preset di import che ha scritto il codice fornitore.')


KINDS = [('merge', 'Unisci'), ('split', 'Separa'), ('both', 'Riorganizza')]
SOURCES = [('supplier', 'Codice del fornitore'), ('name', 'Stesso nome')]


class ProductFamilyProposal(models.Model):
    _name = 'ke.product.family.proposal'
    _description = 'Proposta di famiglia'
    _order = 'certain, brand_id, name, id'

    name = fields.Char('Famiglia', readonly=True)
    family_ref = fields.Char('Codice famiglia', readonly=True, index=True)
    source = fields.Selection(SOURCES, string='Origine', default='supplier', required=True, readonly=True,
                              index=True, help='Codice del fornitore: la famiglia del catalogo del fornitore. '
                                               'Stesso nome: prodotti della stessa marca con lo stesso nome a '
                                               'parte colore, peso o misura (da controllare).')
    # Stesso nome: {id variante: nome della variante nella famiglia}, la parte del nome che cambia.
    variant_labels = fields.Text('Nomi delle varianti', readonly=True)
    labels_preview = fields.Text('Come si chiameranno le varianti', compute='_compute_labels_preview')
    brand_id = fields.Many2one('ke.product.brand', 'Marca', readonly=True)
    kind = fields.Selection(KINDS, string='Cosa fare', readonly=True)
    variant_ids = fields.Many2many(
        'product.product', 'ke_family_proposal_variant_rel', 'proposal_id', 'product_id',
        string='Varianti della famiglia', readonly=True)
    tmpl_ids = fields.Many2many(
        'product.template', 'ke_family_proposal_tmpl_rel', 'proposal_id', 'tmpl_id',
        string='Prodotti dove sono oggi', readonly=True)
    target_tmpl_id = fields.Many2one(
        'product.template', 'Prodotto di destinazione', readonly=True,
        help='Prodotto che diventerebbe la famiglia. Vuoto: un prodotto nuovo (tutti i prodotti attuali '
             'sono già la famiglia principale di un\'altra famiglia del fornitore).')
    variant_count = fields.Integer('Varianti', readonly=True)
    tmpl_count = fields.Integer('Prodotti', readonly=True)
    summary = fields.Char('In breve', readonly=True)
    warnings = fields.Text('Da sapere', readonly=True)
    certain = fields.Boolean('Senza avvisi', readonly=True)
    state = fields.Selection([('pending', 'Da valutare'), ('applied', 'Applicata'), ('discarded', 'Scartata')],
                             string='Stato', default='pending', required=True, index=True)
    apply_error = fields.Char('Errore', readonly=True, help='Motivo per cui "Applica" non è riuscito.')

    @api.depends('variant_labels', 'variant_ids')
    def _compute_labels_preview(self):
        for rec in self:
            labels = json.loads(rec.variant_labels or '{}')
            rec.labels_preview = '\n'.join(
                f'{v.default_code or v.display_name}  →  {labels[str(v.id)]}'
                for v in rec.variant_ids if str(v.id) in labels) or False

    def action_apply(self):
        """
        Applica le proposte scelte, una per volta e ognuna per intero o niente (savepoint). Prima controlla che
        la famiglia sia ancora com'era quando è stata proposta: se no, chiede di ricalcolare.
        """
        todo = self.filtered(lambda p: p.state == 'pending')
        if len(todo) > self._BACKGROUND_FROM and not self.env.context.get('ke_family_foreground'):
            return todo._apply_in_background()
        from .product_family_move import QUIET
        self = self.with_context(**QUIET)
        todo = todo.with_context(**QUIET)
        done, errors = 0, []
        batch = self.env.context.get('ke_family_commit')
        for rec_id in todo.ids:
            # Una proposta per volta, senza prefetch delle altre (2026-11-20): con 2.000 proposte nello stesso
            # recordset e la cache mai svuotata ogni proposta rileggeva tutto il già caricato (da 1 a 12 s l'una).
            rec = self.browse(rec_id)
            Tmpl = self.env['product.template']
            label = rec.name or rec.family_ref
            if rec.source == 'name':
                # Stesso nome: i prodotti ci sono ancora tutti e hanno le stesse varianti.
                alive = rec.tmpl_ids.filtered('active')
                current = alive.product_variant_ids if alive == rec.tmpl_ids else self.env['product.product']
            else:
                current = self.env['product.product'].search([('ke_supplier_family_ref', '=', rec.family_ref),
                                                             ('product_tmpl_id.active', '=', True)])
            if current != rec.variant_ids or (rec.target_tmpl_id and not rec.target_tmpl_id.active):
                errors.append(f'{label}: le varianti sono cambiate dal calcolo, premi "Calcola proposte"')
                continue
            brand = rec.brand_id.name if rec.brand_id else ''
            name = rec.name if not brand or rec.name.lower().startswith(brand.lower()) else f'{brand} {rec.name}'
            try:
                with self.env.cr.savepoint():
                    if rec.source == 'name':
                        target = rec._apply_by_name(name)
                    else:
                        target = Tmpl.ke_family_move(rec.variant_ids, rec.target_tmpl_id, name=name,
                                                     family_name=rec.name)
                        target.ke_apply_supplier_names()
                    rec.write({'state': 'applied', 'target_tmpl_id': target.id})
                done += 1
            except Exception as exc:   # noqa: BLE001 — una proposta che fallisce non ferma le altre
                errors.append(f'{label}: {exc}')
                rec.write({'apply_error': str(exc)[:500]})
            if batch:
                self.env.cr.commit()
                self.env.invalidate_all()
        message = f'{done} famiglie sistemate.' + (' Non applicate: ' + ' | '.join(errors[:10]) if errors else '')
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': 'Proposte di famiglia', 'type': 'warning' if errors else 'success',
                           'sticky': bool(errors), 'message': message,
                           'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}}}

    # Oltre questo numero di proposte "Applica" gira in background, con un salvataggio dopo ogni proposta
    # (2.189 proposte sulla copia di produzione: in una richiesta sola andrebbe in timeout).
    _BACKGROUND_FROM = 30

    def _apply_in_background(self):
        import threading
        import odoo
        from odoo.modules.registry import Registry
        ids, dbname, uid, context = self.ids, self.env.cr.dbname, self.env.uid, dict(self.env.context)

        def run():
            with Registry(dbname).cursor() as cr:
                env = odoo.api.Environment(cr, uid, dict(context, ke_family_foreground=True, ke_family_commit=True))
                try:
                    env['ke.product.family.proposal'].browse(ids).exists().action_apply()
                    cr.commit()
                except Exception:   # noqa: BLE001
                    cr.rollback()
                    import logging
                    logging.getLogger(__name__).exception('Applicazione proposte di famiglia in background fallita')

        threading.Thread(target=run, daemon=True, name='ke_family_apply').start()
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': 'Proposte di famiglia', 'type': 'info', 'sticky': True,
                           'message': f'{len(ids)} proposte in applicazione in background (circa un secondo l\'una). '
                                      'Ricarica la lista per vedere quelle già "Applicate"; eventuali errori nella '
                                      'colonna "Errore".'}}

    def _apply_by_name(self, name):
        """Stesso nome: varianti con la parte del nome che cambia; la famiglia prende il nome comune in ogni lingua."""
        labels = {int(k): v for k, v in json.loads(self.variant_labels or '{}').items()}
        Tmpl = self.env['product.template']
        target = Tmpl.ke_family_move(self.variant_ids, self.target_tmpl_id, name=name, chosen_labels=labels)
        # Un codice famiglia comune: con i codici diversi ricavati dall'import il calcolo dopo proporrebbe di separarle.
        self.variant_ids.filtered(lambda v: not v.ke_supplier_family_ref or v.ke_supplier_family_ref.startswith(
            self._NAME_REFS)).write({'ke_supplier_family_ref': self.family_ref})
        for lang in self.env['res.lang'].search([('active', '=', True)]).mapped('code'):
            if target.with_context(lang=lang).name != name:
                target.with_context(lang=lang).name = name
        self._attributes_from_specs(target, {self.env['product.product'].browse(k): v for k, v in labels.items()})
        return target

    @api.model
    def _attributes_from_specs(self, target, labels=None):
        """
        Un attributo per specifica (Peso, Colore…) al posto di "Variante" con la parte del nome (2026-12-23, chiesto
        dall'utente su Genzai Jig: "grammi e colore si possono separare"), se le specifiche delle varianti le
        distinguono tutte. Se non bastano, il colore delle varianti che non ce l'hanno si prende dalla parte del nome
        che cambia, tolte misure e codice colore (Otsune "CM11,50 GR31 C.070 GLOW.YELLOW" → "GLOW.YELLOW"; fonte
        "Nome della variante", sotto fornitore e manuale), e si riprova. Se ancora no, restano i nomi di prima.
        """
        if self._try_spec_attributes(target):
            return True
        if not labels:
            return False
        from ..family_by_name import color_from_label
        from ..spec_rules import SPEC_KEYS
        values = target._ke_variant_spec_values()
        colors = {v: color_from_label(labels.get(v)) for v in target.product_variant_ids
                  if not (values.get(v) or {}).get('color')}
        if not colors or not all(colors.values()):
            return False
        try:
            with self.env.cr.savepoint():
                key = self.env['ke.product.spec.key'].sudo()._ensure('color', SPEC_KEYS['color'][1], SPEC_KEYS['color'][0])
                langs = sorted(self.env['res.lang'].search([]).mapped('code'), key=lambda l: (l == 'en_US', l))
                for variant, color in colors.items():
                    for lang in langs:
                        target._ke_set_specs({key: color}, 'name', lang, variant=variant)
                if not self._try_spec_attributes(target):
                    raise UserError('colori dal nome: le varianti restano uguali')
        except UserError:
            return False
        return True

    @api.model
    def _try_spec_attributes(self, target):
        from .product_family_attributes import variant_specs
        codes = target._ke_pick_label_keys(variant_specs(target._ke_variant_spec_values()))
        if not codes:
            return False
        try:
            with self.env.cr.savepoint():
                target.ke_apply_variant_attributes(codes)
        except UserError:
            return False
        return True

    def action_discard(self):
        self.filtered(lambda p: p.state == 'pending').write({'state': 'discarded'})
        return True

    def action_restore(self):
        self.filtered(lambda p: p.state == 'discarded').write({'state': 'pending'})
        return True

    # ------------------------------------------------------------------
    # Generazione
    # ------------------------------------------------------------------

    def action_propose_all(self):
        # Niente @api.model: il bottone nell'intestazione della lista passa gli id selezionati.
        self = self.browse()
        created = self.propose()
        action = self.env['ir.actions.act_window']._for_xml_id('ke_product_catalog.action_ke_family_proposal')
        action['name'] = f'Proposte di famiglia ({created} da valutare)'
        return action

    @api.model
    def _load(self):
        """
        Varianti attive dei prodotti attivi: famiglia del fornitore per variante e, per ogni prodotto
        coinvolto, tutte le sue varianti (anche quelle senza famiglia del fornitore).
        """
        self.env.flush_all()   # la query legge il database: prima le modifiche ancora in memoria
        cr = self.env.cr
        cr.execute("""
            SELECT pp.id, pp.product_tmpl_id, pp.ke_supplier_family_ref, pp.ke_supplier_family_name
              FROM product_product pp
              JOIN product_template pt ON pt.id = pp.product_tmpl_id
             WHERE pp.active AND pt.active
               AND pp.product_tmpl_id IN (
                    SELECT p2.product_tmpl_id FROM product_product p2
                     WHERE p2.active AND COALESCE(p2.ke_supplier_family_ref, '') != '')
        """)
        return cr.fetchall()

    @api.model
    def propose(self):
        """Ricalcola le proposte da valutare (applicate e scartate restano). Ritorna quante ne crea."""
        rows = self._load()
        fam_variants = defaultdict(list)                       # famiglia → varianti
        fam_name = {}
        tmpl_fams = defaultdict(lambda: defaultdict(int))     # prodotto → famiglia → n varianti
        tmpl_loose = defaultdict(int)                          # prodotto → varianti senza famiglia
        for vid, tid, ref, name in rows:
            ref = (ref or '').strip()
            if not ref:
                tmpl_loose[tid] += 1
                continue
            fam_variants[ref].append((vid, tid))
            fam_name.setdefault(ref, name or ref)
            tmpl_fams[tid][ref] += 1

        # Ogni prodotto va alla famiglia che ne ha più varianti (a parità, codice più basso).
        owner = {tid: max(sorted(fams), key=lambda r: fams[r]) for tid, fams in tmpl_fams.items()}

        decided = {(p.family_ref, frozenset(p.variant_ids.ids)) for p in self.search(
            [('state', '=', 'discarded')])}
        self.search([('state', '=', 'pending')]).unlink()

        Tmpl = self.env['product.template'].with_context(active_test=False)
        vals = []
        for ref, items in fam_variants.items():
            tids = sorted({tid for _vid, tid in items})
            mixed = [tid for tid in tids if len(tmpl_fams[tid]) > 1]
            if len(tids) == 1 and not mixed:
                continue
            variant_ids = [vid for vid, _tid in items]
            if (ref, frozenset(variant_ids)) in decided:
                continue                        # scartata e niente è cambiato
            kind = 'merge' if not mixed else ('split' if len(tids) == 1 else 'both')
            mine = [tid for tid in tids if owner[tid] == ref]
            target = max(mine, key=lambda t: (tmpl_fams[t][ref], -t)) if mine else False
            templates = Tmpl.browse(tids)
            warnings = self._warnings(ref, templates, target, tmpl_fams, tmpl_loose)
            brand = templates.filtered(lambda t: 'ke_brand_id' in t._fields and t.ke_brand_id)[:1]
            vals.append({
                'name': fam_name[ref], 'family_ref': ref, 'kind': kind,
                'brand_id': brand.ke_brand_id.id if brand else False,
                'variant_ids': [(6, 0, variant_ids)], 'tmpl_ids': [(6, 0, tids)],
                'target_tmpl_id': target, 'variant_count': len(variant_ids), 'tmpl_count': len(tids),
                'summary': self._summary(kind, len(variant_ids), tids, mixed, tmpl_fams, ref),
                'warnings': '\n'.join(warnings) or False, 'certain': not warnings,
            })
        vals += self._propose_by_name(decided)
        self.create(vals)
        return len(vals)

    # Codici famiglia che l'import dei listini ricava dal nome (catalog_create): non sono una famiglia del fornitore.
    _NAME_REFS = ('N:', 'L:')

    @api.model
    def _load_by_name(self):
        """
        Prodotti semplici in vendita senza famiglia del fornitore (o con una ricavata dal nome dall'import):
        [(id, nome, marca, codice)] e {prodotto: [variante]}. Solo semplici (deciso con l'utente il 2026-12-23):
        le famiglie che ci sono già, anche quelle di Amazon, non si toccano.
        """
        self.env.flush_all()
        cr = self.env.cr
        lang = self.env.lang or 'en_US'
        cr.execute("""
            SELECT pt.id, COALESCE(pt.name->>%s, pt.name->>'en_US'), b.name,
                   (SELECT min(pp.default_code) FROM product_product pp
                     WHERE pp.product_tmpl_id = pt.id AND pp.active)
              FROM product_template pt
              LEFT JOIN ke_product_brand b ON b.id = pt.ke_brand_id
             WHERE pt.active AND pt.sale_ok
               AND pt.id IN (
                    SELECT p2.product_tmpl_id FROM product_product p2 WHERE p2.active GROUP BY 1
                    HAVING count(*) = 1 AND NOT bool_or(COALESCE(p2.ke_supplier_family_ref, '') != ''
                           AND p2.ke_supplier_family_ref NOT LIKE 'N:%%' AND p2.ke_supplier_family_ref NOT LIKE 'L:%%'))
        """, [lang])
        products = cr.fetchall()
        cr.execute("""
            SELECT pp.id, pp.product_tmpl_id FROM product_product pp
              JOIN product_template pt ON pt.id = pp.product_tmpl_id
             WHERE pp.active AND pt.active AND pt.sale_ok ORDER BY pp.id
        """)
        variants = defaultdict(list)
        for vid, tid in cr.fetchall():
            variants[tid].append(vid)
        return products, variants

    @api.model
    def _propose_by_name(self, decided):
        """Proposte "Stesso nome" (valori da creare). decided: (codice, varianti) scartate."""
        from ..family_by_name import group_by_name
        products, variants = self._load_by_name()
        items = [{'id': tid, 'name': name, 'brand': brand, 'code': code}
                 for tid, name, brand, code in products if variants.get(tid)]
        Tmpl = self.env['product.template'].with_context(active_test=False)
        brands = {b.name: b.id for b in self.env['ke.product.brand'].with_context(active_test=False).search([])}
        vals = []
        for group in group_by_name(items):
            tids = sorted(group['ids'])
            variant_ids = [vid for tid in tids for vid in variants[tid]]
            ref = f"N:{group['brand'].casefold()}:{group['key']}"
            if (ref, frozenset(variant_ids)) in decided:
                continue
            templates = Tmpl.browse(tids)
            target = self._name_target(templates)
            labels = self._name_labels(templates, group['labels'])
            warnings = self._name_warnings(group, templates, target, labels)
            vals.append({
                'name': group['name'], 'family_ref': ref, 'kind': 'merge', 'source': 'name',
                'brand_id': brands.get(group['brand'], False),
                'variant_ids': [(6, 0, variant_ids)], 'tmpl_ids': [(6, 0, tids)],
                'target_tmpl_id': target.id, 'variant_count': len(variant_ids), 'tmpl_count': len(tids),
                'summary': f'{len(tids)} prodotti con lo stesso nome a parte colore o misura: unirli in uno',
                'variant_labels': json.dumps({str(k): v for k, v in labels.items()}, ensure_ascii=False),
                'warnings': '\n'.join(warnings) or False, 'certain': not warnings,
            })
        return vals

    @api.model
    def _name_target(self, templates):
        """Il prodotto che diventa la famiglia: già sul sito, poi con più varianti, poi il più vecchio."""
        Tmpl = self.env['product.template']
        usable = templates.filtered(lambda t: len(Tmpl._ke_variant_lines(t)) <= 1 and not t.has_dynamic_attributes())
        if not usable:
            return Tmpl
        on_site = 'ps_product_id' in templates._fields
        return max(usable, key=lambda t: (bool(on_site and t.ps_product_id), len(t.product_variant_ids), -t.id))

    @api.model
    def _name_labels(self, templates, by_tmpl):
        """Nome di ogni variante: la parte del nome del prodotto che cambia, più la sua variante se ne ha più d'una."""
        Tmpl = self.env['product.template']
        out = {}
        for tmpl in templates:
            label = by_tmpl.get(tmpl.id) or ''
            for variant in tmpl.product_variant_ids:
                if len(tmpl.product_variant_ids) > 1:
                    own = Tmpl._ke_variant_label(variant)
                    out[variant.id] = f'{label} – {own}' if label else own
                else:
                    out[variant.id] = label or variant.default_code or f'#{variant.id}'
        return out

    @api.model
    def _name_warnings(self, group, templates, target, labels):
        out = []
        if not group['codes_alike']:
            out.append('Codici diversi tra loro: controlla che sia davvero lo stesso modello')
        names = defaultdict(int)
        for label in labels.values():
            names[label.casefold()] += 1
        twins = [label for label in dict.fromkeys(labels.values()) if names[label.casefold()] > 1]
        if twins:
            out.append('Stesso nome di variante, forse doppioni: ' + ', '.join(f'"{t}"' for t in twins[:5]))
        if 'x_amazon_parent_asin' in templates._fields:
            parents = sorted({t.x_amazon_parent_asin for t in templates if t.x_amazon_parent_asin})
            if len(parents) > 1:
                out.append(f'Su Amazon sono {len(parents)} famiglie diverse ({", ".join(parents[:5])}): '
                           'le inserzioni restano come sono, cambia solo Odoo')
        if 'ps_product_id' in templates._fields:
            gone = [t for t in templates if t != target and t.ps_product_id]
            if gone:
                out.append('Già su PrestaShop, verrebbero archiviati: ' + ', '.join(f'"{t.name}"' for t in gone[:5]))
        if not target:
            out.append('Nessun prodotto attuale può fare da famiglia: diventerebbe un prodotto nuovo')
        return out

    @api.model
    def _summary(self, kind, n_variants, tids, mixed, tmpl_fams, ref):
        if kind == 'merge':
            return f'{n_variants} varianti sparse su {len(tids)} prodotti: unirle in uno'
        others = sum(len(tmpl_fams[t]) - 1 for t in mixed)
        if kind == 'split':
            return f'{n_variants} varianti dentro un prodotto con altre {others} famiglie: separarle'
        return (f'{n_variants} varianti su {len(tids)} prodotti, {len(mixed)} dei quali con altre famiglie: '
                f'riunirle in un prodotto solo')

    @api.model
    def _warnings(self, ref, templates, target, tmpl_fams, tmpl_loose):
        out = []
        loose = [t for t in templates if tmpl_loose.get(t.id)]
        if loose:
            out.append('Varianti che non sono nel file del fornitore (restano dove sono): ' + ', '.join(
                f'{tmpl_loose[t.id]} in "{t.name}"' for t in loose[:5]))
        if 'x_amazon_parent_asin' in templates._fields:
            parents = sorted({t.x_amazon_parent_asin for t in templates if t.x_amazon_parent_asin})
            if len(parents) > 1:
                out.append(f'Su Amazon sono {len(parents)} famiglie diverse ({", ".join(parents[:5])}): '
                           'le inserzioni restano come sono, cambia solo Odoo')
        if 'ps_product_id' in templates._fields:
            # Prodotti che si svuoterebbero (tutte le loro varianti sono di questa famiglia) già sul sito.
            gone = [t for t in templates if t.id != target and t.ps_product_id
                    and set(tmpl_fams[t.id]) == {ref} and not tmpl_loose.get(t.id)]
            if gone:
                out.append('Già su PrestaShop, verrebbero archiviati: ' + ', '.join(f'"{t.name}"' for t in gone[:5]))
        if not target:
            out.append('Nessun prodotto attuale è libero: la famiglia diventerebbe un prodotto nuovo')
        return out


class ProductFamilyNamesWizard(models.TransientModel):
    _name = 'ke.product.family.names.wizard'
    _description = 'Nomi dal catalogo fornitore'

    scope = fields.Selection([('selected', 'Prodotti selezionati'), ('all', 'Tutti i prodotti con famiglia del fornitore')],
                             string='Prodotti', default='all', required=True)
    # Salvati qui (2026-12-19): quando la finestra si riapre col resoconto il browser manda come active_ids l'id della
    # procedura guidata, e "Avvia" dopo "Solo verifica" lavorava sul prodotto con quell'id.
    product_tmpl_ids = fields.Many2many('product.template', string='Selezione', readonly=True)
    product_count = fields.Integer('Prodotti selezionati', readonly=True)
    rename_product = fields.Boolean('Nome del prodotto', default=True,
                                    help='In ogni lingua: marca + famiglia del fornitore + tipo (come sul sito).')
    rename_variants = fields.Boolean('Nomi delle varianti', default=True,
                                     help='Le specifiche che distinguono le varianti (es. "0,30 mm").')
    dry_run = fields.Boolean('Solo verifica', default=True)
    result = fields.Text('Resoconto', readonly=True)

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        if self.env.context.get('active_model') == 'product.template' and self.env.context.get('active_ids'):
            ids = self.env.context['active_ids']
            vals.update(scope='selected', product_count=len(ids), product_tmpl_ids=[(6, 0, ids)])
        return vals

    def action_run(self):
        self.ensure_one()
        Tmpl = self.env['product.template']
        if self.scope == 'selected':
            templates = self.product_tmpl_ids
        else:
            self.env.flush_all()
            self.env.cr.execute("""SELECT DISTINCT product_tmpl_id FROM product_product
                                    WHERE active AND COALESCE(ke_supplier_family_ref, '') != ''""")
            templates = Tmpl.browse([r[0] for r in self.env.cr.fetchall()])
        if len(templates) > self._BACKGROUND_FROM and not self.dry_run \
                and not self.env.context.get('ke_family_foreground'):
            return self._run_in_background(templates.ids)
        lines = self._apply_names(templates.ids)
        head =('SOLO VERIFICA — nessuna modifica. ' if self.dry_run else '') + \
            f'{len(lines)} prodotti {"da cambiare" if self.dry_run else "cambiati"} su {len(templates)}.'
        self.result = '\n'.join([head, ''] + lines)
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new'}

    # Oltre questo numero di prodotti i nomi si applicano in background (a blocchi, un salvataggio per blocco).
    _BACKGROUND_FROM = 300
    _CHUNK = 100

    def _apply_names(self, tmpl_ids):
        """A blocchi, svuotando la cache tra un blocco e l'altro (con migliaia di prodotti rallentava tutto)."""
        from .product_family_move import QUIET
        Tmpl = self.env['product.template'].with_context(**QUIET)
        commit = self.env.context.get('ke_family_commit')
        lines = []
        for start in range(0, len(tmpl_ids), self._CHUNK):
            lines += Tmpl.browse(tmpl_ids[start:start + self._CHUNK]).ke_apply_supplier_names(
                self.rename_product, self.rename_variants, self.dry_run)
            self.env.flush_all()
            if commit:
                self.env.cr.commit()
            self.env.invalidate_all()
        return lines

    def _run_in_background(self, tmpl_ids):
        import logging
        import threading
        import odoo
        from odoo.modules.registry import Registry
        dbname, uid, context = self.env.cr.dbname, self.env.uid, dict(self.env.context)
        # La procedura guidata non è ancora salvata quando parte il thread: gli passo le scelte, non l'id.
        flags = {'scope': self.scope, 'rename_product': self.rename_product,
                 'rename_variants': self.rename_variants, 'dry_run': False}

        def run():
            with Registry(dbname).cursor() as cr:
                env = odoo.api.Environment(cr, uid, dict(context, ke_family_foreground=True, ke_family_commit=True))
                try:
                    lines = env[self._name].new(flags)._apply_names(tmpl_ids)
                    logging.getLogger(__name__).info('Nomi dal catalogo fornitore: %s prodotti cambiati su %s',
                                                     len(lines), len(tmpl_ids))
                    cr.commit()
                except Exception:   # noqa: BLE001
                    cr.rollback()
                    logging.getLogger(__name__).exception('Nomi dal catalogo fornitore in background falliti')

        threading.Thread(target=run, daemon=True, name='ke_family_names').start()
        self.result = (f'{len(tmpl_ids)} prodotti in lavorazione in background (pochi minuti). Chiudi pure: '
                       'i nomi compaiono sui prodotti man mano che i blocchi sono salvati.')
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new'}
