"""
Testi della pagina prodotto sul sito (2026-11-11, chiesto dall'utente): nome
breve (H1, "Titolo della pagina"), meta title ("Titolo su Google"), meta description, URL, descrizione breve e completa,
separati dai testi Amazon (titoli lunghi pensati per la ricerca su Amazon).
Traducibili, indipendenti dal negozio (li usa ke_prestashop_sync, li potrà
usare un altro e-commerce). Per le famiglie stanno sul prodotto (template):
sul sito la famiglia è un solo prodotto con combinazioni.

"Proponi testi sito" compila solo i campi vuoti dal nome e dalla
descrizione di vendita (per i prodotti Amazon: titolo, descrizione e punti
elenco); mai sovrascritto un testo scritto a mano.
"""
import html
import re
import unicodedata

from odoo import api, fields, models
from odoo.exceptions import UserError

META_TITLE_MAX = 60
META_DESCRIPTION_MAX = 160
WEB_NAME_MAX = 70
# Limite predefinito della descrizione breve su PrestaShop 8 (PS_PRODUCT_SHORT_DESC_LIMIT).
SHORT_DESCRIPTION_MAX = 800

# Dove tagliare un titolo Amazon per avere marca + modello.
_NAME_CUT = re.compile(r'\s*(?:,|\s[–—-]\s|\s\|\s|\(|:)\s*')


def _plain(text):
    """Testo senza HTML, spazi normalizzati."""
    text = re.sub(r'<\s*(br|/p|/li|/div)\s*/?>', '\n', text or '', flags=re.I)
    text = html.unescape(re.sub(r'<[^>]+>', ' ', text))
    return re.sub(r'[ \t]+', ' ', re.sub(r'\s*\n\s*', '\n', text)).strip()


def _cut(text, limit):
    """Taglia a fine parola entro 'limit' caratteri."""
    text = (text or '').strip()
    if len(text) <= limit:
        return text
    cut = text[:limit + 1].rsplit(' ', 1)[0].rstrip(' ,;:–-')
    return cut or text[:limit]


def _summary(text, limit):
    """Testo per la meta description: maiuscola iniziale, chiude a fine frase se possibile, altrimenti con "…"."""
    text = re.sub(r'\s+', ' ', text or '').strip()
    text = text[:1].upper() + text[1:]
    if len(text) <= limit:
        return text
    head = text[:limit]
    end = max(head.rfind('. '), head.rfind('! '), head.rfind('? '))
    if end >= limit // 2:
        return head[:end + 1]
    return _cut(text, limit - 1) + '…'


def html_text_len(value):
    """
    Caratteri del testo senza tag e senza a capo, contati come PrestaShop 8 conta il limite della
    descrizione breve (Product::validateField: strip_tags, entità non decodificate).
    """
    return len(re.sub(r'[\r\n]', '', re.sub(r'<[^>]*>', '', value or '')))


def _esc(text):
    return html.escape(text, quote=False)


def short_name(name):
    """Marca + modello dal titolo: fino alla prima virgola, trattino, barra o parentesi."""
    name = (name or '').strip()
    first = _NAME_CUT.split(name, maxsplit=1)[0].strip()
    if len(first) < 8:  # taglio troppo corto ("DAM - …"): si tiene il titolo
        first = name
    return _cut(first, WEB_NAME_MAX)


def slugify(text):
    text = unicodedata.normalize('NFKD', (text or '').lower()).encode('ascii', 'ignore').decode('ascii')
    text = re.sub(r'[^a-z0-9]+', '-', text).strip('-')
    return text[:128] or 'prodotto'


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    ke_web_name = fields.Char(
        'Titolo della pagina', translate=True,
        help='Titolo grande in cima alla pagina prodotto (H1) e nome nelle liste del sito. Vuoto: nome '
             'composto dal catalogo fornitore, altrimenti nome del prodotto.')
    # "Titolo su Google" (2026-12-22): il nome "Meta title" faceva pensare al titolo della pagina.
    ke_web_meta_title = fields.Char(
        'Titolo su Google', translate=True,
        help=f'Meta title: titolo nei risultati di Google e nella linguetta del browser, non compare nella '
             f'pagina. Consigliati {META_TITLE_MAX} caratteri al massimo.')
    ke_web_meta_description = fields.Text(
        'Meta description', translate=True,
        help=f'Testo sotto il titolo nei risultati di Google. Consigliati {META_DESCRIPTION_MAX} caratteri al massimo.')
    ke_web_slug = fields.Char(
        'URL (slug)', translate=True,
        help='Parte finale dell\'indirizzo della pagina, es. "dam-quick-1". Vuoto: dal nome sul sito.')
    ke_web_short_description = fields.Html(
        'Descrizione breve', translate=True,
        help='Riepilogo accanto alla foto (2–3 righe). Vuoto: descrizione di vendita.')
    ke_web_description = fields.Html('Descrizione', translate=True, help='Descrizione completa della pagina prodotto.')
    ke_web_meta_title_len = fields.Integer('Caratteri titolo su Google', compute='_compute_web_lengths')
    ke_web_meta_description_len = fields.Integer('Caratteri meta description', compute='_compute_web_lengths')
    ke_web_short_description_len = fields.Integer('Caratteri descrizione breve', compute='_compute_web_lengths')

    @api.depends('ke_web_meta_title', 'ke_web_meta_description', 'ke_web_short_description')
    def _compute_web_lengths(self):
        for tmpl in self:
            tmpl.ke_web_meta_title_len = len(tmpl.ke_web_meta_title or '')
            tmpl.ke_web_meta_description_len = len(tmpl.ke_web_meta_description or '')
            tmpl.ke_web_short_description_len = html_text_len(str(tmpl.ke_web_short_description or ''))

    @api.onchange('ke_web_name')
    def _onchange_ke_web_name(self):
        if self.ke_web_name and not self.ke_web_slug:
            self.ke_web_slug = slugify(self.ke_web_name)

    def _ke_supplier_web_source(self):
        """(testo, punti) del catalogo fornitore nella lingua del contesto, se la lingua li ha; altrimenti None."""
        if 'ke_supplier_copy' not in self._fields:
            return None
        lang = self.env.lang or 'en_US'
        raw = self._ke_raw(['ke_supplier_copy', 'ke_supplier_bullets'])
        copy = (raw['ke_supplier_copy'] or {}).get(lang) or ''
        bullets = (raw['ke_supplier_bullets'] or {}).get(lang) or ''
        if not (copy.strip() or bullets.strip()):
            return None
        items = [b.strip(' -•·') for b in bullets.split('\n') if b.strip(' -•·')]
        return copy.strip(), [b[:1].upper() + b[1:] for b in items]

    def _ke_web_proposal(self, empty=None):
        """
        Valori proposti per i campi vuoti (nella lingua del contesto): dal
        testo del catalogo fornitore se la lingua ce l'ha (2026-11-17, più
        accurato), altrimenti dalla descrizione di vendita.
        """
        self.ensure_one()
        supplier = self._ke_supplier_web_source()
        if supplier:
            body, bullets = supplier
            plain = (body + ' ' + ' '.join(bullets)).strip()
        else:
            source = self.description_sale or ''
            plain = _plain(source)
            # Un punto elenco Amazon può contenere più righe: una voce per riga.
            bullets = [line.strip(' -•·') for b in re.findall(r'<li[^>]*>(.*?)</li>', source, flags=re.S | re.I)
                       for line in re.split(r'\n|\s*•\s*', _plain(b))]
            bullets = [b[:1].upper() + b[1:] for b in bullets if b]
            body = _plain(re.sub(r'<ul.*?</ul>', '', source, flags=re.S | re.I))
        # 'empty': campi da proporre (scelti per lingua da action_ke_web_propose);
        # None = quelli vuoti nella lingua del contesto.
        need = (lambda f: f in empty) if empty is not None else (lambda f: not _plain(str(self[f] or '')))
        supplier_name = (self._ke_supplier_site_name(self.env.lang or 'en_US')
                         if 'ke_supplier_name' in self._fields else '')
        name = (not need('ke_web_name') and self.ke_web_name) or supplier_name or short_name(self.name)
        brand = self.ke_brand_id.name if 'ke_brand_id' in self._fields and self.ke_brand_id else ''
        vals = {}
        if need('ke_web_name'):
            vals['ke_web_name'] = name
        if need('ke_web_meta_title'):
            title = name if not brand or brand.lower() in name.lower() else f'{name} | {brand}'
            vals['ke_web_meta_title'] = _cut(title, META_TITLE_MAX)
        if need('ke_web_meta_description') and (body or bullets or plain):
            vals['ke_web_meta_description'] = _summary(body or ' '.join(bullets) or plain, META_DESCRIPTION_MAX)
        if need('ke_web_slug'):
            vals['ke_web_slug'] = slugify(name)
        if need('ke_web_short_description') and (bullets or body):
            vals['ke_web_short_description'] = (
                '<ul>' + ''.join(f'<li>{_esc(b)}</li>' for b in bullets[:3]) + '</ul>' if bullets
                else f'<p>{_esc(_cut(body, 300))}</p>')
        if need('ke_web_description') and plain:
            paragraphs = ''.join(f'<p>{_esc(p)}</p>' for p in body.split('\n') if p.strip())
            items = ''.join(f'<li>{_esc(b)}</li>' for b in bullets)
            vals['ke_web_description'] = paragraphs + (f'<ul>{items}</ul>' if items else '')
        return vals

    def _ke_web_texts(self):
        """
        Testi per il sito, da usare negli export: i campi della scheda Sito web
        se compilati, altrimenti la proposta automatica (senza salvarla). Il
        nome resta quello del prodotto finché non si compila "Nome sul sito".
        """
        self.ensure_one()
        proposal = self._ke_web_proposal()

        def pick(field, html_field=False):
            value = self[field]
            if html_field and not _plain(value or ''):
                value = False
            return str(value or proposal.get(field) or '')

        supplier_name = (self._ke_supplier_site_name(self.env.lang or 'en_US')
                         if 'ke_supplier_name' in self._fields else '')
        return {
            'name': self.ke_web_name or supplier_name or self.name or '',
            'slug': pick('ke_web_slug') or slugify(self.ke_web_name or supplier_name or short_name(self.name)),
            'meta_title': pick('ke_web_meta_title'),
            'meta_description': pick('ke_web_meta_description'),
            'short_description': pick('ke_web_short_description', True),
            'description': pick('ke_web_description', True),
        }

    _KE_WEB_FIELDS = ['ke_web_name', 'ke_web_meta_title', 'ke_web_meta_description', 'ke_web_slug',
                      'ke_web_short_description', 'ke_web_description']

    def _ke_web_texts_lang(self, lang, primary):
        """
        Testi del sito in una lingua diversa dalla principale (export
        multilingua, 2026-11-13): solo quelli che la lingua ha di suo, scritti
        o proposti dal nome e dalla descrizione di quella lingua. Mai il
        ripiego di Odoo sulla lingua principale: un campo senza testo proprio
        manca dal risultato ({} se la lingua non ha niente) e il negozio usa
        quello della lingua principale.
        """
        self.ensure_one()
        sources = ['name', 'description_sale'] + (
            ['ke_supplier_copy', 'ke_supplier_bullets'] if 'ke_supplier_copy' in self._fields else [])
        raw = self._ke_raw(sources + self._KE_WEB_FIELDS)
        own = {f for f, values in raw.items() if self._ke_own(values, lang, primary)}
        # Nome composto dal fornitore: valido in ogni lingua (tipo tradotto).
        supplier_name = (self._ke_supplier_site_name(lang)
                         if 'ke_supplier_name' in self._fields and 'ke_web_name' not in own else '')
        if supplier_name:
            own.add('ke_supplier_name')
        if not own:
            return {}
        tmpl = self.with_context(lang=lang)
        # Si propone solo da una fonte propria della lingua: nome → nome sul
        # sito, meta title, URL; descrizione → meta description e descrizioni.
        empty = set()
        if own & {'name', 'ke_web_name', 'ke_supplier_name'}:
            empty |= {'ke_web_name', 'ke_web_meta_title', 'ke_web_slug'} - own
        if own & {'description_sale', 'ke_supplier_copy', 'ke_supplier_bullets'}:
            empty |= {'ke_web_meta_description', 'ke_web_short_description', 'ke_web_description'} - own
        proposal = tmpl._ke_web_proposal(empty=empty) if empty else {}

        def pick(field):
            if field in own:
                return str(tmpl[field] or '')
            return str(proposal.get(field) or '')

        name = (tmpl.ke_web_name if 'ke_web_name' in own else
                supplier_name or (tmpl.name if 'name' in own else '')) or ''
        texts = {
            'name': name,
            'slug': pick('ke_web_slug'),
            'meta_title': pick('ke_web_meta_title'),
            'meta_description': pick('ke_web_meta_description'),
            'short_description': pick('ke_web_short_description'),
            'description': pick('ke_web_description'),
        }
        return {k: v for k, v in texts.items() if _plain(v)}

    def _ke_web_langs(self):
        """Lingue attive da proporre: prima quella dell'utente, poi le altre; mai en_US (ripiego tecnico di Odoo)."""
        codes = self.env['res.lang'].search([('active', '=', True)]).mapped('code')
        first = self.env.lang or self.env.user.lang or 'it_IT'
        return [first] * (first in codes) + sorted(c for c in codes if c not in (first, 'en_US'))

    def _ke_raw(self, fields_):
        """Valori per lingua così come salvati (senza il ripiego di Odoo sulle lingue mancanti)."""
        self.env.flush_all()
        self.env.cr.execute(
            f'SELECT {", ".join(fields_)} FROM product_template WHERE id = %s', (self.id,))
        return dict(zip(fields_, (row or {} for row in self.env.cr.fetchone())))

    @staticmethod
    def _ke_own(values, lang, primary):
        """Testo proprio della lingua: presente, non vuoto e non la copia di quello della lingua principale."""
        value = (values or {}).get(lang)
        if not value or not _plain(str(value)):
            return False
        return lang == primary or value != (values or {}).get(primary)

    _KE_WEB_NAME_FIELDS = {'ke_web_name', 'ke_web_meta_title', 'ke_web_slug'}
    _KE_WEB_TEXT_FIELDS = {'ke_web_meta_description', 'ke_web_short_description', 'ke_web_description'}
    _KE_WEB_PROPOSE_MAX = 200

    def _ke_web_propose_values(self):
        """
        [(prodotto, lingua, {campo: testo})] da proporre, senza scrivere niente: i campi vuoti della scheda
        Sito web in ogni lingua attiva (2026-11-11: prima solo nella lingua dell'utente). Un campo che in
        una lingua è solo la copia di quello della lingua principale conta come vuoto.
        Ogni campo si propone solo da una fonte propria della lingua (2026-12-22, come _ke_web_texts_lang):
        nome → titolo della pagina, titolo su Google, URL; descrizione (di vendita o del fornitore) →
        meta description e descrizioni. Prima una lingua col solo nome tradotto riceveva le descrizioni dal
        ripiego di Odoo (en_US), che può essere in un'altra lingua.
        """
        langs = self._ke_web_langs()
        primary = langs[0] if langs else self.env.lang
        sources = ['name', 'description_sale'] + (
            ['ke_supplier_copy', 'ke_supplier_bullets'] if 'ke_supplier_copy' in self._fields else [])
        out = []
        for tmpl in self:
            raw = tmpl._ke_raw(sources + self._KE_WEB_FIELDS)
            for lang in langs:
                def own(field):
                    if self._ke_own(raw[field], lang, primary):
                        return True
                    # Prodotti creati senza lingua (import, azioni pianificate): i testi
                    # stanno solo nel ripiego en_US e valgono per la lingua principale.
                    return lang == primary and not (raw[field] or {}).get(lang) and bool(
                        _plain(str((raw[field] or {}).get('en_US') or '')))
                own_name = own('name') or bool('ke_supplier_name' in self._fields and tmpl.ke_supplier_name)
                own_text = any(own(f) for f in sources if f != 'name')
                empty = {f for f in self._KE_WEB_FIELDS if not own(f)}
                empty &= (self._KE_WEB_NAME_FIELDS if own_name else set()) | (
                    self._KE_WEB_TEXT_FIELDS if own_text else set())
                if not empty:
                    continue
                vals = tmpl.with_context(lang=lang)._ke_web_proposal(empty=empty)
                if vals:
                    out.append((tmpl, lang, vals))
        return out

    def action_ke_web_propose(self):
        """
        "Proponi testi sito": dal 2026-12-22 apre l'anteprima dei testi proposti, lingua per lingua; si
        salvano solo quelli spuntati, dopo averli corretti se serve. Prima scriveva subito.
        """
        if len(self) > self._KE_WEB_PROPOSE_MAX:
            raise UserError(f'Seleziona al massimo {self._KE_WEB_PROPOSE_MAX} prodotti per volta '
                            f'(selezionati: {len(self)}).')
        proposals = self._ke_web_propose_values()
        if not proposals:
            return {
                'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': 'Testi sito', 'type': 'info', 'sticky': False,
                           'message': 'Niente da proporre: i campi sono già compilati, o mancano nome e '
                                      'descrizione nella lingua.'},
            }
        wizard = self.env['ke.web.propose.wizard'].create({
            'product_count': len(self),
            'line_ids': self.env['ke.web.propose.wizard']._line_vals(proposals),
        })
        return {
            'type': 'ir.actions.act_window', 'name': 'Proponi testi sito',
            'res_model': 'ke.web.propose.wizard', 'res_id': wizard.id,
            'view_mode': 'form', 'target': 'new',
        }


class ProductProduct(models.Model):
    _inherit = 'product.product'

    def action_ke_web_propose(self):
        """La scheda Sito web compare anche nel modulo della variante (eredita quello del prodotto): testi del prodotto."""
        return self.product_tmpl_id.action_ke_web_propose()
