"""
Client per la WebService API di PrestaShop.

Autenticazione: HTTP Basic Auth con API key come username, password vuota.
Letture: output_format=JSON
Scritture: body XML (GET-then-PUT per aggiornamenti parziali).
"""

import logging
import re
import xml.etree.ElementTree as ET

import requests

from odoo.addons.ke_product_catalog.models.product_website import SHORT_DESCRIPTION_MAX, _plain, html_text_len

_log = logging.getLogger(__name__)


class PsResourceNotFound(requests.HTTPError):
    """La risorsa PrestaShop richiesta non esiste (HTTP 404).

    Tipicamente: un ps_product_id / ps_combination_id salvato in Odoo che punta
    a un prodotto cancellato su PrestaShop (link orfano).
    """


_PS_ORDER_STATES = {
    1: 'Awaiting check payment',
    2: 'Payment accepted',
    3: 'Processing in progress',
    4: 'Shipped',
    5: 'Delivered',
    6: 'Cancelled',
    7: 'Refunded',
    8: 'Payment error',
}


class PsApiClient:
    def __init__(self, env):
        params = env['ir.config_parameter'].sudo()
        self._url = (params.get_param('ke_prestashop_sync.url') or '').rstrip('/')
        self._key = params.get_param('ke_prestashop_sync.api_key') or ''
        self._lang_id = int(params.get_param('ke_prestashop_sync.lang_id') or 1)
        self._shop_id = int(params.get_param('ke_prestashop_sync.shop_id') or 1)
        self._category_id = int(params.get_param('ke_prestashop_sync.category_id') or 2)
        self._tax_rules_group_id = int(
            params.get_param('ke_prestashop_sync.tax_rules_group_id') or 1)

    # ------------------------------------------------------------------
    # Primitivi HTTP
    # ------------------------------------------------------------------

    def _ps_key_param(self):
        # L'API key PS viene passata come ws_key query param (più affidabile
        # della Basic Auth con proxy/web server che filtrano Authorization).
        return {'ws_key': self._key}

    @staticmethod
    def _ps_error_detail(text):
        """Estrae i messaggi <error><message> da una risposta di errore PS."""
        try:
            root = ET.fromstring(text or '')
            msgs = []
            for err in root.iter('error'):
                code = (err.findtext('code') or '').strip()
                msg = (err.findtext('message') or '').strip()
                msgs.append(f'{msg} (code {code})' if code else msg)
            msgs = [m for m in msgs if m]
            if msgs:
                return ' | '.join(msgs)
        except ET.ParseError:
            pass
        return (text or '').strip().replace('\n', ' ')[:500]

    @staticmethod
    def _only_php_warnings(resp):
        """
        True se la risposta di errore contiene solo avvisi PHP (code 3, "[PHP
        Warning…"): PrestaShop ha eseguito l'operazione e risponde 500 solo per
        gli avvisi nati scrivendo la risposta (2026-11-13: "Undefined array
        key 2…5" in WebserviceOutputJSON per le lingue senza testo, a
        prodotto già creato: Odoo lo credeva fallito e lo ricreava).
        """
        if resp.status_code != 500:
            return False
        try:
            data = resp.json()
        except ValueError:
            return False
        errors = data.get('errors') if isinstance(data, dict) else None
        return bool(errors) and len(data) > 1 and all(
            str(e.get('code')) == '3' and str(e.get('message', '')).startswith('[PHP ') for e in errors)

    def _check(self, resp, what):
        """Solleva un'eccezione leggibile (con il messaggio PS) se la risposta non è OK."""
        if resp.ok:
            return
        if self._only_php_warnings(resp):
            _log.warning('PS %s → HTTP 500 con soli avvisi PHP: operazione eseguita, avvisi ignorati.', what)
            return
        detail = self._ps_error_detail(resp.text)
        _log.error('PS %s → HTTP %s: %s', what, resp.status_code, resp.text[:1000])
        exc_cls = PsResourceNotFound if resp.status_code == 404 else requests.HTTPError
        raise exc_cls(
            f'{what} → HTTP {resp.status_code}: {detail}', response=resp)

    def _get_json(self, resource, params=None):
        url = f'{self._url}/api/{resource}'
        p = {'output_format': 'JSON', 'display': 'full'}
        p.update(self._ps_key_param())
        if params:
            p.update(params)
        resp = requests.get(url, params=p, timeout=30)
        self._check(resp, f'GET {resource}')
        return resp.json()

    @staticmethod
    def _rows(data, key):
        """
        Elenco di una risposta JSON di PS. Senza risultati PS risponde [] invece di {key: [...]}
        (negozio svuotato: "'list' object has no attribute 'get'", 2026-11-29); un solo elemento
        può arrivare come dict.
        """
        rows = data.get(key) if isinstance(data, dict) else None
        if isinstance(rows, dict):
            return [rows]
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

    def _get_xml_str(self, resource, resource_id):
        """Recupera il body XML grezzo di una risorsa (per round-trip PUT)."""
        url = f'{self._url}/api/{resource}/{resource_id}'
        resp = requests.get(url,
                            params=self._ps_key_param() or None, timeout=30)
        self._check(resp, f'GET {resource}/{resource_id}')
        return resp.text

    def _put_xml(self, resource, resource_id, xml_bytes):
        url = f'{self._url}/api/{resource}/{resource_id}'
        resp = requests.put(
            url,
            data=xml_bytes,
            headers={'Content-Type': 'text/xml; charset=UTF-8'},
            params=self._ps_key_param(),
            timeout=30,
        )
        self._check(resp, f'PUT {resource}/{resource_id}')

    def _post_xml(self, resource, xml_bytes):
        """Crea una nuova risorsa e restituisce l'ID creato."""
        url = f'{self._url}/api/{resource}'
        p = {'output_format': 'JSON'}
        p.update(self._ps_key_param())
        resp = requests.post(
            url,
            data=xml_bytes,
            headers={'Content-Type': 'text/xml; charset=UTF-8'},
            params=p,
            timeout=30,
        )
        self._check(resp, f'POST {resource}')
        data = resp.json()
        if not isinstance(data, dict):
            _log.error('PS POST %s: risposta JSON inattesa (tipo %s): %s',
                       resource, type(data).__name__, str(data)[:500])
            return 0
        # products → product, categories → category (non "categorie": ID mai letto, 2026-11-17)
        singular = resource[:-3] + 'y' if resource.endswith('ies') else resource.rstrip('s')
        item = data.get(singular) or data.get(resource)
        if isinstance(item, list):
            item = item[0] if item else {}
        if not isinstance(item, dict):
            item = {}
        return int(item.get('id', 0))

    # ------------------------------------------------------------------
    # Validazione
    # ------------------------------------------------------------------

    def validate_credentials(self):
        if not self._url or not self._key:
            raise ValueError('URL e API Key PrestaShop sono obbligatori.')
        # Usa XML (senza output_format=JSON): il root endpoint PS non supporta JSON
        p = self._ps_key_param()
        resp = requests.get(f'{self._url}/api/', params=p, timeout=30)
        self._check(resp, 'GET /api/')
        return True

    # ------------------------------------------------------------------
    # Prodotti
    # ------------------------------------------------------------------

    def get_product_ids(self):
        """Lista tutti gli ID prodotto disponibili."""
        data = self._get_json('products', {'display': '[id]'})
        return [int(p['id']) for p in self._rows(data, 'products')]

    def get_product(self, ps_id):
        """Dettaglio prodotto come dict JSON."""
        return self._get_one('products', 'product', ps_id)

    # Id per richiesta nelle letture in blocco (filtro nell'indirizzo: 100 id stanno larghi).
    _BULK_IDS = 100

    def _bulk_prices(self, resource, ids):
        """
        {id: prezzo} letti in blocco, _BULK_IDS per richiesta, solo id e prezzo (2026-12-11). La sync prezzi
        leggeva la scheda completa di ogni prodotto e ogni combinazione una per una (oltre 4.000 richieste):
        superava il tempo massimo dei cron e si fermava sempre a metà. Gli id che PS non restituisce mancano.
        """
        ids = sorted({int(i) for i in ids if i})
        out = {}
        for start in range(0, len(ids), self._BULK_IDS):
            chunk = ids[start:start + self._BULK_IDS]
            data = self._get_json(resource, {'display': '[id,price]',
                                             'filter[id]': '[' + '|'.join(map(str, chunk)) + ']'})
            for row in self._rows(data, resource):
                # Riga senza prezzo: meglio rileggerla uno per uno che prenderla per zero e riscrivere tutto.
                if row.get('id') and row.get('price') not in (None, ''):
                    out[int(row['id'])] = float(row['price'])
        return out

    def get_product_prices(self, ps_ids):
        """Prezzo base (senza tasse) di più prodotti: {id prodotto: prezzo}."""
        return self._bulk_prices('products', ps_ids)

    def get_combination_prices(self, combo_ids):
        """Impatto prezzo di più combinazioni: {id combinazione: impatto}."""
        return self._bulk_prices('combinations', combo_ids)

    def get_product_name(self, product_dict):
        """Estrae il nome nella lingua configurata (fallback: prima disponibile)."""
        names = product_dict.get('name', [])
        if isinstance(names, str):
            return names
        for entry in names:
            if int(entry.get('id', 0)) == self._lang_id:
                return entry.get('value', '')
        return names[0].get('value', '') if names else ''

    def get_product_description(self, product_dict, field='description_short'):
        """Estrae descrizione nella lingua configurata."""
        entries = product_dict.get(field, [])
        if isinstance(entries, str):
            return entries
        for entry in entries:
            if int(entry.get('id', 0)) == self._lang_id:
                return entry.get('value', '')
        return entries[0].get('value', '') if entries else ''

    def upload_product_image(self, ps_id, image_bytes):
        """
        Carica un'immagine del prodotto su PS (multipart POST) e ne restituisce l'ID (0 se non trovato).
        PS 8 non risponde con l'ID: rimanda l'immagine stessa (provato sulla copia locale, 2026-12-22). L'ID
        si prende allora dall'elenco delle immagini del prodotto, la più recente (ID più alto). Prima restava 0
        e le foto non si associavano mai alle combinazioni: sul sito ogni variante mostrava tutte le foto.
        """
        url = f'{self._url}/api/images/products/{ps_id}'
        mime, filename = self._detect_image_mime(image_bytes)
        resp = requests.post(
            url,
            files={'image': (filename, image_bytes, mime)},
            params={**self._ps_key_param(), 'output_format': 'JSON'},
            timeout=60,
        )
        self._check(resp, f'POST images/products/{ps_id}')
        image_id = 0
        try:
            image_id = int((resp.json().get('image') or {}).get('id') or 0)
        except (ValueError, AttributeError):
            match = re.search(rb'<id>\s*(?:<!\[CDATA\[)?(\d+)', resp.content[:2000] or b'')
            image_id = int(match.group(1)) if match else 0
        if not image_id:
            ids = self.get_product_image_ids(ps_id)
            image_id = max(ids) if ids else 0
        return image_id

    def get_product_image_ids(self, ps_id):
        """ID delle immagini di un prodotto PS ([] se non ne ha)."""
        url = f'{self._url}/api/images/products/{ps_id}'
        resp = requests.get(url, params=self._ps_key_param() or None, timeout=30)
        if resp.status_code == 404:
            return []
        self._check(resp, f'GET images/products/{ps_id}')
        return [int(x) for x in re.findall(r'<declination[^>]*\bid="(\d+)"', resp.text or '')]

    def image_missing_on_disk(self, ps_id, image_id):
        """True solo se PS conferma che il file dell'immagine non c'è (code 61).

        Immagine registrata nel DB ma senza file (es. DB copiato senza la
        cartella img/): sul sito appare rotta. HEAD basta per quelle buone
        (200, nessun download); su un errore si legge il codice con una GET.
        Ogni altro esito (rete, timeout, altri errori) → False: nel dubbio
        l'immagine si considera buona e non si tocca.
        """
        url = f'{self._url}/api/images/products/{ps_id}/{image_id}'
        params = self._ps_key_param() or None
        try:
            if requests.head(url, params=params, timeout=30).status_code == 200:
                return False
            resp = requests.get(url, params=params, timeout=30)
        except requests.RequestException:
            return False
        return (resp.status_code == 500
                and re.search(r'<code><!\[CDATA\[61\]\]></code>', resp.text or '') is not None
                and 'does not exist on disk' in (resp.text or ''))

    def delete_product_image(self, ps_id, image_id):
        url = f'{self._url}/api/images/products/{ps_id}/{image_id}'
        resp = requests.delete(url, params=self._ps_key_param() or None, timeout=30)
        if resp.status_code != 404:
            self._check(resp, f'DELETE images/products/{ps_id}/{image_id}')

    def set_combination_images(self, combo_id, image_ids):
        """Associa le immagini (già caricate sul prodotto) a una combinazione."""
        root = ET.fromstring(self._get_xml_str('combinations', combo_id))
        combo = root.find('combination')
        assoc = combo.find('associations')
        if assoc is None:
            assoc = ET.SubElement(combo, 'associations')
        images = assoc.find('images')
        if images is None:
            images = ET.SubElement(assoc, 'images')
        for child in list(images):
            images.remove(child)
        for image_id in image_ids:
            ET.SubElement(ET.SubElement(images, 'image'), 'id').text = str(image_id)
        self._put_xml('combinations', combo_id, ET.tostring(root, encoding='utf-8', xml_declaration=True))

    @staticmethod
    def _detect_image_mime(data):
        if len(data) >= 4 and data[:4] == b'\x89PNG':
            return 'image/png', 'product.png'
        if len(data) >= 2 and data[:2] == b'\xff\xd8':
            return 'image/jpeg', 'product.jpg'
        if len(data) >= 4 and data[:3] == b'GIF':
            return 'image/gif', 'product.gif'
        return 'image/jpeg', 'product.jpg'

    def _update_resource_fields(self, resource, resource_id, updates):
        """GET del body XML, sovrascrive gli elementi indicati e fa PUT.

        updates: dict {xpath_relativo_alla_root: nuovo_testo}.
        """
        xml_str = self._get_xml_str(resource, resource_id)
        root = ET.fromstring(xml_str)
        for xpath, value in updates.items():
            el = root.find(xpath)
            if el is not None:
                el.text = value
        if resource == 'products':
            # Campi di sola lettura: rimandati indietro danno HTTP 400 (code 93/135).
            prod = root.find('product')
            for tag in self._PRODUCT_READONLY:
                el = prod.find(tag) if prod is not None else None
                if el is not None:
                    prod.remove(el)
        xml_bytes = ET.tostring(root, encoding='utf-8', xml_declaration=True)
        self._put_xml(resource, resource_id, xml_bytes)

    def update_product_price(self, ps_id, new_price):
        """Aggiorna il prezzo di un prodotto su PS (GET → modifica → PUT)."""
        self._update_resource_fields('products', ps_id, {
            './/product/price': f'{float(new_price):.6f}',
        })

    def get_default_combination(self, ps_id):
        """ID della combinazione predefinita del prodotto (0 se non ne ha)."""
        # Campo virtuale: c'è nell'XML, non nella risposta JSON.
        root = ET.fromstring(self._get_xml_str('products', ps_id))
        return int((root.findtext('.//product/id_default_combination') or '0').strip() or 0)

    def set_default_combination(self, ps_id, combo_id):
        """Rende predefinita una combinazione (campo id_default_combination del prodotto)."""
        self._update_resource_fields('products', ps_id, {
            './/product/id_default_combination': str(int(combo_id)),
        })

    def update_product_active(self, ps_id, active):
        """Attiva/disattiva un prodotto su PS (active = 0/1)."""
        self._update_resource_fields('products', ps_id, {
            './/product/active': str(int(bool(active))),
        })

    @staticmethod
    def _clean_reference(reference):
        """Sanifica un codice riferimento per PrestaShop.

        PS `Validate::isReference` vieta i caratteri < > ; = { } (e in alcune
        installazioni anche #) e il campo DB è varchar(64). Un valore non
        conforme dà HTTP 400 (code 85).
        """
        ref = re.sub(r'[<>;={}#]', '', reference or '')
        ref = re.sub(r'[\x00-\x1f]', '', ref).strip()
        return ref[:64]

    @staticmethod
    def _make_slug(name):
        """Genera un link_rewrite ASCII valido per PrestaShop (obbligatorio alla creazione)."""
        from odoo.addons.ke_product_catalog.models.product_website import slugify
        return slugify(name)

    def find_product_by_reference(self, reference):
        """Cerca un prodotto PS per codice riferimento; restituisce l'ID o None."""
        reference = self._clean_reference(reference)
        if not reference:
            return None
        data = self._get_json('products', {
            'display': '[id]',
            'filter[reference]': f'[{reference}]',
        })
        if isinstance(data, list) and not data:
            return None  # nessun prodotto con quel riferimento: PS risponde []
        if not isinstance(data, dict):
            _log.warning('find_product_by_reference: risposta PS inattesa (tipo %s): %s',
                         type(data).__name__, str(data)[:200])
            return None
        products = data.get('products') or []
        if not isinstance(products, list):
            return None
        return int(products[0]['id']) if products else None

    def find_product_by_barcode(self, barcode):
        """Prodotto PS con questo EAN-13 (o UPC a 12 cifre); l'ID o None."""
        ean13, upc = self._split_barcode(barcode)
        if not (ean13 or upc):
            return None
        field, value = ('ean13', ean13) if ean13 else ('upc', upc)
        data = self._get_json('products', {'display': '[id]', f'filter[{field}]': f'[{value}]'})
        products = (data.get('products') or []) if isinstance(data, dict) else []
        return int(products[0]['id']) if products and isinstance(products, list) else None

    def retire_product(self, ps_id, redirect_to):
        """
        Disattiva un prodotto PS con redirect 301 a un altro (2026-11-13: le
        varianti che in produzione erano prodotti separati, sostituite dalla
        famiglia con combinazioni): chi apre il vecchio indirizzo arriva alla
        famiglia, il posizionamento passa al prodotto nuovo.
        """
        root = ET.fromstring(self._get_xml_str('products', ps_id))
        prod = root.find('product')
        for tag, value in (('active', '0'), ('redirect_type', '301-product'),
                           ('id_type_redirected', str(int(redirect_to)))):
            el = prod.find(tag)
            if el is None:
                el = ET.SubElement(prod, tag)
            el.text = value
        for tag in self._PRODUCT_READONLY:
            el = prod.find(tag)
            if el is not None:
                prod.remove(el)
        self._put_xml('products', ps_id, ET.tostring(root, encoding='utf-8', xml_declaration=True))

    @staticmethod
    def _split_barcode(code):
        """(ean13, upc): PS accetta EAN-13 (13 cifre) e UPC (12 cifre) in campi distinti."""
        code = str(code or '').strip()
        if not code.isdigit():
            return '', ''
        if len(code) == 13:
            return code, ''
        if len(code) == 12:
            return '', code
        return '', ''

    # ------------------------------------------------------------------
    # Descrizione breve (2026-12-22). Prima si tagliavano i primi 450 caratteri contando anche i tag:
    # con un elenco restavano ~300 caratteri di testo, troncati a metà parola o dentro un tag. PS 8
    # conta il limite sul solo testo (Product::validateField), 800 di base (PS_PRODUCT_SHORT_DESC_LIMIT).
    # ------------------------------------------------------------------
    _OLD_SHORT_CUT = 450
    _VOID_TAGS = {'br', 'img', 'hr', 'wbr', 'input', 'meta', 'link', 'source'}

    def _short_limit(self):
        """Limite della descrizione breve impostato sul negozio; senza permesso o senza risposta, 800."""
        if getattr(self, '_short_desc_limit', None) is None:
            limit = 0
            try:
                params = {'output_format': 'JSON', 'display': '[value]',
                          'filter[name]': 'PS_PRODUCT_SHORT_DESC_LIMIT', **self._ps_key_param()}
                resp = requests.get(f'{self._url}/api/configurations', params=params, timeout=15)
                rows = self._rows(resp.json(), 'configurations') if resp.ok else []
                limit = int(rows[0].get('value') or 0) if rows else 0
            except Exception:  # permesso "configurations" assente, rete, risposta non JSON
                limit = 0
            self._short_desc_limit = limit if limit > 0 else SHORT_DESCRIPTION_MAX
        return self._short_desc_limit

    @staticmethod
    def _cut_text(text, room):
        """Pezzo di testo entro 'room' caratteri: a fine frase se possibile, altrimenti a fine parola con "…"."""
        text = re.sub(r'[\r\n]+', ' ', text)
        if room <= 1:
            return ''
        head = text[:room - 1]
        end = max(head.rfind('. '), head.rfind('! '), head.rfind('? '))
        if end >= len(head) // 3:
            return head[:end + 1]
        cut = head.rsplit(' ', 1)[0] if ' ' in head else head
        cut = re.sub(r'&[#\w]*$', '', cut).rstrip(' ,;:–-')
        return cut + '…' if cut.strip() else ''

    def _short_description(self, value):
        """
        Descrizione breve entro il limite del negozio: intera se ci sta, altrimenti tagliata sul testo
        (a fine frase o parola) e con i tag aperti richiusi, mai a metà di un tag.
        """
        value = value or ''
        room = self._short_limit()
        if html_text_len(value) <= room:
            return value
        out, stack = [], []
        for part in re.split(r'(<[^>]*>)', value):
            if not part:
                continue
            if part.startswith('<'):
                m = re.match(r'<\s*(/)?\s*([a-zA-Z][a-zA-Z0-9]*)', part)
                if m:
                    tag = m.group(2).lower()
                    if m.group(1):
                        while tag in stack and stack.pop() != tag:
                            pass
                    elif tag not in self._VOID_TAGS and not part.rstrip('> ').endswith('/'):
                        stack.append(tag)
                out.append(part)
                continue
            size = len(re.sub(r'[\r\n]', '', part))
            if size <= room:
                out.append(part)
                room -= size
                continue
            out.append(self._cut_text(part, room))
            break
        out += [f'</{tag}>' for tag in reversed(stack)]
        html = ''.join(out)
        empty = re.compile(r'<([a-zA-Z][a-zA-Z0-9]*)\b[^>]*>\s*</\1>')
        while empty.search(html):
            html = empty.sub('', html)
        return html

    @classmethod
    def _old_short_cut(cls, current, value):
        """
        Descrizione breve sul negozio troncata dal vecchio taglio a 450 caratteri: il suo testo è l'inizio di
        quello di Odoo, più lungo. Si riscrive anche senza "Aggiorna testi", come un testo rotto.
        """
        if len(value or '') <= cls._OLD_SHORT_CUT:
            return False
        site, odoo = _plain(current), _plain(value)
        return bool(site) and len(site) < len(odoo) and odoo.startswith(site.rstrip(' .…'))

    # Limiti dei campi PS 8 (validate dell'ObjectModel Product).
    _META_TITLE_MAX = 255
    _META_DESCRIPTION_MAX = 512

    @staticmethod
    def _cdata(value):
        return (value or '').replace(']]>', ']]&gt;')

    # Campi di testo per lingua del prodotto (export multilingua, 2026-11-13).
    _TEXT_TAGS = ('name', 'link_rewrite', 'description_short', 'description', 'meta_title', 'meta_description')

    def _text_value(self, tag, value, name=''):
        """Valore di un campo di testo come lo vuole PS (nome pulito, URL, limiti di lunghezza)."""
        value = value or ''
        if tag == 'name':
            return self._clean_name(value)
        if tag == 'link_rewrite':
            return self._make_slug(value or name) if (value or name) else ''
        if tag == 'description_short':
            return self._short_description(value)
        if tag == 'meta_title':
            return self._clean_meta(value)[:self._META_TITLE_MAX]
        if tag == 'meta_description':
            return self._clean_meta(value)[:self._META_DESCRIPTION_MAX]
        return value

    def _translated_values(self, tag, translations):
        """[(id lingua PS, valore)] delle altre lingue con un testo per questo campo."""
        out = []
        for lang_id, texts in (translations or {}).items():
            if int(lang_id) == self._lang_id:
                continue
            value = self._text_value(tag, texts.get(tag), texts.get('name'))
            if value:
                out.append((int(lang_id), value))
        return out

    def _lang_xml(self, tag, main_value, translations=None, keep_empty=False):
        """Blocco <tag> con la lingua principale e le traduzioni presenti."""
        values = ([(self._lang_id, main_value)] if (main_value or keep_empty) else []) + \
            self._translated_values(tag, translations)
        if not values:
            return ''
        if tag in ('name', 'link_rewrite'):
            # Entità XML, non CDATA: il parser decodifica &amp; → & prima che PS
            # validi il nome (isCatalogName vieta ';', presente in "&amp;").
            esc = lambda v: v.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
            entries = ''.join(f'\n      <language id="{i}">{esc(v)}</language>' for i, v in values)
        else:
            entries = ''.join(f'\n      <language id="{i}"><![CDATA[{self._cdata(v)}]]></language>'
                              for i, v in values)
        return f'\n    <{tag}>{entries}\n    </{tag}>'

    @staticmethod
    def _broken_text(value):
        """
        Testo rotto sul negozio: HTML codificato due volte ("&lt;ul&gt;&lt;li&gt;…"), che sul sito
        mostra i tag come testo (150 prodotti nel DB di produzione, da un vecchio import; 2026-11-17).
        """
        return bool(re.search(r'&lt;/?[a-z][a-z0-9]*[^&]*?&gt;', value or '', re.I))

    def _apply_translations(self, prod, translations, replace=False):
        """
        Scrive nel prodotto PS (XML del GET) i testi delle altre lingue. Senza
        replace solo dove la lingua è vuota o è la copia della lingua principale
        (come PS riempie le lingue senza testo): una traduzione fatta sul sito resta.
        """
        for tag in self._TEXT_TAGS:
            values = self._translated_values(tag, translations)
            el = prod.find(tag)
            if not values or el is None:
                continue
            nodes = {int(n.get('id', 0)): n for n in el.findall('language')}
            main = ((nodes[self._lang_id].text if self._lang_id in nodes else '') or '').strip()
            raw = {int(i): (t or {}).get(tag) or '' for i, t in translations.items()}
            for lang_id, value in values:
                node = nodes.get(lang_id)
                if node is None:
                    node = ET.SubElement(el, 'language', id=str(lang_id))
                current = (node.text or '').strip()
                cut = tag == 'description_short' and self._old_short_cut(current, raw.get(lang_id))
                if replace or not current or current == main or self._broken_text(current) or cut:
                    node.text = value

    def _seo_xml(self, description, meta_title, meta_description, translations=None):
        """Blocchi XML dei testi del sito presenti (descrizione, meta title, meta description)."""
        return ''.join(self._lang_xml(tag, self._text_value(tag, value), translations)
                       for tag, value in (('description', description), ('meta_title', meta_title),
                                          ('meta_description', meta_description)))

    @staticmethod
    def _category_list(main_id, extra_ids=()):
        """Categorie da associare: la principale (se c'è) e le aggiuntive, senza doppioni."""
        out = []
        for cid in [main_id, *(extra_ids or ())]:
            cid = int(cid or 0)
            if cid and cid not in out:
                out.append(cid)
        return out

    @staticmethod
    def _clean_meta(value):
        """Meta title/description: PS (isGenericName) rifiuta < > = { } (2026-11-13: "meta_description non è valida")."""
        return re.sub(r'\s+', ' ', re.sub(r'[<>={}]', ' ', value or '')).strip()

    @staticmethod
    def _clean_name(name):
        # PS isCatalogName vieta ; < > = { } e in questa installazione anche #
        return re.sub(r'[<>={}#]', '', (name or '')).replace(';', ',').strip()[:128]

    def create_product(self, name, reference='', ean13='', price=0.0,
                       description_short='', active=1, category_id=0, manufacturer_id=0,
                       description='', meta_title='', meta_description='', link_rewrite='',
                       width=0.0, height=0.0, depth=0.0, weight=0.0, product_type='standard',
                       extra_category_ids=(), translations=None):
        """
        Crea un prodotto su PS e restituisce il nuovo ID (testi del sito: ke_web_*
        di ke_product_catalog). translations: {id lingua PS: {campo: testo}} per le
        altre lingue; le lingue o i campi che mancano PS li riempie con la principale.
        """
        ean13, upc = self._split_barcode(ean13)
        name = self._clean_name(name)
        category_id = int(category_id or self._category_id)
        cats_xml = ''.join(f'\n        <category><id>{int(c)}</id></category>'
                           for c in self._category_list(category_id, extra_category_ids))

        description_short = self._short_description(description_short)
        # reference: sanificato (PS vieta < > ; = { }, max 64 char)
        ref_cdata = self._clean_reference(reference).replace(']]>', ']]&gt;')
        slug = self._make_slug(link_rewrite or name)
        texts_xml = (self._lang_xml('name', name, translations, keep_empty=True)
                     + self._lang_xml('link_rewrite', slug, translations, keep_empty=True)
                     + self._lang_xml('description_short', description_short, translations, keep_empty=True)
                     + self._seo_xml(description, meta_title, meta_description, translations))
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<prestashop xmlns:xlink="http://www.w3.org/1999/xlink">
  <product>
    <active>{active}</active>
    <state>1</state>
    <condition><![CDATA[new]]></condition>
    <visibility><![CDATA[both]]></visibility>
    <available_for_order>1</available_for_order>
    <show_price>1</show_price>
    <price>{float(price):.6f}</price>
    <product_type>{product_type}</product_type>
    <width>{float(width or 0):.6f}</width>
    <height>{float(height or 0):.6f}</height>
    <depth>{float(depth or 0):.6f}</depth>
    <weight>{float(weight or 0):.6f}</weight>
    <id_tax_rules_group>{self._tax_rules_group_id}</id_tax_rules_group>
    <id_manufacturer>{int(manufacturer_id or 0)}</id_manufacturer>
    <reference><![CDATA[{ref_cdata}]]></reference>
    <ean13>{ean13}</ean13>
    <upc>{upc}</upc>{texts_xml}
    <id_category_default>{category_id}</id_category_default>
    <associations>
      <categories>{cats_xml}
      </categories>
    </associations>
  </product>
</prestashop>""".encode('utf-8')
        return self._post_xml('products', xml)

    # Campi che il GET restituisce ma che PS rifiuta in scrittura.
    _PRODUCT_READONLY = ('manufacturer_name', 'quantity', 'position_in_category')

    def update_product(self, ps_id, name, reference='', ean13='', price=0.0,
                       description_short='', active=1, category_id=0, manufacturer_id=0,
                       replace_category=False, description='', meta_title='', meta_description='',
                       link_rewrite='', replace_texts=False, width=0.0, height=0.0, depth=0.0,
                       weight=0.0, product_type='', extra_category_ids=(), translations=None):
        """
        Aggiorna un prodotto PS esistente (GET → modifica → PUT): nome e
        descrizione breve nella lingua configurata, prezzo, codici, marca.
        Categoria predefinita e associazione alle categorie: sostituite solo
        con replace_category o se il prodotto su PS è soltanto nella radice /
        nella categoria predefinita (2026-11-10: l'albero del negozio è più
        dettagliato di quello Odoo, la scelta fatta sul sito resta).
        Altre lingue (translations): scritte dove su PS sono vuote o sono la
        copia della lingua principale; con replace_texts sempre. In ogni lingua
        un testo vuoto o rotto (HTML codificato, _broken_text) si sostituisce
        sempre (2026-11-17).
        Le categorie aggiuntive (extra_category_ids) si aggiungono sempre;
        tolte in Odoo, spariscono dal negozio solo con replace_category.
        """
        ean13, upc = self._split_barcode(ean13)
        category_id = int(category_id or self._category_id)
        root = ET.fromstring(self._get_xml_str('products', ps_id))
        prod = root.find('product')

        def set_text(tag, value):
            el = prod.find(tag)
            if el is not None:
                el.text = value

        set_text('price', f'{float(price):.6f}')
        set_text('reference', self._clean_reference(reference))
        set_text('ean13', ean13)
        set_text('upc', upc)
        set_text('id_manufacturer', str(int(manufacturer_id or 0)))
        cats = prod.find('associations/categories')
        current = {int(c.findtext('id') or 0) for c in (list(cats) if cats is not None else [])}
        current.add(int(prod.findtext('id_category_default') or 0))
        set_category = replace_category or not (
            current - {0, 1, 2, self._category_id} - {int(c) for c in extra_category_ids or ()})
        if set_category:
            set_text('id_category_default', str(category_id))
        set_text('active', str(int(bool(active))))
        # Tipo prodotto: solo se su PS è vuoto (prodotti creati prima del 2026-11-11).
        type_el = prod.find('product_type')
        if product_type and type_el is not None and not (type_el.text or '').strip():
            type_el.text = product_type
        # Dimensioni e peso dell'imballo (spedizione): sempre, se Odoo li ha.
        for tag, value in (('width', width), ('height', height), ('depth', depth), ('weight', weight)):
            if value:
                set_text(tag, f'{float(value):.6f}')
        # Testi (nome, descrizioni, meta, URL): solo con replace_texts. Deciso con
        # l'utente il 2026-11-11: i testi si scrivono alla creazione; sui
        # prodotti già sul sito si aggiornano solo con l'opzione "Aggiorna testi".
        # Prima delle altre lingue: il confronto con la principale usa il testo ancora su PS.
        self._apply_translations(prod, translations, replace_texts)
        raw_short = description_short or ''
        texts = [('name', self._clean_name(name)), ('description_short', self._short_description(raw_short))]
        if description:
            texts.append(('description', description))
        if meta_title:
            texts.append(('meta_title', self._clean_meta(meta_title)[:self._META_TITLE_MAX]))
        if meta_description:
            texts.append(('meta_description', self._clean_meta(meta_description)[:self._META_DESCRIPTION_MAX]))
        if link_rewrite:
            texts.append(('link_rewrite', self._make_slug(link_rewrite)))
        # Anche senza "Aggiorna testi": un testo che sul negozio manca o è rotto (HTML
        # codificato) si sostituisce con quello di Odoo; i testi buoni del negozio restano.
        for tag, value in texts:
            el = prod.find(tag)
            for lang in (el.findall('language') if el is not None else []):
                if int(lang.get('id', 0)) == self._lang_id:
                    current = (lang.text or '').strip()
                    cut = tag == 'description_short' and self._old_short_cut(current, raw_short)
                    if value and (replace_texts or not current or self._broken_text(current) or cut):
                        lang.text = value
        if cats is None and (set_category or extra_category_ids):
            assoc = prod.find('associations')
            if assoc is None:
                assoc = ET.SubElement(prod, 'associations')
            cats = ET.SubElement(assoc, 'categories')
        if set_category:
            for child in list(cats):
                cats.remove(child)
        linked = {int(c.findtext('id') or 0) for c in (list(cats) if cats is not None else [])}
        for cid in self._category_list(category_id if set_category else 0, extra_category_ids):
            if cid not in linked:
                cat = ET.SubElement(cats, 'category')
                ET.SubElement(cat, 'id').text = str(cid)
        for tag in self._PRODUCT_READONLY:
            el = prod.find(tag)
            if el is not None:
                prod.remove(el)
        self._put_xml('products', ps_id, ET.tostring(root, encoding='utf-8', xml_declaration=True))

    # ------------------------------------------------------------------
    # Categorie e marche
    # ------------------------------------------------------------------

    def _lang_value(self, value):
        if isinstance(value, list):
            for entry in value:
                if int(entry.get('id', 0)) == self._lang_id:
                    return entry.get('value', '')
            return value[0].get('value', '') if value else ''
        return value or ''

    def get_languages(self):
        """Lingue del negozio: [{'id', 'iso_code', 'language_code' (es. "fr-fr"), 'active'}]."""
        data = self._get_json('languages')
        rows = (data.get('languages') or []) if isinstance(data, dict) else []
        return [{'id': int(r['id']), 'iso_code': r.get('iso_code') or '',
                 'language_code': r.get('language_code') or '',
                 'active': str(r.get('active', '1')) in ('1', 'true', 'True')} for r in rows]

    def get_categories(self):
        """Tutte le categorie PS: [{'id', 'parent', 'name', 'level', 'active'}]."""
        data = self._get_json('categories', {'display': '[id,id_parent,name,level_depth,active,nb_products_recursive]'})
        rows = (data.get('categories') or []) if isinstance(data, dict) else []
        return [{
            'id': int(c['id']), 'parent': int(c.get('id_parent') or 0),
            'name': self._lang_value(c.get('name')), 'level': int(c.get('level_depth') or 0),
            'active': str(c.get('active')) == '1',
            'products': max(int(c.get('nb_products_recursive') or 0), 0),
        } for c in (rows if isinstance(rows, list) else []) if isinstance(c, dict)]

    _CATEGORY_READONLY = ('level_depth', 'nb_products_recursive')

    def _category_names_xml(self, names):
        """Blocchi <name> e <link_rewrite> per {id lingua PS: nome}."""
        esc = lambda v: v.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        name_xml = ''.join(f'<language id="{i}">{esc(self._clean_name(n)[:128])}</language>'
                           for i, n in names.items() if n)
        slug_xml = ''.join(f'<language id="{i}">{esc(self._make_slug(n)[:128])}</language>'
                           for i, n in names.items() if n)
        return f'<name>{name_xml}</name><link_rewrite>{slug_xml}</link_rewrite>'

    def create_category(self, parent_id, names, active=True):
        """Crea una categoria PS sotto parent_id; names: {id lingua PS: nome}. Restituisce l'ID."""
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<prestashop xmlns:xlink="http://www.w3.org/1999/xlink">
  <category>
    <id_parent>{int(parent_id)}</id_parent>
    <active>{int(bool(active))}</active>
    <is_root_category>0</is_root_category>
    {self._category_names_xml(names)}
  </category>
</prestashop>""".encode('utf-8')
        return self._post_xml('categories', xml)

    def update_category(self, ps_id, names=None, active=None):
        """
        Aggiorna nome (solo le lingue date) e/o stato di una categoria PS.
        L'indirizzo (link_rewrite) non cambia: le categorie esistenti tengono
        il loro URL (posizionamento sui motori di ricerca).
        """
        root = ET.fromstring(self._get_xml_str('categories', ps_id))
        cat = root.find('category')
        if active is not None:
            el = cat.find('active')
            if el is not None:
                el.text = str(int(bool(active)))
        if names:
            name_el = cat.find('name')
            nodes = {int(n.get('id')): n for n in (name_el if name_el is not None else [])}
            for lang_id, value in names.items():
                if value and int(lang_id) in nodes:
                    nodes[int(lang_id)].text = self._clean_name(value)[:128]
        for tag in self._CATEGORY_READONLY:
            el = cat.find(tag)
            if el is not None:
                cat.remove(el)
        self._put_xml('categories', ps_id, ET.tostring(root, encoding='utf-8', xml_declaration=True))

    def get_manufacturers(self):
        """Tutte le marche PS: [{'id', 'name'}]."""
        data = self._get_json('manufacturers', {'display': '[id,name]'})
        rows = (data.get('manufacturers') or []) if isinstance(data, dict) else []
        return [{'id': int(m['id']), 'name': m.get('name') or ''}
                for m in (rows if isinstance(rows, list) else []) if isinstance(m, dict)]

    def create_manufacturer(self, name):
        """Crea una marca PS e restituisce il suo ID."""
        name_xml = self._clean_name(name).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<prestashop xmlns:xlink="http://www.w3.org/1999/xlink">
  <manufacturer>
    <active>1</active>
    <name>{name_xml}</name>
  </manufacturer>
</prestashop>""".encode('utf-8')
        return self._post_xml('manufacturers', xml)

    # ------------------------------------------------------------------
    # Opzioni / Combinazioni (prodotti configurabili)
    # ------------------------------------------------------------------

    def get_or_create_product_option(self, attribute_name):
        """Trova o crea un product_option (gruppo attributo, es. 'Taglia') in PS. Ricordati per tutto l'export."""
        cache = self.__dict__.setdefault('_option_ids', {})
        key = attribute_name.lower()
        if key not in cache:
            cache[key] = self._get_or_create_product_option(attribute_name)
        return cache[key]

    def _get_or_create_product_option(self, attribute_name):
        data = self._get_json('product_options')
        options = data.get('product_options') or [] if isinstance(data, dict) else []
        if not isinstance(options, list):
            options = [options]
        for opt in options:
            if not isinstance(opt, dict):
                continue
            for field in ('public_name', 'name'):
                names = opt.get(field, [])
                if isinstance(names, str):
                    if names.lower() == attribute_name.lower():
                        return int(opt['id'])
                elif isinstance(names, list):
                    for n in names:
                        if (int(n.get('id', 0)) == self._lang_id
                                and n.get('value', '').lower() == attribute_name.lower()):
                            return int(opt['id'])
        name_cdata = attribute_name.replace(']]>', ']]&gt;')
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<prestashop xmlns:xlink="http://www.w3.org/1999/xlink">
  <product_option>
    <is_color_group>0</is_color_group>
    <group_type>select</group_type>
    <name><language id="{self._lang_id}"><![CDATA[{name_cdata}]]></language></name>
    <public_name><language id="{self._lang_id}"><![CDATA[{name_cdata}]]></language></public_name>
  </product_option>
</prestashop>""".encode('utf-8')
        return self._post_xml('product_options', xml)

    def get_or_create_option_value(self, option_id, value_name, position=None):
        """
        Trova o crea un product_option_value (es. 'M') dentro un gruppo PS. position: la sua posizione nel
        gruppo (ordine nel menu delle combinazioni), corretta anche su un valore esistente (2026-11-29).
        """
        data = self._get_json('product_option_values', {
            'filter[id_attribute_group]': f'[{option_id}]',
        })
        values = data.get('product_option_values') or [] if isinstance(data, dict) else []
        if not isinstance(values, list):
            values = [values]
        for val in values:
            if not isinstance(val, dict):
                continue
            names = val.get('name', [])
            if isinstance(names, str):
                names = [{'id': self._lang_id, 'value': names}]
            if not isinstance(names, list):
                continue
            if any(int(n.get('id', 0)) == self._lang_id and (n.get('value') or '').lower() == value_name.lower()
                   for n in names):
                if position and str(val.get('position')) != str(position):
                    self._update_resource_fields('product_option_values', val['id'], {
                        './/product_option_value/position': str(position)})
                return int(val['id'])
        val_cdata = value_name.replace(']]>', ']]&gt;')
        position_xml = f'\n    <position>{int(position)}</position>' if position else ''
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<prestashop xmlns:xlink="http://www.w3.org/1999/xlink">
  <product_option_value>
    <id_attribute_group>{option_id}</id_attribute_group>{position_xml}
    <name><language id="{self._lang_id}"><![CDATA[{val_cdata}]]></language></name>
  </product_option_value>
</prestashop>""".encode('utf-8')
        return self._post_xml('product_option_values', xml)

    # ------------------------------------------------------------------
    # Caratteristiche (specifiche tecniche di Odoo, 2026-11-27)
    # ------------------------------------------------------------------

    @staticmethod
    def _feature_text(value, limit):
        """Testo accettato da PS per nomi e valori delle caratteristiche (isGenericName: niente <>={})."""
        return re.sub(r'[<>={}]', '', (value or '').strip())[:limit].strip()

    def _rows(self, data, resource):
        rows = data.get(resource) if isinstance(data, dict) else None
        if isinstance(rows, dict):
            rows = [rows]
        return [r for r in (rows or []) if isinstance(r, dict)]

    def get_features(self):
        """{nome nella lingua principale, minuscolo: id} delle caratteristiche del negozio."""
        rows = self._rows(self._get_json('product_features'), 'product_features')
        return {self._lang_value(r.get('name')).strip().lower(): int(r['id']) for r in rows}

    def get_feature_values(self, feature_id):
        """{valore nella lingua principale, minuscolo: id} dei valori predefiniti (non personalizzati)."""
        rows = self._rows(self._get_json('product_feature_values', {
            'filter[id_feature]': f'[{int(feature_id)}]'}), 'product_feature_values')
        return {self._lang_value(r.get('value')).strip().lower(): int(r['id'])
                for r in rows if str(r.get('custom', '0')) in ('0', '', 'False', 'false')}

    def _feature_lang_xml(self, tag, names, limit):
        """<tag> con un <language> per lingua: names = {id lingua PS: testo}."""
        entries = ''.join(
            f'<language id="{int(i)}"><![CDATA[{self._cdata(self._feature_text(v, limit))}]]></language>'
            for i, v in names.items() if self._feature_text(v, limit))
        return f'<{tag}>{entries}</{tag}>'

    def create_feature(self, names):
        """Crea una caratteristica; names = {id lingua PS: nome}, con la lingua principale."""
        xml = (f'<?xml version="1.0" encoding="UTF-8"?><prestashop xmlns:xlink="http://www.w3.org/1999/xlink">'
               f'<product_feature>{self._feature_lang_xml("name", names, 128)}</product_feature></prestashop>')
        return self._post_xml('product_features', xml.encode('utf-8'))

    def create_feature_value(self, feature_id, values):
        """Crea un valore predefinito (condiviso fra i prodotti, usabile nei filtri) di una caratteristica."""
        xml = (f'<?xml version="1.0" encoding="UTF-8"?><prestashop xmlns:xlink="http://www.w3.org/1999/xlink">'
               f'<product_feature_value><id_feature>{int(feature_id)}</id_feature><custom>0</custom>'
               f'{self._feature_lang_xml("value", values, 255)}</product_feature_value></prestashop>')
        return self._post_xml('product_feature_values', xml.encode('utf-8'))

    def set_product_features(self, ps_id, pairs):
        """
        Caratteristiche del prodotto = pairs [(id caratteristica, id valore)], al posto di quelle che ha.
        Nessuna scrittura se sono già quelle. Restituisce True se le ha cambiate.
        """
        root = ET.fromstring(self._get_xml_str('products', ps_id))
        prod = root.find('product')
        assoc = prod.find('associations')
        if assoc is None:
            assoc = ET.SubElement(prod, 'associations')
        feats = assoc.find('product_features')
        current = sorted((int(f.findtext('id') or 0), int(f.findtext('id_feature_value') or 0))
                         for f in (list(feats) if feats is not None else []))
        wanted = sorted({(int(f), int(v)) for f, v in pairs})
        if current == wanted:
            return False
        if feats is None:
            feats = ET.SubElement(assoc, 'product_features')
        for child in list(feats):
            feats.remove(child)
        for feature_id, value_id in wanted:
            el = ET.SubElement(feats, 'product_feature')
            ET.SubElement(el, 'id').text = str(feature_id)
            ET.SubElement(el, 'id_feature_value').text = str(value_id)
        for tag in self._PRODUCT_READONLY:
            el = prod.find(tag)
            if el is not None:
                prod.remove(el)
        self._put_xml('products', ps_id, ET.tostring(root, encoding='utf-8', xml_declaration=True))
        return True

    def get_combination(self, combo_id):
        """Dettaglio combinazione come dict JSON."""
        return self._get_one('combinations', 'combination', combo_id)

    def find_combinations_by_reference(self, references):
        """
        Combinazioni PS con questi riferimenti, di qualsiasi prodotto: [(id, id prodotto, riferimento)].
        In blocco (2026-12-14). "|" e "," separano i valori nel filtro di PS: quei riferimenti si saltano.
        """
        refs = sorted({r for r in map(self._clean_reference, references) if r and not re.search(r'[|,\[\]]', r)})
        out = []
        for start in range(0, len(refs), 50):
            chunk = refs[start:start + 50]
            data = self._get_json('combinations', {'display': '[id,id_product,reference]',
                                                   'filter[reference]': '[' + '|'.join(chunk) + ']'})
            out += [(int(r['id']), int(r.get('id_product') or 0), str(r['reference']))
                    for r in self._rows(data, 'combinations') if str(r.get('reference')) in chunk]
        return out

    def delete_combination(self, combo_id):
        """Cancella una combinazione PS (già sparita: va bene lo stesso)."""
        resp = requests.delete(f'{self._url}/api/combinations/{int(combo_id)}',
                               params=self._ps_key_param() or None, timeout=30)
        if resp.status_code != 404:
            self._check(resp, f'DELETE combinations/{combo_id}')

    def update_combination_price(self, combo_id, price_impact):
        """Aggiorna l'impatto prezzo di una combinazione su PS."""
        self._update_resource_fields('combinations', combo_id, {
            './/combination/price': f'{float(price_impact):.6f}',
        })

    def update_combination(self, combo_id, price_impact=0.0, reference='', ean13='', option_value_ids=None):
        """
        Aggiorna impatto prezzo, riferimento ed EAN/UPC di una combinazione (GET → PUT); con option_value_ids
        anche i suoi valori attributo (nome della variante cambiato in Odoo).
        """
        ean, upc = self._split_barcode(ean13)
        root = ET.fromstring(self._get_xml_str('combinations', combo_id))
        combo = root.find('combination')
        for tag, value in (('price', f'{float(price_impact):.6f}'),
                           ('reference', self._clean_reference(reference)),
                           ('ean13', ean), ('upc', upc)):
            el = combo.find(tag)
            if el is not None:
                el.text = value
        if option_value_ids is not None:
            assoc = combo.find('associations')
            if assoc is None:
                assoc = ET.SubElement(combo, 'associations')
            values = assoc.find('product_option_values')
            if values is None:
                values = ET.SubElement(assoc, 'product_option_values')
            for child in list(values):
                values.remove(child)
            for ov in option_value_ids:
                ET.SubElement(ET.SubElement(values, 'product_option_value'), 'id').text = str(ov)
        self._put_xml('combinations', combo_id, ET.tostring(root, encoding='utf-8', xml_declaration=True))

    def create_combination(self, ps_product_id, option_value_ids,
                           reference='', ean13='', price_impact=0.0):
        """Crea una combinazione PS e restituisce il suo ID."""
        ean13, upc = self._split_barcode(ean13)
        ref_cdata = self._clean_reference(reference).replace(']]>', ']]&gt;')
        ov_xml = ''.join(
            f'<product_option_value><id>{ov}</id></product_option_value>'
            for ov in option_value_ids
        )
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<prestashop xmlns:xlink="http://www.w3.org/1999/xlink">
  <combination>
    <id_product>{ps_product_id}</id_product>
    <reference><![CDATA[{ref_cdata}]]></reference>
    <ean13>{ean13}</ean13>
    <upc>{upc}</upc>
    <price>{float(price_impact):.6f}</price>
    <minimal_quantity>1</minimal_quantity>
    <associations>
      <product_option_values>{ov_xml}</product_option_values>
    </associations>
  </combination>
</prestashop>""".encode('utf-8')
        return self._post_xml('combinations', xml)

    # ------------------------------------------------------------------
    # Stock (stock_availables)
    # ------------------------------------------------------------------

    def get_stock_availables(self, ps_product_id):
        """Restituisce lista di dict stock_available per un prodotto PS."""
        data = self._get_json('stock_availables', {
            'filter[id_product]': f'[{ps_product_id}]',
        })
        return self._rows(data, 'stock_availables')

    def update_stock_available(self, stock_id, ps_product_id,
                                ps_attribute_id, quantity, id_shop=None):
        """Aggiorna la quantità disponibile su PS."""
        id_shop = id_shop or self._shop_id
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<prestashop xmlns:xlink="http://www.w3.org/1999/xlink">
  <stock_available>
    <id>{stock_id}</id>
    <id_product>{ps_product_id}</id_product>
    <id_product_attribute>{ps_attribute_id}</id_product_attribute>
    <id_shop>{id_shop}</id_shop>
    <id_shop_group>0</id_shop_group>
    <quantity>{int(quantity)}</quantity>
    <depends_on_stock>0</depends_on_stock>
    <out_of_stock>2</out_of_stock>
  </stock_available>
</prestashop>""".encode('utf-8')
        self._put_xml('stock_availables', stock_id, xml)

    # ------------------------------------------------------------------
    # Ordini
    # ------------------------------------------------------------------

    def get_order_ids(self, date_from=None, states=None):
        """
        Lista ID ordini. date_from: stringa 'YYYY-MM-DD HH:MM:SS'.
        states: lista di int (ID stato PS).
        """
        params = {'display': '[id]', 'sort': '[id_ASC]'}
        if date_from:
            params['filter[date_add]'] = f'>[{date_from}]'
            params['date'] = '1'
        if states:
            state_str = '|'.join(str(s) for s in states)
            params['filter[current_state]'] = f'[{state_str}]'
        data = self._get_json('orders', params)
        return [int(o['id']) for o in self._rows(data, 'orders')]

    def get_order_list(self, date_field, date_from, date_to):
        """
        Testate degli ordini con date_field ('date_add' o 'date_upd', ora del negozio) fra date_from e date_to
        compresi ('YYYY-MM-DD HH:MM:SS'), in ordine di date_field: [{id, current_state, date_upd}].
        Senza date=1 PS rifiuta i filtri sulle date ("This filter does not exist", 2026-12-09).
        """
        data = self._get_json('orders', {
            'display': '[id,current_state,date_add,date_upd]', 'date': '1',
            f'filter[{date_field}]': f'[{date_from},{date_to}]', 'sort': f'[{date_field}_ASC,id_ASC]',
        })
        return self._rows(data, 'orders')

    def _get_one(self, resource, key, resource_id):
        """
        Una risorsa per id. Con display=full PS risponde {"<risorse>": [...]} anche per un solo id, non
        {"<risorsa>": {...}} (2026-12-09: ordini importati senza righe né cliente). Vanno bene entrambe.
        """
        data = self._get_json(f'{resource}/{resource_id}')
        if isinstance(data, dict) and isinstance(data.get(key), dict):
            return data[key]
        rows = self._rows(data, resource)
        return rows[0] if rows else {}

    def get_order(self, order_id):
        """Dettaglio ordine."""
        return self._get_one('orders', 'order', order_id)

    def get_order_states(self):
        """{id stato: {'name': nome nella lingua principale, 'shipped': bool}} dagli stati del negozio."""
        data = self._get_json('order_states', {'display': '[id,name,shipped]'})
        states = {}
        for row in self._rows(data, 'order_states'):
            names = row.get('name')
            if isinstance(names, list):
                names = next((n.get('value') for n in names if str(n.get('id')) == str(self._lang_id)),
                             names[0].get('value') if names else '')
            states[int(row['id'])] = {'name': names or '', 'shipped': str(row.get('shipped')) == '1'}
        return states

    def get_customer(self, customer_id):
        """Dati cliente PS."""
        return self._get_one('customers', 'customer', customer_id)

    def get_address(self, address_id):
        """Indirizzo PS."""
        return self._get_one('addresses', 'address', address_id)

    def get_country(self, country_id):
        """Paese PS (per mappare il country_id Odoo)."""
        return self._get_one('countries', 'country', country_id)

    @staticmethod
    def order_state_label(state_id):
        return _PS_ORDER_STATES.get(int(state_id), f'Stato {state_id}')
