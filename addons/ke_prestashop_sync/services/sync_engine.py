"""
Motore di sincronizzazione PrestaShop ↔ Odoo.

sync_stock_to_prestashop   – Odoo qty_available → PS stock_available (cron + manuale)
sync_prices_to_prestashop  – Odoo list_price / price_extra → PS price (cron + manuale)
import_products_from_ps    – PS catalogo → crea/aggiorna product.template in Odoo (wizard)
export_products_to_ps      – product.template Odoo → crea/aggiorna prodotto su PS (wizard)
import_orders_from_ps      – PS ordini → sale.order in Odoo (cron + manuale)
sync_images_to_prestashop  – Odoo image_1920 → PS immagine prodotto (cron + manuale)
"""

import base64
import hashlib
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from odoo import fields

from .ps_api_client import PsApiClient, PsResourceNotFound

_log = logging.getLogger(__name__)

_TIMEOUT_STOCK_ID = 30  # secondi per singola chiamata PS stock


def _strip_html(html):
    """Rimuove tag HTML da una stringa."""
    return re.sub(r'<[^>]+>', '', html or '').strip()


class SyncEngine:

    # Ogni quanti elementi scrivere l'avanzamento sul log e controllare
    # se è stata richiesta l'interruzione.
    _PROGRESS_EVERY = 5

    # Prodotti per singola esecuzione dell'export "Solo nuovi": oltre, si
    # riaccoda un nuovo job (evita il timeout del cron worker).
    _EXPORT_BATCH = 400
    # L'export gira nel cron della coda, che Odoo interrompe dopo 120 s
    # (limit_time_real): 2026-11-11 un export di 334 prodotti si è fermato a
    # 25, ucciso a metà. Si lavora a turni e si riaccoda il resto.
    _EXPORT_TIME_BUDGET_S = 75
    # Oltre questo tempo dall'inizio del turno non si carica più nessuna
    # immagine (2026-11-13): un prodotto con molte foto (3-4 s l'una) iniziato
    # a fine turno superava i 120 s e Odoo uccideva il cron, perdendo il job.
    _TURN_HARD_LIMIT_S = 100

    # Opzioni del job di export in corso (export_products_to_ps), False fuori da un export.
    _job_force_texts = False
    _job_refresh_images = False

    def __init__(self, env, client):
        self.env = env
        self.client = client

    def _param(self, key, default=None):
        return self.env['ir.config_parameter'].sudo().get_param(
            f'ke_prestashop_sync.{key}', default)

    def _flag(self, key):
        return self._param(key) in ('True', 'true', '1', True)

    def _warehouse(self):
        """Magazzino configurato per PrestaShop (fallback: il primo disponibile)."""
        wh_id = int(self._param('warehouse_id') or 0)
        if wh_id:
            wh = self.env['stock.warehouse'].browse(wh_id).exists()
            if wh:
                return wh
        return self.env['stock.warehouse'].search([], limit=1)

    def _export_only_in_stock(self):
        """Default (2026-11-05): l'export crea solo i prodotti con giacenza > 0."""
        return not self._flag('export_all')

    def _product_templates(self, domain):
        """Prodotti già su PS per le sync di giacenze/prezzi/immagini: tutti,
        anche a giacenza zero (va azzerata anche su PS). Mai quelli delle marche
        "Non pubblicare sul sito"."""
        return self.env['product.template'].search(domain + self._published_brand_domain())

    def _published_brand_domain(self, prefix=''):
        """Esclude le marche "Non pubblicare sul sito" (2026-12-11). I prodotti senza marca restano."""
        excluded = self.env['ke.product.brand'].with_context(active_test=False).search(
            [('ps_exclude', '=', True)]).ids
        return [(f'{prefix}ke_brand_id', 'not in', excluded)] if excluded else []

    def _unpublished_on_ps(self):
        """Prodotti già su PS da togliere dal negozio: archiviati in Odoo, "Sync PS attiva" tolta,
        oppure marca "Non pubblicare sul sito" (2026-12-11)."""
        Tmpl = self.env['product.template'].with_context(active_test=False)
        excluded = self.env['ke.product.brand'].with_context(active_test=False).search(
            [('ps_exclude', '=', True)]).ids
        domain = ['|', '|', ('active', '=', False), ('ps_sync_enabled', '=', False),
                  ('ke_brand_id', 'in', excluded or [0])]
        templates = Tmpl.search([('ps_product_id', '>', 0)] + domain)
        variants = self.env['product.product'].with_context(active_test=False).search(
            [('ps_variant_product_id', '>', 0)]
            + ['|', '|', ('product_tmpl_id.active', '=', False), ('product_tmpl_id.ps_sync_enabled', '=', False),
               ('product_tmpl_id.ke_brand_id', 'in', excluded or [0])])
        return templates, variants

    # ------------------------------------------------------------------
    # Giacenza, prezzo, categoria, marca
    # ------------------------------------------------------------------

    def _free_qty_by_variant(self, variants, warehouse=None):
        """
        Disponibilità libera (quantità − riservato) per variante nel magazzino,
        dalle ubicazioni interne sotto la sua ubicazione vista — regola di
        CLAUDE.md: mai qty_available con context 'warehouse' sul template,
        che su questo Odoo ignora il magazzino.
        """
        warehouse = warehouse or self._warehouse()
        result = dict.fromkeys(variants.ids, 0)
        if not warehouse or not variants:
            return result
        groups = self.env['stock.quant']._read_group(
            [('product_id', 'in', variants.ids),
             ('location_id', 'child_of', warehouse.view_location_id.id),
             ('location_id.usage', '=', 'internal')],
            ['product_id'], ['quantity:sum', 'reserved_quantity:sum'],
        )
        for product, qty, reserved in groups:
            result[product.id] = max(int((qty or 0) - (reserved or 0)), 0)
        return result

    def _pricelist(self):
        pl_id = int(self._param('pricelist_id') or 0)
        return self.env['product.pricelist'].browse(pl_id).exists() if pl_id else self.env['product.pricelist']

    def _ps_price(self, product):
        """
        Prezzo per PrestaShop, IVA esclusa (l'IVA la aggiunge PS dal gruppo
        regole): dal "Listino PrestaShop" se impostato, altrimenti il prezzo
        di vendita (per una variante lst_price, che comprende il prezzo
        della variante di ke_product_catalog).
        """
        pricelist = self._pricelist()
        if pricelist:
            price = pricelist._get_product_price(product, 1.0, currency=self.env.company.currency_id)
        else:
            price = product.lst_price if product._name == 'product.product' else product.list_price
        tax = product.taxes_id.filtered(lambda t: t.type_tax_use == 'sale' and t.amount_type == 'percent')[:1]
        if tax and tax.price_include:
            price = price / (1 + tax.amount / 100.0)
        return round(price, 6)

    def _is_zero_price(self, tmpl):
        """
        Sul negozio costerebbe 0,00 € (2026-12-09: 7 prodotti online a zero): non si esporta e il suo prezzo
        non si manda. Famiglia: basta una variante a zero, perché i prezzi delle combinazioni dipendono dal
        padre. Il prezzo del padre a zero non conta se tutte le varianti ne hanno uno.
        """
        products = tmpl.product_variant_ids if self._is_configurable(tmpl) else tmpl
        return any(self._ps_price(p) < 0.005 for p in products)

    def split_zero_price(self, templates):
        """(esportabili, a prezzo zero)."""
        zero = templates.filtered(self._is_zero_price)
        return templates - zero, zero

    def _ps_category_id(self, tmpl):
        """Categoria PS del prodotto (product.template._ke_ps_category); 0 = predefinita."""
        return tmpl._ke_ps_category().ps_id or 0

    def _force_texts(self):
        # force_texts del job: "Aggiorna su sito" di un prodotto manda sempre i testi di Odoo (2026-12-22).
        return getattr(self, '_job_force_texts', False) or self.env['ir.config_parameter'].sudo().get_param(
            'ke_prestashop_sync.force_texts') in ('True', '1')

    def _find_existing(self, reference, barcode, exclude=()):
        """Prodotto già su PS con questo riferimento o, in mancanza, questo EAN; 0 se nessuno."""
        ps_id = self.client.find_product_by_reference(reference) if reference else None
        if not ps_id and barcode and hasattr(self.client, 'find_product_by_barcode'):
            ps_id = self.client.find_product_by_barcode(barcode)
        return 0 if not ps_id or ps_id in exclude else int(ps_id)

    def _separate_variants(self):
        """Modalità "varianti come prodotti separati" (impostazione, 2026-11-13)."""
        return (getattr(self, '_family_mode', None) or self._param('family_mode')) == 'separate'

    def _keep_legacy(self):
        return self.env['ir.config_parameter'].sudo().get_param('ke_prestashop_sync.keep_legacy_products') in ('True', '1')

    def _retire_legacy_variants(self, tmpl, ps_id, lines):
        """
        Varianti di una famiglia che sul negozio erano prodotti separati
        (catalogo di produzione, 2026-11-13: 3.058 prodotti semplici, nessuna
        combinazione): disattivati con redirect 301 alla famiglia appena
        pubblicata. Solo varianti con la combinazione già creata.
        """
        if self._keep_legacy():
            return 0
        retired = 0
        for variant in tmpl.product_variant_ids.filtered(lambda v: v.ps_combination_id and not v.ps_legacy_product_id):
            legacy = (variant.ps_variant_product_id if variant.ps_variant_product_id != ps_id else 0) or \
                self._find_existing(self._ps_reference(variant.default_code), variant.barcode or '', exclude=(ps_id,))
            if not legacy:
                continue
            try:
                self.client.retire_product(legacy, ps_id)
            except Exception as exc:
                lines.append(f'[ERR] {variant.display_name}: prodotto PS {legacy} non disattivato: {exc}')
                continue
            variant.write({'ps_legacy_product_id': legacy})
            lines.append(f'[SOSTITUITO] {variant.display_name}: prodotto PS {legacy} disattivato, redirect 301 → {ps_id}')
            retired += 1
        return retired

    def _stale_combinations(self, variants):
        """
        {riferimento: [(id combinazione, id prodotto PS)]}: combinazioni rimaste su PS dopo lo spostamento di una
        variante in un'altra famiglia (2026-12-14: BM1322, BM189). Nessuna sync le aggiorna più: resterebbero in
        vendita con la giacenza ferma. Solo quelle di un prodotto PS collegato a un prodotto Odoo attivo (quelli
        archiviati l'export li disattiva) e che nessuna variante Odoo, anche archiviata, usa.
        """
        refs = [r for r in (self._ps_reference(v.default_code) for v in variants) if r]
        found = self.client.find_combinations_by_reference(refs) if refs else []
        if not found:
            return {}
        known = set(self.env['product.template'].search(
            [('ps_product_id', 'in', [f[1] for f in found if f[1]])]).mapped('ps_product_id'))
        linked = set(self.env['product.product'].with_context(active_test=False).search(
            [('ps_combination_id', 'in', [f[0] for f in found])]).mapped('ps_combination_id'))
        stale = {}
        for combo_id, product_id, reference in found:
            if product_id in known and combo_id not in linked:
                stale.setdefault(reference, []).append((combo_id, product_id))
        return stale

    def _remove_stale_combinations(self, variant, stale, lines):
        """Cancella da PS le vecchie combinazioni della variante, appena creata quella nuova."""
        for combo_id, product_id in stale.pop(PsApiClient._clean_reference(
                self._ps_reference(variant.default_code)), []):
            try:
                self.client.delete_combination(combo_id)
            except Exception as exc:
                _log.warning('combinazione PS %s non tolta: %s', combo_id, exc)
                lines.append(f'[ERR] {variant.display_name}: vecchia combinazione PS {combo_id} del prodotto '
                             f'{product_id} non tolta, va cancellata a mano sul negozio: {exc}')
                continue
            lines.append(f'[TOLTA] {variant.display_name}: vecchia combinazione PS {combo_id} del prodotto '
                         f'{product_id} (variante spostata)')

    def _force_category(self, tmpl=None):
        """Sostituire la categoria sul negozio: con l'opzione delle Impostazioni o se è forzata sul prodotto (scelta esplicita)."""
        if tmpl is not None and tmpl.ps_category_override_id:
            return True
        return self.env['ir.config_parameter'].sudo().get_param('ke_prestashop_sync.force_category') in ('True', '1')

    def _ps_manufacturer_id(self, brand, lines):
        """
        Marca PS della marca di catalogo: quella salvata sulla marca, poi per
        nome normalizzato (anche nomi alternativi) tra le marche PS, se manca
        la crea (deciso con l'utente il 2026-11-05). 0 se il prodotto non ha marca.
        """
        if not brand:
            return 0
        if brand.ps_manufacturer_id:
            return brand.ps_manufacturer_id
        from odoo.addons.ke_product_catalog.models.product_brand import brand_key
        if not hasattr(self, '_ps_manufacturers'):
            self._ps_manufacturers = {brand_key(m['name']): m['id'] for m in self.client.get_manufacturers()}
        ps_id = next((self._ps_manufacturers[k] for k in
                      [brand_key(brand.name)] + [brand_key(a.name) for a in brand.alias_ids]
                      if k in self._ps_manufacturers), 0)
        if not ps_id:
            ps_id = self.client.create_manufacturer(brand.name)
            if ps_id:
                self._ps_manufacturers[brand_key(brand.name)] = ps_id
                lines.append(f'[MARCA→PS] {brand.name} creata su PS (id={ps_id})')
        if ps_id:
            brand.sudo().ps_manufacturer_id = ps_id
        return ps_id

    def _ps_lang(self):
        """Lingua Odoo dei testi per PS (il negozio è in italiano)."""
        return self._param('odoo_lang') or 'it_IT'

    @staticmethod
    def _odoo_lang_for(ps_lang, odoo_codes):
        """Lingua Odoo di una lingua PS: stesso codice ("fr-fr" → fr_FR), altrimenti la stessa lingua (fr_BE)."""
        code = (ps_lang.get('language_code') or '').replace('-', '_')
        exact = f'{code[:2].lower()}_{code[3:].upper()}' if len(code) == 5 else ''
        if exact in odoo_codes:
            return exact
        prefix = (code[:2] or ps_lang.get('iso_code', '')[:2]).lower()
        return next((c for c in sorted(odoo_codes) if c.split('_')[0] == prefix), '')

    def _ps_lang_map(self):
        """
        {id lingua PS: lingua Odoo} delle lingue attive del negozio oltre alla
        principale (export multilingua, 2026-11-13). Mai en_US: è il ripiego
        tecnico di Odoo, spesso con i testi della lingua principale.
        """
        if getattr(self, '_lang_map', None) is None:
            client = getattr(self, 'client', None)
            try:
                ps_langs = client.get_languages() if hasattr(client, 'get_languages') else []
            except Exception as exc:
                _log.warning('Lingue PrestaShop non lette, export solo nella lingua principale: %s', exc)
                ps_langs = []
            odoo_codes = set(self.env['res.lang'].search([('active', '=', True)]).mapped('code')) - {'en_US'}
            main = self._ps_lang()
            main_id = getattr(client, '_lang_id', 1)
            self._lang_map = {}
            for lang in ps_langs:
                if not lang.get('active') or lang['id'] == main_id:
                    continue
                code = self._odoo_lang_for(lang, odoo_codes)
                if code and code != main:
                    self._lang_map[lang['id']] = code
        return self._lang_map

    def _ps_translations(self, tmpl):
        """Testi del prodotto nelle altre lingue del negozio, solo quelli propri di ogni lingua in Odoo."""
        main = self._ps_lang()
        out = {}
        for ps_lang_id, code in self._ps_lang_map().items():
            texts = tmpl._ke_web_texts_lang(code, main)
            if texts:
                out[ps_lang_id] = {
                    'name': texts.get('name', ''),
                    'link_rewrite': texts.get('slug', ''),
                    'description_short': texts.get('short_description', ''),
                    'description': texts.get('description', ''),
                    'meta_title': texts.get('meta_title', ''),
                    'meta_description': texts.get('meta_description', ''),
                }
        return out

    def _ps_product_vals(self, tmpl, lines, reference='', ean13=''):
        """Dati del prodotto (padre) da creare o aggiornare su PS."""
        tmpl = tmpl.with_context(lang=self._ps_lang())
        category_id = self._ps_category_id(tmpl)
        if not category_id and tmpl.categ_id:
            lines.append(f'[CATEGORIA] {tmpl.name}: categoria Odoo "{tmpl.categ_id.display_name}" '
                         f'non mappata, usata la categoria PS predefinita')
        # Testi del sito (scheda "Sito web", ke_product_catalog): quelli
        # compilati, altrimenti la proposta automatica (URL breve e pulito,
        # punti elenco veri); il nome resta quello del prodotto finché non si
        # compila "Nome sul sito".
        texts = tmpl._ke_web_texts()
        return {
            'name': texts['name'],
            'reference': self._ps_reference(reference),
            'ean13': ean13,
            'price': self._ps_price(tmpl),
            'description_short': texts['short_description'] or tmpl.description_sale or '',
            'description': texts['description'],
            'meta_title': texts['meta_title'],
            'meta_description': texts['meta_description'],
            'link_rewrite': texts['slug'],
            'category_id': category_id,
            'extra_category_ids': tmpl._ke_ps_extra_category_ids(category_id),
            'translations': self._ps_translations(tmpl),
            'manufacturer_id': self._ps_manufacturer_id(tmpl.ke_brand_id, lines),
            **self._ps_dimensions(tmpl),
        }

    @staticmethod
    def _ps_reference(code):
        """Riferimento sul sito: lo SKU senza il "+" finale (convenzione Amazon dei pezzi rietichettati)."""
        return (code or '').strip().rstrip('+')

    @staticmethod
    def _ps_dimensions(tmpl):
        """Dimensioni (cm) e peso (kg) per il calcolo della spedizione su PS (ke_product_dimensions)."""
        get = lambda field: float(tmpl[field] or 0.0) if field in tmpl._fields else 0.0
        return {'width': get('product_width'), 'height': get('product_height'),
                'depth': get('product_length'), 'weight': get('weight')}

    def _push_stock(self, tmpl, lines, qty_by_variant=None):
        """Allinea su PS la giacenza del prodotto (o di ogni combinazione). Ritorna (ok, skip)."""
        variants = tmpl.product_variant_ids
        qty_by_variant = qty_by_variant or self._free_qty_by_variant(variants)
        stock_recs = self.client.get_stock_availables(tmpl.ps_product_id)
        ok = skip = 0
        if self._is_configurable(tmpl):
            by_combo = {int(s['id_product_attribute']): s for s in stock_recs
                        if int(s.get('id_product_attribute', 0)) != 0}
            targets = [(by_combo.get(v.ps_combination_id), v.ps_combination_id, qty_by_variant.get(v.id, 0), v.display_name)
                       for v in variants if v.ps_combination_id]
        else:
            main = next((s for s in stock_recs if int(s.get('id_product_attribute', 0)) == 0),
                        stock_recs[0] if stock_recs else None)
            targets = [(main, 0, sum(qty_by_variant.get(v.id, 0) for v in variants), tmpl.name)]
        for stock_rec, combo_id, qty, label in targets:
            if not stock_rec:
                lines.append(f'[SKIP] {label}: nessuna giacenza PS per la combinazione {combo_id}')
                skip += 1
                continue
            ps_qty = int(stock_rec.get('quantity', 0) or 0)
            if ps_qty == int(qty):
                skip += 1
                continue
            self.client.update_stock_available(
                stock_id=int(stock_rec['id']), ps_product_id=tmpl.ps_product_id,
                ps_attribute_id=int(stock_rec.get('id_product_attribute', 0) or 0), quantity=qty,
            )
            lines.append(f'[STOCK] {label}: {ps_qty} → {int(qty)}')
            ok += 1
        if self._is_configurable(tmpl):
            self._ensure_default_in_stock(
                tmpl, [(combo_id, int(qty), label) for stock_rec, combo_id, qty, label in targets if stock_rec],
                lines)
        return ok, skip

    def _ensure_default_in_stock(self, tmpl, combos, lines):
        """Combinazione predefinita sempre disponibile, se ce n'è una.

        PS apre la pagina sulla predefinita e, quando è a zero mentre altre
        hanno giacenza, nelle liste mostra "Prodotto disponibile con diverse
        opzioni". Si cambia solo se la predefinita attuale è a zero: con
        giacenza resta quella scelta (anche a mano dal back office).
        combos: [(combo_id, quantità, etichetta)] nell'ordine delle varianti Odoo.
        """
        available = [c for c in combos if c[1] > 0]
        if not available or len(available) == len(combos):
            return
        qty_by_combo = {c[0]: c[1] for c in combos}
        current = self.client.get_default_combination(tmpl.ps_product_id)
        if qty_by_combo.get(current, 0) > 0:
            return
        combo_id, _qty, label = available[0]
        self.client.set_default_combination(tmpl.ps_product_id, combo_id)
        lines.append(f'[PREDEFINITA] {tmpl.name}: combinazione predefinita → {label} (disponibile)')

    def _tick(self, log_rec, done, total, lines, counters):
        """Aggiorna il log con l'avanzamento (ogni _PROGRESS_EVERY elementi),
        committa e restituisce True se l'utente ha chiesto l'interruzione.
        """
        if done % self._PROGRESS_EVERY and done != total:
            return False
        _log.info('PS sync %s: %s/%s', log_rec.sync_type, done, total)
        log_rec.write({
            'progress_done': done,
            'progress_total': total,
            'log_lines': '\n'.join(lines[-1000:]),
            **counters,
        })
        log_rec.env.cr.commit()
        log_rec.invalidate_recordset(['cancel_requested'])
        return log_rec.cancel_requested

    @staticmethod
    def _finalize_cancelled(log_rec, lines, counters):
        lines.append('[STOP] Sincronizzazione interrotta dall\'utente')
        log_rec.write({
            'state': 'cancelled',
            'end_date': fields.Datetime.now(),
            'log_lines': '\n'.join(lines),
            **counters,
        })
        log_rec.env.cr.commit()

    # ------------------------------------------------------------------
    # 1. Sync stock Odoo → PrestaShop
    # ------------------------------------------------------------------

    def sync_stock_to_prestashop(self, log_rec, product_ids=None):
        """
        Per ogni prodotto Odoo già su PS (ps_product_id > 0, Sync PS attiva)
        allinea la giacenza su PS alla disponibilità libera nel magazzino
        PrestaShop, anche quando è zero. Prodotti semplici e combinazioni.
        A turni come l'export (2026-12-23, _turn_over): il resto (product_ids)
        va in un nuovo job; i prodotti separati delle varianti nell'ultimo turno.
        """
        domain = [
            ('ps_product_id', '>', 0),
            ('ps_sync_enabled', '=', True),
            ('type', '=', 'consu'),
        ]
        if product_ids:
            domain.append(('id', 'in', product_ids))
        products = self._product_templates(domain)
        qty_by_variant = self._free_qty_by_variant(products.product_variant_ids)

        total = len(products)
        ok = skip = err = 0
        lines = []
        self._turn_remaining(log_rec, total)
        started = self._start_turn()
        requeued = False

        for i, tmpl in enumerate(products, 1):
            ps_id = tmpl.ps_product_id
            try:
                done, skipped = self._push_stock(tmpl, lines, qty_by_variant)
                ok += done
                skip += skipped
                if done:
                    tmpl.write({'ps_last_sync_date': fields.Datetime.now()})
            except Exception as exc:
                _log.warning('sync_stock: errore %s (ps_id=%s): %s', tmpl.name, ps_id, exc)
                lines.append(f'[ERR] {tmpl.name} (ps_id={ps_id}): {exc}')
                err += 1

            counters = {'products_total': ok + skip + err, 'products_updated': ok,
                        'products_skipped': skip, 'products_error': err}
            if self._tick(log_rec, i, total, lines, counters):
                self._finalize_cancelled(log_rec, lines, counters)
                return ok, skip, err
            if self._turn_over(log_rec, products, i, started, lines, 'sync_stock_to_prestashop'):
                requeued = True
                break

        # Modalità prodotti separati: le varianti col loro prodotto PS (nell'ultimo turno).
        variants = self.env['product.product'] if requeued else self.env['product.product'].search([
            ('ps_variant_product_id', '>', 0), ('product_tmpl_id.ps_sync_enabled', '=', True)]
            + self._published_brand_domain('product_tmpl_id.'))
        if variants:
            qty_v = self._free_qty_by_variant(variants)
            for variant in variants:
                try:
                    if self._push_variant_stock(variant, lines, qty_v.get(variant.id, 0)):
                        ok += 1
                    else:
                        skip += 1
                except Exception as exc:
                    lines.append(f'[ERR] {variant.display_name} (ps_id={variant.ps_variant_product_id}): {exc}')
                    err += 1

        log_rec.write({
            'state': 'done' if err == 0 else 'error',
            'products_total': ok + skip + err,
            'products_updated': ok,
            'products_skipped': skip,
            'products_error': err,
            'end_date': fields.Datetime.now(),
            'log_lines': '\n'.join(lines),
        })
        self.env.cr.commit()
        return ok, skip, err

    # ------------------------------------------------------------------
    # 2. Sync prezzi Odoo → PrestaShop
    # ------------------------------------------------------------------

    def _ps_prices(self, product_ids, combo_ids):
        """Prezzi PS di prodotti e combinazioni letti in blocco (2026-12-11). Se la lettura in blocco non
        riesce si torna alla lettura uno per uno (dizionari vuoti), lenta ma come prima."""
        try:
            return (self.client.get_product_prices(product_ids),
                    self.client.get_combination_prices(combo_ids))
        except Exception as exc:   # noqa: BLE001
            _log.warning('sync_prices: lettura prezzi in blocco non riuscita, uno per uno: %s', exc)
            return {}, {}

    def _ps_product_price(self, ps_prices, ps_id):
        """Prezzo PS del prodotto: dalla lettura in blocco; se lì non c'è, dalla scheda (che dice se il
        prodotto non esiste più su PS: PsResourceNotFound, il collegamento si azzera)."""
        price = ps_prices.get(ps_id)
        if price is None:
            price = float(self.client.get_product(ps_id).get('price', 0) or 0)
        return price

    def sync_prices_to_prestashop(self, log_rec, product_ids=None):
        """
        Per ogni prodotto Odoo con ps_product_id > 0 e ps_sync_enabled=True,
        confronta list_price con il prezzo su PS e aggiorna se diverso.
        Per i prodotti configurabili allinea anche l'impatto prezzo (price_extra)
        di ogni combinazione collegata. I prezzi PS si leggono in blocco all'inizio (_ps_prices).
        A turni come la sync quantità (2026-12-23): il resto (product_ids) in un nuovo job,
        i prodotti separati delle varianti nell'ultimo turno.
        """
        domain = [
            ('ps_product_id', '>', 0),
            ('ps_sync_enabled', '=', True),
        ]
        if product_ids:
            domain.append(('id', 'in', product_ids))
        products = self._product_templates(domain)
        separate = self.env['product.product'].search([
            ('ps_variant_product_id', '>', 0), ('product_tmpl_id.ps_sync_enabled', '=', True)]
            + self._published_brand_domain('product_tmpl_id.'))
        combos = products.filtered(lambda t: len(t.product_variant_ids) > 1).product_variant_ids.filtered(
            'ps_combination_id')
        ps_prices, combo_prices = self._ps_prices(
            products.mapped('ps_product_id') + separate.mapped('ps_variant_product_id'),
            combos.mapped('ps_combination_id'))

        total = len(products)
        ok = skip = err = 0
        lines = []
        zero_price = self.env['product.template']
        self._turn_remaining(log_rec, total)
        started = self._start_turn()

        for i, tmpl in enumerate(products, 1):
            ps_id = tmpl.ps_product_id
            try:
                ps_price = self._ps_product_price(ps_prices, ps_id)
                zero = self._is_zero_price(tmpl)
                odoo_price = self._ps_price(tmpl)

                if zero:
                    # Il prezzo sul negozio (anche delle combinazioni) resta quello che è.
                    zero_price |= tmpl
                    lines.append(f'[PREZZO ZERO] {tmpl.display_name}: prezzo non inviato')
                    skip += 1
                elif abs(ps_price - odoo_price) < 0.001:
                    skip += 1
                else:
                    self.client.update_product_price(ps_id, odoo_price)
                    tmpl.write({'ps_last_sync_date': fields.Datetime.now()})
                    lines.append(f'[OK] {tmpl.name}: {ps_price:.4f} → {odoo_price:.4f}')
                    ok += 1

                # --- Combinazioni: impatto prezzo ---
                if not zero and len(tmpl.product_variant_ids) > 1:
                    for variant in tmpl.product_variant_ids:
                        if not variant.ps_combination_id:
                            continue
                        try:
                            impact = round(self._ps_price(variant) - odoo_price, 6)
                            cur = combo_prices.get(variant.ps_combination_id)
                            if cur is None:
                                cur = float(self.client.get_combination(variant.ps_combination_id).get('price', 0) or 0)
                            if abs(cur - impact) < 0.001:
                                skip += 1
                                continue
                            self.client.update_combination_price(
                                variant.ps_combination_id, impact)
                            lines.append(
                                f'[OK combo] {variant.display_name}: '
                                f'{cur:.4f} → {impact:.4f}')
                            ok += 1
                        except Exception as exc:
                            _log.warning('sync_prices combo %s: %s',
                                         variant.display_name, exc)
                            lines.append(
                                f'[ERR combo] {variant.display_name}: {exc}')
                            err += 1

            except PsResourceNotFound:
                tmpl.write({'ps_product_id': 0})
                lines.append(
                    f'[ORPHAN] {tmpl.name}: ps_id={ps_id} inesistente su PS, '
                    f'link azzerato (riesporta per ricrearlo)')
                skip += 1
            except Exception as exc:
                _log.warning('sync_prices: errore prodotto %s (ps_id=%s): %s', tmpl.name, ps_id, exc)
                lines.append(f'[ERR] {tmpl.name} (ps_id={ps_id}): {exc}')
                err += 1

            counters = {'products_total': ok + skip + err, 'products_updated': ok,
                        'products_skipped': skip, 'products_error': err}
            if self._tick(log_rec, i, total, lines, counters):
                self._finalize_cancelled(log_rec, lines, counters)
                return ok, skip, err
            if self._turn_over(log_rec, products, i, started, lines, 'sync_prices_to_prestashop'):
                separate = separate.browse()
                break

        for variant in separate:
            try:
                ps_price = self._ps_product_price(ps_prices, variant.ps_variant_product_id)
                odoo_price = self._ps_price(variant)
                if odoo_price < 0.005:
                    zero_price |= variant.product_tmpl_id
                    lines.append(f'[PREZZO ZERO] {variant.display_name}: prezzo non inviato')
                    skip += 1
                    continue
                if abs(ps_price - odoo_price) < 0.001:
                    skip += 1
                    continue
                self.client.update_product_price(variant.ps_variant_product_id, odoo_price)
                lines.append(f'[OK] {variant.display_name}: {ps_price:.4f} → {odoo_price:.4f}')
                ok += 1
            except PsResourceNotFound:
                variant.write({'ps_variant_product_id': 0})
                lines.append(f'[ORPHAN] {variant.display_name}: prodotto PS inesistente, link azzerato')
                skip += 1
            except Exception as exc:
                lines.append(f'[ERR] {variant.display_name}: {exc}')
                err += 1

        log_rec.write({
            'state': 'done' if err == 0 else 'error',
            'zero_price_tmpl_ids': [(6, 0, zero_price.ids)],
            'products_total': ok + skip + err,
            'products_updated': ok,
            'products_skipped': skip,
            'products_error': err,
            'end_date': fields.Datetime.now(),
            'log_lines': '\n'.join(lines),
        })
        self.env.cr.commit()
        return ok, skip, err

    # ------------------------------------------------------------------
    # Helper
    # ------------------------------------------------------------------

    def _barcode_taken(self, ean13, exclude_tmpl_id=None):
        """Restituisce True se l'EAN è già assegnato a un altro product.template."""
        if not ean13:
            return False
        domain = [('barcode', '=', ean13)]
        if exclude_tmpl_id:
            domain.append(('id', '!=', exclude_tmpl_id))
        return bool(self.env['product.template'].search(domain, limit=1))

    # ------------------------------------------------------------------
    # 3. Import prodotti PS → Odoo
    # ------------------------------------------------------------------

    def _fill_from_ps(self, tmpl, ps_id, ps_prod, lines):
        """Collega un prodotto già in Odoo e compila dal negozio solo i campi vuoti. Ritorna i campi compilati."""
        reference = ps_prod.get('reference', '') or ''
        ean13 = ps_prod.get('ean13', '') or ''
        price = float(ps_prod.get('price', 0) or 0)
        filled = {}
        if price and not tmpl.list_price:
            filled['list_price'] = price
        # In una famiglia i codici stanno sulle varianti, non sul prodotto.
        if not self._is_configurable(tmpl):
            if reference and not tmpl.default_code:
                filled['default_code'] = reference
            if ean13 and not tmpl.barcode:
                if self._barcode_taken(ean13, exclude_tmpl_id=tmpl.id):
                    lines.append(f'[WARN] {tmpl.name} (ps_id={ps_id}): EAN {ean13} già usato da altro prodotto, barcode non impostato')
                else:
                    filled['barcode'] = ean13
        tmpl.write({'ps_product_id': ps_id, 'ps_last_sync_date': fields.Datetime.now(), **filled})
        return filled

    def refresh_products_from_ps(self, log_rec, product_ids):
        """
        "Aggiorna da sito" sulla scheda prodotto (2026-12-21): solo questi prodotti, mai prodotti nuovi. Senza
        collegamento li cerca sul negozio per riferimento o EAN (le famiglie no: i codici sono delle varianti).
        """
        labels = {'list_price': 'prezzo', 'default_code': 'riferimento', 'barcode': 'EAN'}
        Tmpl = self.env['product.template'].with_context(active_test=False)
        updated = err = 0
        lines = []
        for tmpl in Tmpl.browse(product_ids).exists():
            try:
                ps_id = tmpl.ps_product_id
                if not ps_id and not self._is_configurable(tmpl):
                    ps_id = self._find_existing(self._ps_reference(tmpl.default_code or ''), tmpl.barcode or '')
                    other = ps_id and Tmpl.search([('ps_product_id', '=', ps_id), ('id', '!=', tmpl.id)], limit=1)
                    if other:
                        raise ValueError(f'il prodotto {ps_id} del negozio è già collegato a "{other.display_name}"')
                if not ps_id:
                    raise ValueError('non trovato sul negozio (nessun collegamento)')
                ps_prod = self.client.get_product(ps_id)
                if not ps_prod:
                    raise ValueError(f'il prodotto {ps_id} non esiste più sul negozio')
                filled = self._fill_from_ps(tmpl, ps_id, ps_prod, lines)
                lines.append(f'[UPD] {tmpl.name} (ps_id={ps_id}): ' + (
                    'compilati ' + ', '.join(labels[f] for f in filled) if filled
                    else 'collegamento verificato, nessun campo vuoto da compilare'))
                updated += 1
            except Exception as exc:
                _log.warning('refresh_products: errore %s: %s', tmpl.name, exc)
                lines.append(f'[ERR] {tmpl.name}: {exc}')
                err += 1
        log_rec.write({
            'state': 'error' if err else 'done', 'products_total': updated + err, 'products_updated': updated,
            'products_error': err, 'end_date': fields.Datetime.now(), 'log_lines': '\n'.join(lines),
        })
        self.env.cr.commit()
        return updated, err

    def import_products_from_ps(self, log_rec, limit=0, update_existing=True):
        """
        Scarica il catalogo da PrestaShop e crea/aggiorna prodotti in Odoo.
        Matching: ps_product_id > reference (default_code) > ean13.
        """
        product_type = self._param('odoo_product_type', 'consu')

        ps_ids = self.client.get_product_ids()
        if limit:
            ps_ids = ps_ids[:limit]

        total = len(ps_ids)
        created = updated = skipped = err = 0
        lines = []
        ProductTmpl = self.env['product.template']

        for i, ps_id in enumerate(ps_ids, 1):
            try:
                ps_prod = self.client.get_product(ps_id)
                name = self.client.get_product_name(ps_prod)
                reference = ps_prod.get('reference', '') or ''
                ean13 = ps_prod.get('ean13', '') or ''
                price = float(ps_prod.get('price', 0) or 0)
                description = _strip_html(
                    self.client.get_product_description(ps_prod, 'description_short'))

                # Cerca il prodotto esistente
                tmpl = ProductTmpl.search([('ps_product_id', '=', ps_id)], limit=1)
                if not tmpl and reference:
                    tmpl = ProductTmpl.search([('default_code', '=', reference)], limit=1)
                if not tmpl and ean13:
                    tmpl = ProductTmpl.search([('barcode', '=', ean13)], limit=1)

                if tmpl and not update_existing:
                    skipped += 1
                elif tmpl:
                    self._fill_from_ps(tmpl, ps_id, ps_prod, lines)
                    lines.append(f'[UPD] {name} (ps_id={ps_id})')
                    updated += 1
                else:
                    barcode_val = False
                    if ean13:
                        if self._barcode_taken(ean13):
                            lines.append(f'[WARN] {name} (ps_id={ps_id}): EAN {ean13} già usato da altro prodotto, barcode non impostato')
                        else:
                            barcode_val = ean13
                    vals = {
                        'name': name,
                        'type': product_type,
                        'list_price': price,
                        'default_code': reference,
                        'barcode': barcode_val,
                        'description_sale': description,
                        'ps_product_id': ps_id,
                        'ps_sync_enabled': True,
                        'ps_last_sync_date': fields.Datetime.now(),
                    }
                    ProductTmpl.create(vals)
                    lines.append(f'[NEW] {name} (ps_id={ps_id})')
                    created += 1

            except Exception as exc:
                _log.warning('import_products: errore ps_id=%s: %s', ps_id, exc)
                lines.append(f'[ERR] ps_id={ps_id}: {exc}')
                err += 1

            counters = {'products_total': created + updated + skipped + err,
                        'products_created': created, 'products_updated': updated,
                        'products_skipped': skipped, 'products_error': err}
            if self._tick(log_rec, i, total, lines, counters):
                self._finalize_cancelled(log_rec, lines, counters)
                return created, updated, skipped, err

        log_rec.write({
            'state': 'done' if err == 0 else 'error',
            'products_total': created + updated + skipped + err,
            'products_created': created,
            'products_updated': updated,
            'products_skipped': skipped,
            'products_error': err,
            'end_date': fields.Datetime.now(),
            'log_lines': '\n'.join(lines),
        })
        self.env.cr.commit()
        return created, updated, skipped, err

    # ------------------------------------------------------------------
    # 4. Export prodotti Odoo → PS
    # ------------------------------------------------------------------

    @staticmethod
    def _is_configurable(tmpl):
        return len(tmpl.product_variant_ids) > 1

    def export_candidates(self, product_ids=None, full_resync=False,
                          only_in_stock=False, warehouse_id=None):
        """Recordset dei product.template che verrebbero esportati con le
        opzioni date (stessa selezione usata da export_products_to_ps).

        only_in_stock=True → esclude i prodotti con disponibilità libera
        (`free_qty` = on-hand meno riservato) <= 0 nel magazzino indicato da
        warehouse_id (default: il Magazzino PrestaShop configurato). È forzato
        anche quando è attivo il filtro-per-magazzino nelle impostazioni.
        """
        # Prodotti scelti a mano: vale solo la spunta del wizard, non il default.
        want_stock = only_in_stock or (not product_ids and self._export_only_in_stock())
        if warehouse_id:
            wh = self.env['stock.warehouse'].browse(warehouse_id).exists()
        else:
            wh = self._warehouse()

        domain = [('type', '!=', 'service'), ('ps_sync_enabled', '=', True)] + self._published_brand_domain()
        if product_ids:
            domain = [('id', 'in', product_ids)]
        if want_stock:
            domain.append(('id', 'in', self._in_stock_template_ids(wh)))

        products = self.env['product.template'].search(domain)
        if not product_ids and not full_resync:
            products = products.filtered(
                lambda t: not t.ps_product_id or self._is_configurable(t))
        return products

    def _in_stock_template_ids(self, warehouse):
        """ID dei product.template con almeno una variante a disponibilità
        libera > 0 nel magazzino (da stock.quant, vedi _free_qty_by_variant)."""
        if not warehouse:
            return []
        quants = self.env['stock.quant'].search([
            ('location_id', 'child_of', warehouse.view_location_id.id),
            ('location_id.usage', '=', 'internal'),
            ('quantity', '>', 0),
        ])
        variants = quants.product_id
        qty = self._free_qty_by_variant(variants, warehouse)
        return variants.filtered(lambda v: qty.get(v.id, 0) > 0).product_tmpl_id.ids

    def _start_turn(self):
        """Inizio di un turno del cron: azzera il limite rigido per le immagini."""
        started = time.monotonic()
        self._deadline = started + self._TURN_HARD_LIMIT_S
        self._images_cut = False
        return started

    @staticmethod
    def _turn_remaining(log_rec, remaining):
        """Avanzamento a turni (ke_sync_progress, 2026-12-29): quanti elementi restano
        dell'operazione all'inizio di questo turno. Salvato con il primo commit del turno."""
        log_rec.write({'run_remaining': remaining})

    def _turn_over(self, log_rec, products, i, started, lines, method):
        """
        Fine del turno di una sync quantità o prezzi (2026-12-23): la coda gira dentro un'azione
        pianificata, e oltre il limite di tempo di Odoo il server riparte e il job si perde. Finito il
        tempo (_EXPORT_TIME_BUDGET_S), i prodotti dopo l'i-esimo vanno in un nuovo job dello stesso
        tipo, in fondo alla coda: prima passano gli altri job (import ordini, prezzi). True = turno finito.
        """
        if i >= len(products) or time.monotonic() - started <= self._EXPORT_TIME_BUDGET_S:
            return False
        rest = products[i:]
        Log = self.env['ke.prestashop.sync.log']
        label = dict(Log._fields['sync_type'].selection).get(log_rec.sync_type, log_rec.sync_type)
        lines.append(f'[CONTINUA] turno finito: restano {len(rest)} prodotti, accodato il turno successivo')
        Log.enqueue(log_rec.sync_type, method,
                    label=f'{label} (segue, {len(rest)} prodotti) — {fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}',
                    root_log=log_rec, product_ids=rest.ids)
        return True

    def _out_of_time(self):
        deadline = getattr(self, '_deadline', None)
        return deadline is not None and time.monotonic() > deadline

    def _categories_first(self, log_rec, **export_kwargs):
        """
        Albero del sito da Odoo (2026-11-29): prima di esportare si rilegge l'albero del negozio. Se una
        categoria pubblicata è senza categoria sul negozio (cancellata là o nuova in Odoo), i prodotti
        finirebbero in categorie inesistenti: si accoda la sincronizzazione delle categorie e dopo di
        essa di nuovo questo export, e il turno finisce qui. True = export rimandato.
        """
        if self._param('category_tree_from_odoo') not in ('True', '1'):
            return False
        self.env['ke.prestashop.category']._sync_from_prestashop(self.client)
        _roots, categories = self._site_categories()
        missing = categories.filtered(lambda c: not c.ps_category_id)
        if not missing:
            return False
        Log = self.env['ke.prestashop.sync.log']
        lines = [f'[CATEGORIE] {len(missing)} categorie del sito senza categoria sul negozio (cancellate là o '
                 f'nuove in Odoo), es. {", ".join(missing[:3].mapped("complete_name"))}: prima si ricrea l\'albero, '
                 f'poi riparte questo export.']
        now = fields.Datetime.now().strftime('%d/%m/%Y %H:%M')
        if not Log.enqueue('sync_categories', 'sync_category_tree', skip_if_pending=True,
                           label=f'Albero categorie → PS (prima dell\'export) — {now}'):
            lines.append('[CATEGORIE] sincronizzazione delle categorie già in coda')
        Log.enqueue('export_products', 'export_products_to_ps', label=f'Export prodotti → PS (dopo le categorie) — {now}',
                    categories_checked=True, **export_kwargs)
        log_rec.write({'state': 'done', 'end_date': fields.Datetime.now(), 'log_lines': '\n'.join(lines)})
        self.env.cr.commit()
        return True

    def _site_categories(self):
        """(rami "Pubblica sul sito" più in alto, tutte le loro categorie dal padre ai figli)."""
        Categ = self.env['product.category']
        roots = Categ.search([('ps_publish', '=', True)])
        # Solo i rami più in alto: una sottocategoria spuntata dentro un ramo già pubblicato non conta.
        roots = roots.filtered(lambda c: not any(r != c and (c.parent_path or '').startswith(r.parent_path)
                                                 for r in roots))
        categories = Categ.search([('id', 'child_of', roots.ids)]).sorted(lambda c: (c.parent_path or '')) \
            if roots else Categ
        return roots, categories

    def _requeue_export(self, rest, lines, root_log=None, **kwargs):
        lines.append(f'[CONTINUA] turno finito: restano {len(rest)} prodotti, accodato il turno successivo')
        self.env['ke.prestashop.sync.log'].enqueue(
            'export_products', 'export_products_to_ps',
            label=f'Export prodotti → PS (segue, {len(rest)} prodotti) — '
                  f'{fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}',
            root_log=root_log, product_ids=rest.ids, **kwargs)

    def export_products_to_ps(self, log_rec, product_ids=None, full_resync=False,
                              only_in_stock=False, warehouse_id=None, family_mode=None,
                              categories_checked=False, zero_price_ids=None, force_texts=False,
                              refresh_images=False):
        """
        force_texts: testi (titolo della pagina, titolo su Google, descrizioni, URL) da Odoo anche sui
        prodotti già sul sito, come con "Aggiorna i testi dei prodotti già su PrestaShop" (2026-12-22:
        "Aggiorna su sito" del singolo prodotto). refresh_images: le immagini cambiate in Odoo si sostituiscono
        sul sito anche sui prodotti mai sincronizzati con la firma (_push_images, "Aggiorna su sito").
        family_mode: 'combinations' | 'separate' scelto nel wizard per questo
        export (2026-11-13); vuoto = quello delle Impostazioni.
        Esporta i prodotti Odoo su PrestaShop.
        - Template con 1 variante → prodotto semplice PS.
        - Template con N varianti (attributi Odoo) → prodotto PS con combinazioni.

        Senza product_ids esplicito, per non ricaricare l'intero catalogo ad ogni
        run, si considerano solo i prodotti non ancora esportati e i configurabili
        (che potrebbero avere varianti nuove). full_resync=True forza tutti.
        only_in_stock=True limita ai prodotti con disponibilità libera > 0 nel
        magazzino warehouse_id.
        categories_checked: albero delle categorie già controllato (turni successivi, export riaccodato
        dopo la sincronizzazione delle categorie).
        zero_price_ids: prodotti a prezzo zero già esclusi nei turni precedenti, per l'avviso sul log.
        """
        self._family_mode = family_mode or None
        self._job_force_texts = force_texts
        self._job_refresh_images = refresh_images
        if not categories_checked and self._categories_first(
                log_rec, product_ids=product_ids, full_resync=full_resync, only_in_stock=only_in_stock,
                warehouse_id=warehouse_id, family_mode=family_mode, force_texts=force_texts,
                refresh_images=refresh_images):
            return 0, 0, 0
        all_candidates = self.export_candidates(
            product_ids, full_resync, only_in_stock, warehouse_id)

        # Prodotti a prezzo zero: non si esportano. L'elenco passa di turno in turno, così l'ultimo log li ha tutti.
        all_candidates, zero_price = self.split_zero_price(all_candidates)
        lines = [f'[PREZZO ZERO] {t.display_name}: non esportato' for t in zero_price]
        skipped = len(zero_price)
        zero_price |= self.env['product.template'].browse(zero_price_ids or []).exists()
        log_rec.write({'zero_price_tmpl_ids': [(6, 0, zero_price.ids)]})

        # In modalità "Solo nuovi" la lista si riduce da sola man mano che i
        # prodotti ricevono ps_product_id: si lavora a lotti e si riaccoda un
        # export per il resto, così non si supera il limite di tempo del cron.
        auto_continue = not product_ids and not full_resync
        products = all_candidates[:self._EXPORT_BATCH] if auto_continue else all_candidates
        remaining = len(all_candidates) - len(products)

        total = len(products)
        created = updated = err = 0
        self._turn_remaining(log_rec, len(all_candidates))
        started = self._start_turn()
        time_cut = False
        requeue = dict(full_resync=full_resync, only_in_stock=only_in_stock,
                       warehouse_id=warehouse_id, family_mode=family_mode, categories_checked=True,
                       zero_price_ids=zero_price.ids, force_texts=force_texts,
                       refresh_images=refresh_images)

        for i, tmpl in enumerate(products, 1):
            if i > 1 and time.monotonic() - started > self._EXPORT_TIME_BUDGET_S:
                self._requeue_export(all_candidates[i - 1:], lines, root_log=log_rec, **requeue)
                time_cut = True
                break
            try:
                if self._is_configurable(tmpl):
                    res = (self._export_variants_separately(tmpl, lines) if self._separate_variants() else self._export_configurable(tmpl, lines))
                    if res == 'created':
                        created += 1
                    elif res == 'updated':
                        updated += 1
                    elif res == 'skipped':
                        skipped += 1
                    else:
                        err += 1
                else:
                    res = self._export_simple(tmpl, lines)
                    if res == 'created':
                        created += 1
                    elif res == 'updated':
                        updated += 1
                    else:
                        err += 1

            except Exception as exc:
                _log.warning('export_products: errore %s: %s', tmpl.name, exc, exc_info=True)
                lines.append(f'[ERR] {tmpl.name}: {exc}')
                err += 1

            counters = {'products_total': created + updated + skipped + err,
                        'products_created': created, 'products_updated': updated,
                        'products_skipped': skipped, 'products_error': err}
            if self._images_cut:
                # Immagini interrotte a fine turno: il prodotto si riprende
                # (con le immagini mancanti) nel turno successivo.
                self._requeue_export(all_candidates[i - 1:], lines, root_log=log_rec, **requeue)
                time_cut = True
            if self._tick(log_rec, total if time_cut else i, total, lines, counters):
                self._finalize_cancelled(log_rec, lines, counters)
                return created, updated, err
            if time_cut:
                break

        # --- Lotto successivo: riaccoda un export per i prodotti rimanenti ---
        if not time_cut and auto_continue and remaining > 0 and (created + updated) > 0:
            lines.append(
                f'[CONTINUA] restano ~{remaining} prodotti da esportare: '
                f'accodato un nuovo job')
            self.env['ke.prestashop.sync.log'].enqueue(
                'export_products', 'export_products_to_ps',
                label=f'Export prodotti → PS (segue) — '
                      f'{fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}',
                only_in_stock=only_in_stock, warehouse_id=warehouse_id, family_mode=family_mode,
                categories_checked=True, zero_price_ids=zero_price.ids,
                root_log=log_rec, run_remaining=remaining,
            )

        # --- Ultimo turno: albero delle categorie del sito (2026-11-17) ---
        # Le categorie create da Odoo si accendono quando ricevono prodotti: dopo l'export
        # si risincronizza l'albero, così non serve un secondo passaggio a mano.
        last_turn = not time_cut and not (auto_continue and remaining > 0 and (created + updated) > 0)
        if last_turn and (created + updated) and self._param('category_tree_from_odoo') in ('True', '1'):
            if self.env['ke.prestashop.sync.log'].enqueue(
                    'sync_categories', 'sync_category_tree', skip_if_pending=True,
                    label=f'Albero categorie → PS (dopo l\'export) — {fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}'):
                lines.append('[CATEGORIE] accodata la sincronizzazione dell\'albero delle categorie')

        # --- Prodotti da togliere dal negozio → disattivati su PS (solo ultimo lotto) ---
        # Archiviati in Odoo, "Sync PS attiva" tolta o marca "Non pubblicare sul sito" (2026-12-11).
        if not time_cut and not product_ids and remaining == 0:
            gone_tmpls, gone_variants = self._unpublished_on_ps()
            for rec, ps_id in ([(t, t.ps_product_id) for t in gone_tmpls]
                               + [(v, v.ps_variant_product_id) for v in gone_variants]):
                try:
                    self.client.update_product_active(ps_id, 0)
                    lines.append(f'[OFF→PS] {rec.display_name} → ps_id={ps_id}')
                    updated += 1
                except Exception as exc:
                    _log.warning('export_products: disattivazione %s fallita: %s',
                                 rec.display_name, exc)
                    lines.append(f'[ERR] {rec.display_name} (disattivazione): {exc}')
                    err += 1

        log_rec.write({
            'state': 'done' if err == 0 else 'error',
            'products_total': created + updated + skipped + err,
            'products_created': created,
            'products_updated': updated,
            'products_skipped': skipped,
            'products_error': err,
            'end_date': fields.Datetime.now(),
            'log_lines': '\n'.join(lines),
        })
        self.env.cr.commit()
        return created, updated, err

    def _export_simple(self, tmpl, lines):
        """
        Prodotto semplice: crea su PS o, se già collegato (o trovato per
        riferimento), aggiorna nome, prezzo, categoria, marca, codici e
        descrizione breve; poi allinea la giacenza.
        Restituisce: 'created' | 'updated' | 'err'
        """
        variant = tmpl.product_variant_id
        vals = self._ps_product_vals(tmpl, lines, reference=tmpl.default_code or variant.default_code or '',
                                     ean13=tmpl.barcode or variant.barcode or '')
        ps_id = tmpl.ps_product_id
        result = 'updated'
        if ps_id:
            try:
                self.client.update_product(ps_id, replace_category=self._force_category(tmpl),
                                           replace_texts=self._force_texts(), product_type='standard', **vals)
            except PsResourceNotFound:
                lines.append(f'[RELINK] {tmpl.name}: ps_id={ps_id} inesistente su PS, ricreo')
                tmpl.write({'ps_product_id': 0, 'ps_image_synced': False})
                ps_id = 0
        if not ps_id and (vals['reference'] or vals['ean13']):
            ps_id = self._find_existing(vals['reference'], vals['ean13'])
            if ps_id:
                tmpl.write({'ps_product_id': ps_id})
                self.client.update_product(ps_id, replace_category=self._force_category(tmpl),
                                           replace_texts=self._force_texts(), product_type='standard', **vals)
                lines.append(f'[LINK] {tmpl.name} → ps_id={ps_id}')
        if not ps_id:
            ps_id = self.client.create_product(**vals)
            if not ps_id:
                lines.append(f'[ERR] {tmpl.name}: nessun ID restituito da PS')
                return 'err'
            tmpl.write({'ps_product_id': ps_id})
            lines.append(f'[NEW→PS] {tmpl.name} → ps_id={ps_id}')
            result = 'created'
        elif result == 'updated':
            lines.append(f'[UPD] {tmpl.name} → ps_id={ps_id}')
        tmpl.write({'ps_sync_enabled': True, 'ps_last_sync_date': fields.Datetime.now()})
        self._push_features(tmpl, ps_id, lines)
        self._push_stock(tmpl, lines)
        if self._job_refresh_images or not tmpl.ps_image_synced:
            self._push_images(tmpl, lines, replace_changed=self._job_refresh_images)
        return result

    # ------------------------------------------------------------------
    # Caratteristiche PS dalle specifiche tecniche (2026-11-27)
    # ------------------------------------------------------------------
    # Una caratteristica per specifica "visibile sul sito" (ke.product.spec.key), con i
    # valori predefiniti condivisi fra i prodotti (filtri della ricerca a faccette).
    # Riconosciute per nome nella lingua principale: niente ID salvati in Odoo.
    # Solo specifiche del fornitore o scritte a mano (scelta dell'utente, 2026-11-27): quelle
    # di Amazon sono testi liberi sporchi ("Colore: argento 2 pz", "Materiale: Plomo").
    # Prodotto di una famiglia: tutti i valori distinti delle sue varianti
    # ("Lunghezza: 1,80 m, 2,10 m"); prodotto PS di una sola variante: i suoi.

    def _feature_rows(self, tmpl):
        """[(id variante o None, id specifica, {lingua: nome specifica}, {lingua: valore})] in ordine di specifica."""
        self.env.flush_all()
        self.env.cr.execute("""
            SELECT s.product_id, k.id, k.name, s.value FROM ke_product_spec s
              JOIN ke_product_spec_key k ON k.id = s.key_id
             WHERE s.product_tmpl_id = %s AND k.active AND k.website_visible
               AND s.source IN ('supplier', 'manual', 'name')
             ORDER BY k.sequence, k.id, s.id""", (tmpl.id,))
        return self.env.cr.fetchall()

    def _feature_specs(self, tmpl, variant=None):
        """
        [(nomi, [valori])]: per ogni specifica i valori distinti (dict lingua → testo) delle varianti
        attive, o della sola variante indicata. Valore della variante, se no quello del prodotto.
        """
        rows = self._feature_rows(tmpl)
        main = self._ps_lang()
        variants = variant or tmpl.product_variant_ids
        names, own, common, order = {}, {}, {}, []
        for vid, key_id, key_name, value in rows:
            if key_id not in names:
                names[key_id] = key_name or {}
                order.append(key_id)
            if vid:
                own.setdefault(key_id, {})[vid] = value or {}
            else:
                common[key_id] = value or {}
        out = []
        for key_id in order:
            values, seen = [], set()
            for v in variants:
                value = own.get(key_id, {}).get(v.id) or common.get(key_id) or {}
                # Solo con il valore nella lingua principale: il ripiego en_US metteva
                # "Unscented" nel negozio italiano.
                text = (value.get(main) or '').strip()
                if text and text.lower() not in seen:
                    seen.add(text.lower())
                    values.append(value)
            if values:
                out.append((names[key_id], values))
        return out

    def _by_ps_lang(self, texts):
        """{id lingua PS: testo}: la lingua principale (o en_US) e le lingue del negozio che hanno il loro."""
        main_text = (texts.get(self._ps_lang()) or texts.get('en_US') or '').strip()
        out = {getattr(self.client, '_lang_id', 1): main_text}
        for ps_lang_id, code in self._ps_lang_map().items():
            if (texts.get(code) or '').strip():
                out[ps_lang_id] = texts[code].strip()
        return out

    def _ps_feature_id(self, names):
        if getattr(self, '_features', None) is None:
            self._features = self.client.get_features()
        by_lang = self._by_ps_lang(names)
        key = self.client._feature_text(next(iter(by_lang.values())), 128).lower()
        if not key:
            return 0
        if key not in self._features:
            self._features[key] = self.client.create_feature(by_lang)
        return self._features[key]

    def _ps_feature_value_id(self, feature_id, value):
        cache = getattr(self, '_feature_values', None)
        if cache is None:
            cache = self._feature_values = {}
        if feature_id not in cache:
            cache[feature_id] = self.client.get_feature_values(feature_id)
        by_lang = self._by_ps_lang(value)
        key = self.client._feature_text(next(iter(by_lang.values())), 255).lower()
        if not key:
            return 0
        if key not in cache[feature_id]:
            cache[feature_id][key] = self.client.create_feature_value(feature_id, by_lang)
        return cache[feature_id][key]

    def _push_features(self, tmpl, ps_id, lines, variant=None):
        """Caratteristiche del prodotto PS ps_id dalle specifiche; un errore non ferma l'export."""
        if not ps_id or not hasattr(self.client, 'set_product_features'):
            return
        label = variant.display_name if variant else tmpl.name
        try:
            pairs = []
            for names, values in self._feature_specs(tmpl, variant):
                feature_id = self._ps_feature_id(names)
                if not feature_id:
                    continue
                for value in values:
                    value_id = self._ps_feature_value_id(feature_id, value)
                    if value_id:
                        pairs.append((feature_id, value_id))
            if self.client.set_product_features(ps_id, pairs):
                lines.append(f'[CARATT] {label}: {len(pairs)} valori di '
                             f'{len({f for f, _v in pairs})} caratteristiche')
        except Exception as exc:
            _log.warning('caratteristiche PS %s: %s', label, exc, exc_info=True)
            lines.append(f'[ERR] {label}: caratteristiche non aggiornate: {exc}')

    def _variant_suffix(self, variant, lang=None):
        """Valori della variante per il nome ("Rosso, XL"), nella lingua indicata."""
        v = variant.with_context(lang=lang) if lang else variant
        return ', '.join(v.product_template_attribute_value_ids.mapped('name'))

    def _variant_product_vals(self, tmpl, variant, lines):
        """Dati del prodotto semplice PS di una variante (modalità prodotti separati)."""
        vals = self._ps_product_vals(tmpl, lines, reference=variant.default_code or '', ean13=variant.barcode or '')
        suffix = self._variant_suffix(variant, self._ps_lang())
        if suffix:
            vals['name'] = f"{vals['name']} - {suffix}"
            vals['link_rewrite'] = f"{vals['link_rewrite']}-{suffix}"
        vals['price'] = self._ps_price(variant)
        lang_by_ps = self._ps_lang_map()
        for ps_lang_id, texts in vals.get('translations', {}).items():
            loc_suffix = self._variant_suffix(variant, lang_by_ps.get(ps_lang_id))
            if loc_suffix and texts.get('name'):
                texts['name'] = f"{texts['name']} - {loc_suffix}"
                texts['link_rewrite'] = f"{texts.get('link_rewrite') or texts['name']}-{loc_suffix}"
        return vals

    def _export_variants_separately(self, tmpl, lines):
        """
        Modalità "varianti come prodotti separati" (2026-11-13, com'è il
        negozio di produzione: 3.058 prodotti semplici, nessuna combinazione):
        ogni variante è un prodotto semplice PS, collegato in
        ps_variant_product_id; quello già sul negozio si trova per
        riferimento o EAN e si aggiorna. Giacenza e immagini per variante.
        Restituisce: 'created' | 'updated' | 'err'
        """
        created = updated = errors = 0
        for variant in tmpl.product_variant_ids:
            try:
                vals = self._variant_product_vals(tmpl, variant, lines)
                ps_id = variant.ps_variant_product_id
                if ps_id:
                    try:
                        self.client.update_product(ps_id, replace_category=self._force_category(tmpl),
                                                   replace_texts=self._force_texts(), product_type='standard', **vals)
                    except PsResourceNotFound:
                        lines.append(f'[RELINK] {variant.display_name}: ps_id={ps_id} inesistente su PS, ricreo')
                        ps_id = 0
                if not ps_id:
                    ps_id = self._find_existing(vals['reference'], vals['ean13'])
                    if ps_id:
                        self.client.update_product(ps_id, replace_category=self._force_category(tmpl),
                                                   replace_texts=self._force_texts(), product_type='standard', **vals)
                        lines.append(f'[LINK] {variant.display_name} → ps_id={ps_id}')
                if not ps_id:
                    ps_id = self.client.create_product(**vals)
                    if not ps_id:
                        lines.append(f'[ERR] {variant.display_name}: nessun ID restituito da PS')
                        errors += 1
                        continue
                    lines.append(f'[NEW→PS] {variant.display_name} → ps_id={ps_id}')
                    created += 1
                else:
                    updated += 1
                variant.write({'ps_variant_product_id': ps_id})
                self._push_features(tmpl, ps_id, lines, variant=variant)
                self._push_variant_stock(variant, lines)
                self._push_variant_images(variant, ps_id, lines)
            except Exception as exc:
                _log.warning('export variante separata %s: %s', variant.display_name, exc, exc_info=True)
                lines.append(f'[ERR] {variant.display_name}: {exc}')
                errors += 1
        tmpl.write({'ps_sync_enabled': True, 'ps_last_sync_date': fields.Datetime.now()})
        if errors and not (created or updated):
            return 'err'
        return 'created' if created else 'updated'

    def _push_variant_stock(self, variant, lines, qty=None):
        """Giacenza del prodotto semplice PS di una variante (modalità prodotti separati)."""
        ps_id = variant.ps_variant_product_id
        if qty is None:
            qty = self._free_qty_by_variant(variant).get(variant.id, 0)
        recs = self.client.get_stock_availables(ps_id)
        rec = next((r for r in recs if int(r.get('id_product_attribute', 0)) == 0), recs[0] if recs else None)
        if not rec:
            lines.append(f'[SKIP] {variant.display_name}: nessuna giacenza PS')
            return 0
        if int(rec.get('quantity', 0) or 0) == int(qty):
            return 0
        self.client.update_stock_available(stock_id=int(rec['id']), ps_product_id=ps_id,
                                           ps_attribute_id=0, quantity=qty)
        lines.append(f'[STOCK] {variant.display_name}: {int(rec.get("quantity", 0) or 0)} → {int(qty)}')
        return 1

    def _push_variant_images(self, variant, ps_id, lines):
        """Immagini della variante sul suo prodotto PS, solo se non ne ha già."""
        if self.client.get_product_image_ids(ps_id):
            return 0
        if self._out_of_time():
            # Senza immagini su PS: le carica il turno successivo.
            self._images_cut = True
            lines.append(f'[IMG] {variant.display_name}: immagini al prossimo turno (tempo del turno finito)')
            return 0
        uploaded = 0
        for key, kind, ref in self._image_sources(variant)[:self._MAX_IMAGES]:
            try:
                if self.client.upload_product_image(ps_id, self._image_bytes(kind, ref)):
                    uploaded += 1
            except Exception as exc:
                _log.warning('Immagine %s per %s non caricata: %s', key[:80], variant.display_name, exc)
        if uploaded:
            lines.append(f'[IMG] {variant.display_name}: {uploaded} immagini')
        return uploaded

    @staticmethod
    def _variants_in_value_order(tmpl):
        """
        Varianti in ordine di valori (primo attributo, poi il secondo…): le combinazioni nuove nascono in
        quest'ordine, che è quello delle righe nella tabella delle combinazioni del negozio (2026-11-29).
        """
        def key(variant):
            return [(p.attribute_line_id.sequence, p.attribute_line_id.id, p.product_attribute_value_id.sequence,
                     p.product_attribute_value_id.id)
                    for p in variant.product_template_attribute_value_ids.sorted(
                        lambda p: (p.attribute_line_id.sequence, p.attribute_line_id.id))]
        return tmpl.product_variant_ids.sorted(lambda v: (key(v), v.id))

    def _ps_option_value_ids(self, variant):
        """
        Id PS dei valori attributo della variante (gruppi e valori creati se mancano). Nomi nella lingua del sito
        (2026-12-23): letti nella lingua di chi lancia l'export, dal cron in inglese erano nati sul sito "Color"
        accanto a "Colore", "Scent", "Pieces per pack", "Water type", "Variant".
        """
        ids = []
        variant = variant.with_context(lang=self._ps_lang())
        for ptav in variant.product_template_attribute_value_ids:
            opt_id = self.client.get_or_create_product_option(ptav.attribute_id.name)
            value = ptav.product_attribute_value_id
            # Posizione = sequenza in Odoo (valori delle specifiche in ordine di grandezza).
            ids.append(self.client.get_or_create_option_value(opt_id, value.name, value.sequence or None))
        return ids

    def _export_configurable(self, tmpl, lines):
        """
        Prodotto con varianti: prodotto padre su PS (creato o aggiornato come
        un semplice, senza codici: stanno sulle combinazioni), una
        combinazione per variante — create quelle nuove, aggiornati impatto
        prezzo, riferimento ed EAN di quelle esistenti — poi la giacenza.
        Impatto prezzo = prezzo PS della variante − prezzo PS del padre
        (comprende il prezzo variante di ke_product_catalog e il listino PS).
        Restituisce: 'created' | 'updated' | 'err'
        """
        vals = self._ps_product_vals(tmpl, lines)
        ps_id = tmpl.ps_product_id
        created_parent = False

        if ps_id:
            try:
                self.client.update_product(ps_id, replace_category=self._force_category(tmpl),
                                           replace_texts=self._force_texts(), product_type='combinations', **vals)
            except PsResourceNotFound:
                lines.append(f'[RELINK] {tmpl.name}: ps_id={ps_id} inesistente su PS, ricreo')
                tmpl.write({'ps_product_id': 0, 'ps_image_synced': False})
                tmpl.product_variant_ids.write({'ps_combination_id': 0})
                ps_id = 0

        if not ps_id:
            ps_id = self.client.create_product(product_type='combinations', **vals)
            if not ps_id:
                lines.append(f'[ERR] {tmpl.name}: creazione prodotto padre PS fallita')
                return 'err'
            tmpl.write({'ps_product_id': ps_id})
            created_parent = True
        tmpl.write({'ps_sync_enabled': True, 'ps_last_sync_date': fields.Datetime.now()})
        self._push_features(tmpl, ps_id, lines)

        parent_price = vals['price']
        ok_combos = err_combos = 0
        # Prima di creare: se la ricerca fallisce si ferma il prodotto e il prossimo export riprova.
        stale = self._stale_combinations(tmpl.product_variant_ids.filtered(lambda v: not v.ps_combination_id))
        for variant in self._variants_in_value_order(tmpl):
            impact = round(self._ps_price(variant) - parent_price, 6)
            try:
                if variant.ps_combination_id:
                    try:
                        # Nome della variante cambiato in Odoo (2026-11-20): anche i valori della combinazione.
                        options = self._ps_option_value_ids(variant) if variant.ps_options_dirty else None
                        self.client.update_combination(
                            variant.ps_combination_id, price_impact=impact,
                            reference=self._ps_reference(variant.default_code), ean13=variant.barcode or '',
                            option_value_ids=options)
                        if options is not None:
                            variant.write({'ps_options_dirty': False})
                        ok_combos += 1
                        continue
                    except PsResourceNotFound:
                        variant.write({'ps_combination_id': 0})
                option_value_ids = self._ps_option_value_ids(variant)
                combo_id = self.client.create_combination(
                    ps_product_id=ps_id,
                    option_value_ids=option_value_ids,
                    reference=self._ps_reference(variant.default_code),
                    ean13=variant.barcode or '',
                    price_impact=impact,
                )
                if combo_id:
                    variant.write({'ps_combination_id': combo_id})
                    ok_combos += 1
                    self._remove_stale_combinations(variant, stale, lines)
                else:
                    lines.append(f'[ERR] {variant.display_name}: combinazione non creata')
                    err_combos += 1
            except Exception as exc:
                _log.warning('export_configurable variante %s: %s',
                             variant.display_name, exc, exc_info=True)
                lines.append(f'[ERR] {variant.display_name}: {exc}')
                err_combos += 1

        if ok_combos:
            self._retire_legacy_variants(tmpl, ps_id, lines)
        n_tot = len(tmpl.product_variant_ids)
        tag = '[NEW-CONFIG]' if created_parent else '[UPD-CONFIG]'
        lines.append(f'{tag} {tmpl.name} → ps_id={ps_id} | combinazioni: {ok_combos}/{n_tot}')
        self._push_stock(tmpl, lines)
        if self._job_refresh_images or not tmpl.ps_image_synced:
            self._push_images(tmpl, lines, replace_changed=self._job_refresh_images)
        if err_combos and not ok_combos:
            return 'err'
        return 'created' if created_parent else 'updated'

    # ------------------------------------------------------------------
    # 5. Sync immagini Odoo → PrestaShop
    # ------------------------------------------------------------------

    @staticmethod
    def _order_row_variant(product, row):
        """
        Variante della riga d'ordine PS: quella della combinazione acquistata
        (product_attribute_id), poi per riferimento (anche con il "+" tolto
        sul sito), poi la prima. Prima del 2026-11-11 era sempre la prima.
        """
        variants = product.product_variant_ids
        combo_id = int(row.get('product_attribute_id') or 0)
        variant = combo_id and variants.filtered(lambda v: v.ps_combination_id == combo_id)[:1]
        if not variant:
            ref = (row.get('product_reference') or '').strip()
            variant = ref and variants.filtered(lambda v: (v.default_code or '') in (ref, ref + '+'))[:1]
        return variant or variants[:1]

    _MAX_IMAGES = 40          # per prodotto PS (famiglie con molte varianti)
    _IMAGE_TIMEOUT_S = 20

    def _image_sources(self, variant):
        """
        Immagini di una variante per il sito, in ordine [(chiave, tipo, riferimento)] (2026-12-22, scelta
        dell'utente): prima l'immagine principale di Odoo (della variante, altrimenti del prodotto: è la
        copertina), poi le immagini caricate in galleria, poi gli indirizzi (fornitore, Amazon); prima le righe
        della variante, poi quelle dell'intero prodotto; solo quelle con "Sul sito". Prima, con una galleria,
        l'immagine principale della variante si ignorava: sul sito la combinazione mostrava la foto del parent.
        Con un'immagine principale in Odoo l'indirizzo MAIN di Amazon si salta: è la stessa foto.
        La chiave (impronta del file o indirizzo) toglie i doppioni e forma la firma (_image_signature).
        """
        tmpl = variant.product_tmpl_id
        sources, seen = [], set()

        def add(key, kind, ref):
            if key not in seen:
                seen.add(key)
                sources.append((key, kind, ref))
        main = None
        if variant.with_context(bin_size=True).image_variant_1920:
            main = (variant, 'image_variant_1920')
        elif tmpl.with_context(bin_size=True).image_1920:
            main = (tmpl, 'image_1920')
        if main:
            add(self._attachment_key(*main), 'field', main)
        media = self.env['ke.product.media'].sudo().search([
            ('product_tmpl_id', '=', tmpl.id), ('product_id', 'in', [variant.id, False]),
            ('publish_site', '=', True)])
        media = media.sorted(lambda m: (bool(m.url), bool(m.product_id) is False, m.role != 'MAIN', m.role or '',
                                        m.sequence, m.id))
        for m in media:
            if m.url:
                if not (main and m.role == 'MAIN' and m.source == 'amazon'):
                    add(m.url, 'url', m.url)
            elif m.with_context(bin_size=True).image_1920:
                add(self._attachment_key(m, 'image_1920'), 'field', (m, 'image_1920'))
        return sources

    def _attachment_key(self, record, field):
        """Impronta del file dell'immagine (stessa foto = stessa chiave, anche su varianti diverse)."""
        att = self.env['ir.attachment'].sudo().search([
            ('res_model', '=', record._name), ('res_field', '=', field), ('res_id', '=', record.id)], limit=1)
        return f'file:{att.checksum}' if att.checksum else f'{record._name}:{record.id}:{field}'

    def _image_signature(self, plan):
        """Firma delle immagini da mandare (variante → chiavi, in ordine): cambia se cambia una foto o l'ordine."""
        # 'v2' (2026-12-22): foto mandate prima che le combinazioni ricevessero le loro (upload_product_image).
        data = ['v2'] + [[variant.id, [key for key, _kind, _ref in sources]] for variant, sources in plan]
        return hashlib.sha1(json.dumps(data).encode()).hexdigest()

    # Attributi che cambiano l'aspetto (2026-12-04): le varianti tengono foto proprie. "Variant" (generico di
    # Amazon, a volte colore a volte misura) conta come visivo: nel dubbio una foto in più, non una in meno.
    _VISUAL_ATTRIBUTES = re.compile(
        r'colou?r|colore|modell|\bmodel|stile|style|tema|theme|variant|design|pattern|fantasia|disegno', re.I)

    def _visual_variants(self, tmpl):
        """True se le varianti differiscono per un attributo visivo (colore, modello, stile…)."""
        for line in tmpl.attribute_line_ids.filtered(lambda l: len(l.value_ids) > 1):
            names = {line.attribute_id.with_context(lang=lang).name or '' for lang in ('it_IT', 'en_US')}
            if any(self._VISUAL_ATTRIBUTES.search(n) for n in names):
                return True
        return False

    def _image_bytes(self, kind, value):
        if kind == 'field':
            record, field = value
            return base64.b64decode(record[field])
        if kind == 'b64':
            return base64.b64decode(value)
        import requests
        resp = requests.get(value, timeout=self._IMAGE_TIMEOUT_S)
        resp.raise_for_status()
        return resp.content

    def _push_images(self, tmpl, lines, force=False, quiet=False, replace_changed=False):
        """
        Immagini del prodotto su PS (2026-11-11, prima solo l'immagine
        principale e solo dalla sync immagini): l'immagine principale e la
        galleria (_image_sources, la prima = copertina); nelle famiglie
        quelle di ogni variante, associate alla sua combinazione (immagini in
        comune caricate una volta sola). force: cancella prima le immagini già
        su PS. quiet: niente riga di log per i prodotti con le foto già a
        posto (controllo immagini). Ritorna il numero di immagini caricate.
        Immagini cambiate in Odoo (2026-12-22, scelta dell'utente): la firma di quelle mandate l'ultima volta
        (ps_image_signature) non torna più; se Odoo le ha già mandate o sono cambiate dopo
        (ps_image_changed), quelle sul sito si tolgono e si caricano le nuove. replace_changed ("Aggiorna su
        sito") le sostituisce anche senza firma, se diverse. Firma uguale: sul sito non si tocca niente.
        """
        ps_id = tmpl.ps_product_id
        if not ps_id:
            return 0
        configurable = self._is_configurable(tmpl)
        variants = tmpl.product_variant_ids.filtered(lambda v: not configurable or v.ps_combination_id)
        # Varianti che cambiano solo misura, peso, lunghezza… (2026-12-04, scelta utente): le foto della prima
        # variante che ne ha, per tutte le combinazioni; con colore/modello/stile ogni variante tiene le sue.
        shared = configurable and not self._visual_variants(tmpl)
        plan = [(v, self._image_sources(v)) for v in variants]
        if shared:
            plan = next(([p] for p in plan if p[1]), plan[:1])
        if not any(sources for _v, sources in plan):
            return 0
        signature = self._image_signature(plan)
        existing = self.client.get_product_image_ids(ps_id)
        resume = []
        if existing and tmpl.ps_image_incomplete:
            # Caricamento interrotto a fine turno (anche di una sync forzata):
            # le prime immagini ci sono già (PS le numera in ordine di
            # caricamento), si prosegue da lì.
            resume = sorted(existing)
        elif force:
            for image_id in existing:
                self.client.delete_product_image(ps_id, image_id)
        elif existing and signature != tmpl.ps_image_signature and (
                tmpl.ps_image_signature or tmpl.ps_image_changed or replace_changed):
            for image_id in existing:
                self.client.delete_product_image(ps_id, image_id)
            lines.append(f'[IMG] {tmpl.name}: immagini cambiate in Odoo, le {len(existing)} sul sito sostituite')
        elif existing and signature == tmpl.ps_image_signature and not quiet:
            tmpl.write({'ps_image_synced': True, 'ps_image_changed': False})
            return 0
        elif existing:
            # Prodotto che sul negozio ha già le sue foto (es. trovato per
            # riferimento nel catalogo di produzione, 2026-11-13): non si
            # aggiungono doppioni; per sostituirle, sync immagini forzata.
            # Solo se le foto ci sono davvero: registrate senza file (DB
            # copiato senza img/) sul sito appaiono rotte. Tutte rotte → si
            # tolgono e si carica la galleria Odoo; alcune rotte → solo
            # segnalate, le buone non si toccano mai.
            broken = [i for i in existing if self.client.image_missing_on_disk(ps_id, i)]
            if len(broken) < len(existing):
                tmpl.write({'ps_image_synced': True})
                if broken:
                    lines.append(f'[IMG] {tmpl.name}: {len(broken)} immagini su {len(existing)} senza file su PS '
                                 f'(id {", ".join(map(str, broken))}), lasciate: le altre sono buone')
                elif not quiet:
                    lines.append(f'[IMG] {tmpl.name}: {len(existing)} immagini già su PS, non caricate')
                return 0
            for image_id in broken:
                self.client.delete_product_image(ps_id, image_id)
            lines.append(f'[IMG] {tmpl.name}: {len(broken)} immagini registrate su PS senza file, '
                         f'tolte; carico quelle di Odoo')
        uploaded, by_combo, errors, cut = {}, {}, 0, False
        for variant, sources in plan:
            for key, kind, ref in sources:
                if key not in uploaded and len(uploaded) < self._MAX_IMAGES:
                    if resume:
                        uploaded[key] = resume.pop(0)
                    elif self._out_of_time():
                        cut = True
                        break
                    else:
                        try:
                            uploaded[key] = self.client.upload_product_image(ps_id, self._image_bytes(kind, ref))
                        except PsResourceNotFound:
                            raise
                        except Exception as exc:
                            errors += 1
                            _log.warning('Immagine %s per %s non caricata: %s', key[:80], tmpl.name, exc)
                            continue
                if configurable and uploaded.get(key):
                    by_combo.setdefault(variant.ps_combination_id, []).append(uploaded[key])
            if cut:
                break
        if cut:
            self._images_cut = True
            tmpl.write({'ps_image_synced': False, 'ps_image_incomplete': True})
            lines.append(f'[IMG] {tmpl.name}: {len(uploaded)} immagini caricate, '
                         f'le altre al prossimo turno (tempo del turno finito)')
            return len(uploaded)
        if shared:
            image_ids = [i for i in uploaded.values() if i]
            by_combo = {v.ps_combination_id: image_ids for v in variants} if image_ids else {}
        for combo_id, image_ids in by_combo.items():
            try:
                self.client.set_combination_images(combo_id, image_ids)
            except Exception as exc:
                errors += 1
                _log.warning('Immagini della combinazione %s non associate: %s', combo_id, exc)
        if uploaded:
            # Firma salvata anche con qualche errore (es. un indirizzo Amazon che non risponde più): rifare tutto
            # a ogni giro non lo aggiusterebbe e toglierebbe e rimetterebbe le foto ogni volta.
            tmpl.write({'ps_image_synced': True, 'ps_image_incomplete': False, 'ps_image_changed': False,
                        'ps_image_signature': signature})
        lines.append(f'[IMG] {tmpl.name}: {len(uploaded)} immagini' + (f', {errors} errori' if errors else ''))
        return len(uploaded)

    def sync_images_to_prestashop(self, log_rec, force=False, product_ids=None, check=False):
        """
        Carica le immagini (galleria, vedi _push_images) di ogni prodotto collegato su PS.
        Se force=False, salta i prodotti con ps_image_synced=True; con force
        sostituisce quelle già su PS. A turni come l'export (2026-11-13): finito
        il tempo, il resto (product_ids) va in un nuovo job.
        check=True ("Ripara immagini mancanti", 2026-11-13): anche i prodotti
        già sincronizzati; si controlla che le foto su PS abbiano il file e a
        quelli con tutte le foto rotte si carica la galleria Odoo.
        """
        domain = [('ps_product_id', '>', 0), ('ps_sync_enabled', '=', True)]
        if product_ids:
            domain.append(('id', 'in', product_ids))
        if not force and not check:
            domain.append(('ps_image_synced', '=', False))

        products = self._product_templates(domain)
        total = len(products)
        ok = skip = err = 0
        lines = []
        self._turn_remaining(log_rec, total)
        started = self._start_turn()

        for i, tmpl in enumerate(products, 1):
            ps_id = tmpl.ps_product_id
            if not any(self._image_sources(v) for v in tmpl.product_variant_ids):
                if not check:
                    lines.append(f'[SKIP] {tmpl.name}: nessuna immagine in Odoo')
                skip += 1
            else:
                try:
                    if self._push_images(tmpl, lines, force=force, quiet=check):
                        tmpl.write({'ps_last_sync_date': fields.Datetime.now()})
                        ok += 1
                    elif tmpl.ps_image_synced:
                        skip += 1   # foto già su PS e buone
                    else:
                        err += 1
                except PsResourceNotFound:
                    tmpl.write({'ps_product_id': 0, 'ps_image_synced': False})
                    lines.append(
                        f'[ORPHAN] {tmpl.name}: ps_id={ps_id} inesistente su PS, link azzerato')
                    skip += 1
                except Exception as exc:
                    _log.warning('sync_images: errore prodotto %s (ps_id=%s): %s',
                                 tmpl.name, ps_id, exc)
                    lines.append(f'[ERR] {tmpl.name} (ps_id={ps_id}): {exc}')
                    err += 1

            counters = {'products_total': ok + skip + err, 'products_updated': ok,
                        'products_skipped': skip, 'products_error': err}
            if self._tick(log_rec, i, total, lines, counters):
                self._finalize_cancelled(log_rec, lines, counters)
                return ok, skip, err
            # Finito il turno (o immagini interrotte): il resto in un nuovo job;
            # il prodotto interrotto riparte dalle immagini mancanti.
            cut = self._images_cut
            if cut or (i < total and time.monotonic() - started > self._EXPORT_TIME_BUDGET_S):
                rest = products[i - 1 if cut else i:]
                lines.append(f'[CONTINUA] turno finito: restano {len(rest)} prodotti, accodato il turno successivo')
                self.env['ke.prestashop.sync.log'].enqueue(
                    'sync_images', 'sync_images_to_prestashop',
                    label=f'Sync immagini → PS (segue, {len(rest)} prodotti) — '
                          f'{fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}',
                    root_log=log_rec, force=force, product_ids=rest.ids, check=check)
                break

        log_rec.write({
            'state': 'done' if err == 0 else 'error',
            'products_total': ok + skip + err,
            'products_updated': ok,
            'products_skipped': skip,
            'products_error': err,
            'end_date': fields.Datetime.now(),
            'log_lines': '\n'.join(lines),
        })
        self.env.cr.commit()
        return ok, skip, err

    # ------------------------------------------------------------------
    # 5b. Albero delle categorie Odoo → PrestaShop (2026-11-17)
    # ------------------------------------------------------------------

    def _category_names(self, categ, lang_map, main_id, main_lang, only_own=False):
        """{id lingua PS: nome}: "Nome sul sito" della lingua, altrimenti il nome Odoo (only_own: solo i propri)."""
        own = (lambda lang: categ._ke_web_name_own(lang)) if 'ke_web_name' in categ._fields else (lambda lang: '')
        names = {main_id: own(main_lang) or categ.name}
        for ps_lang, lang in lang_map.items():
            value = own(lang)
            if value or not only_own:
                names[ps_lang] = value or names[main_id]
        return names

    def _published_counts(self, categories):
        """Prodotti pubblicati su PS in ogni categoria, sottocategorie comprese."""
        Tmpl = self.env['product.template']
        direct = {c.id: n for c, n in Tmpl._read_group(
            [('categ_id', 'in', categories.ids), ('ps_product_id', '>', 0)], ['categ_id'], ['__count'])}
        return {c.id: sum(direct.get(d.id, 0) for d in categories if (d.parent_path or '').startswith(c.parent_path))
                for c in categories}

    def _sync_one_category(self, categ, parent_ps, has_products, used, by_ps, lang_map, main_id, main_lang):
        """Riusa, adotta o crea la categoria PS di una categoria Odoo. Ritorna (id PS, creata?, riga di log)."""
        PsCat = self.env['ke.prestashop.category'].sudo().with_context(active_test=False)
        linked = categ.ps_category_id
        fits = lambda c: c and c.parent_ps_id == parent_ps and c.ps_id not in used
        if not fits(linked):
            # Già sul negozio sotto lo stesso padre, con lo stesso nome e non collegata (es. creata
            # da un giro interrotto): si adotta invece di farne un doppione.
            name = self._category_names(categ, lang_map, main_id, main_lang)[main_id].strip().lower()
            linked_ids = set(self.env['product.category'].search(
                [('ps_category_id', '!=', False)]).mapped('ps_category_id.ps_id'))
            twin = next((c for c in by_ps.values() if fits(c) and c.ps_id not in linked_ids
                         and (c.name or '').strip().lower() == name), None)
            if twin:
                categ.ps_category_id = twin
                linked = twin
        if fits(linked):
            names = self._category_names(categ, lang_map, main_id, main_lang, only_own=True)
            current = (linked.name or '').strip()
            renamed = names.get(main_id) != current
            rename = names if renamed else {k: v for k, v in names.items() if k != main_id}
            try:
                if linked.odoo_managed:
                    self.client.update_category(linked.ps_id, names=rename or None, active=has_products)
                elif rename or (has_products and not linked.active):
                    # Riusata: si accende se ha prodotti, non si spegne mai (può avere prodotti del negozio).
                    self.client.update_category(linked.ps_id, names=rename or None,
                                                active=True if has_products else None)
                return linked.ps_id, False, (f'[RIUSATA] {categ.complete_name} → PS {linked.ps_id}'
                                             + (f' (rinominata da "{current}")' if renamed else ''))
            except PsResourceNotFound:
                # Cancellata dal negozio dopo l'ultima lettura: si ricrea (2026-11-29).
                by_ps.pop(linked.ps_id, None)
                linked.unlink()
                linked = PsCat.browse()
        names = self._category_names(categ, lang_map, main_id, main_lang)
        ps_id = self.client.create_category(parent_ps, names, active=has_products)
        rec = PsCat.create({'ps_id': ps_id, 'name': names[main_id], 'parent_ps_id': parent_ps,
                            'level': (by_ps[parent_ps].level + 1) if parent_ps in by_ps else 0,
                            'active': has_products, 'odoo_managed': True})
        by_ps[ps_id] = rec
        why = (f'prima su PS {linked.ps_id} "{linked.complete_name}", fuori posto o già usata' if linked else 'nuova')
        categ.ps_category_id = rec
        return ps_id, True, (f'[CREATA] {categ.complete_name} → PS {ps_id} ({why})'
                             + ('' if has_products else ' — spenta, nessun prodotto pubblicato'))

    def sync_category_tree(self, log_rec):
        """
        Albero del sito = albero Odoo (2026-11-17, deciso con l'utente). Per
        ogni categoria dei rami "Pubblica sul sito", dal padre ai figli:
        - riusa la categoria PS collegata se sta sotto la categoria PS del
          padre e non è già usata da un'altra categoria Odoo (rinominata con
          il nome Odoo nella lingua principale e nelle lingue con un "Nome sul
          sito" proprio; l'indirizzo resta: posizionamento sui motori);
        - altrimenti ne crea una nuova sotto il padre (tutte le lingue) e la
          collega (Creata da Odoo).
        Le categorie create da Odoo sono attive solo se hanno prodotti
        pubblicati (anche nelle sottocategorie); quelle riusate si attivano
        se ne hanno e non si spengono mai (possono avere prodotti del negozio
        che non sono in Odoo). Le categorie PS non collegate non si toccano.
        Da qui in poi la categoria PS dei prodotti è quella della categoria
        Odoo (le corrispondenze Amazon → PrestaShop non valgono più per il sito).
        """
        PsCat = self.env['ke.prestashop.category'].sudo().with_context(active_test=False)
        params = self.env['ir.config_parameter'].sudo()
        PsCat._sync_from_prestashop(self.client)
        roots, categories = self._site_categories()
        if not roots:
            raise ValueError('Nessuna categoria con "Pubblica sul sito" (PrestaShop → Categorie del sito).')
        home = PsCat.search([('level', '=', 1)], limit=1)
        home_id = home.ps_id or 2
        lang_map = self._ps_lang_map()
        main_id, main_lang = getattr(self.client, '_lang_id', 1), self._ps_lang()
        counts = self._published_counts(categories)
        by_ps = {c.ps_id: c for c in PsCat.search([])}
        ps_of, used = {}, {}
        lines = [f'{len(categories)} categorie Odoo in {len(roots)} rami: {", ".join(roots.mapped("complete_name"))}']
        created = reused = errors = 0
        for categ in categories:
            parent_ps = ps_of.get(categ.parent_id.id) if categ.parent_id and categ not in roots else home_id
            if not parent_ps:
                lines.append(f'[ERR] {categ.complete_name}: categoria del padre non disponibile')
                errors += 1
                continue
            try:
                # Ogni categoria a sé e salvata subito: creare una categoria sul negozio non si
                # annulla, e il collegamento in Odoo non deve sparire per l'errore di un'altra.
                with self.env.cr.savepoint():
                    ps_id, was_created, line = self._sync_one_category(
                        categ, parent_ps, counts.get(categ.id, 0) > 0, used, by_ps, lang_map, main_id, main_lang)
                self.env.cr.commit()
            except Exception as exc:
                errors += 1
                lines.append(f'[ERR] {categ.complete_name}: {exc}')
                continue
            ps_of[categ.id] = ps_id
            used[ps_id] = categ.id
            created += was_created
            reused += not was_created
            lines.append(line)
        params.set_param('ke_prestashop_sync.category_tree_from_odoo', 'True')
        PsCat._sync_from_prestashop(self.client)
        lines.append(f'Riusate {reused}, create {created}, errori {errors}. Per spostare anche i prodotti già sul sito '
                     f'serve l\'opzione "Sostituisci la categoria sul negozio" e un export.')
        log_rec.write({'state': 'done' if not errors else 'error', 'end_date': fields.Datetime.now(),
                       'products_total': len(categories), 'products_created': created,
                       'products_updated': reused, 'products_error': errors, 'log_lines': '\n'.join(lines)})
        self.env.cr.commit()
        return created, reused, errors

    # ------------------------------------------------------------------
    # 6. Reset link orfani (ps_product_id punta a prodotto PS cancellato)
    # ------------------------------------------------------------------

    def reset_orphaned_ps_links(self):
        """
        Azzera ps_product_id (e ps_combination_id delle varianti) sui prodotti
        Odoo il cui ID non esiste più su PS. Lascia ps_sync_enabled invariato,
        così un successivo export li ricrea. Restituisce il numero di prodotti.
        """
        ps_ids = set(self.client.get_product_ids())
        orphans = self.env['product.template'].search([
            ('ps_product_id', '>', 0),
        ]).filtered(lambda t: t.ps_product_id not in ps_ids)
        count = len(orphans)
        if orphans:
            orphans.write({'ps_product_id': 0, 'ps_image_synced': False})
            orphans.product_variant_ids.filtered('ps_combination_id').write(
                {'ps_combination_id': 0})
        # Varianti come prodotti separati e vecchi prodotti delle varianti: anche loro sul negozio.
        Variant = self.env['product.product'].with_context(active_test=False)
        for field in ('ps_variant_product_id', 'ps_legacy_product_id'):
            gone = Variant.search([(field, '>', 0)]).filtered(lambda v: v[field] not in ps_ids)
            if gone:
                gone.write({field: 0})
        self.env.cr.commit()
        return count

    def reset_all_ps_links(self):
        """Azzera TUTTI i collegamenti PrestaShop (ps_product_id,
        ps_combination_id, ps_image_synced) senza chiamate API. Da usare per
        ripartire da zero dopo aver svuotato il catalogo su PrestaShop.
        Restituisce (n_prodotti, n_varianti).
        """
        templates = self.env['product.template'].search([
            '|', ('ps_product_id', '!=', 0), ('ps_image_synced', '=', True),
        ])
        variants = self.env['product.product'].with_context(active_test=False).search(
            ['|', '|', ('ps_combination_id', '!=', 0), ('ps_variant_product_id', '!=', 0), ('ps_legacy_product_id', '!=', 0)])
        n_t, n_v = len(templates), len(variants)
        if templates:
            templates.write({'ps_product_id': 0, 'ps_image_synced': False})
        if variants:
            variants.write({'ps_combination_id': 0, 'ps_variant_product_id': 0, 'ps_legacy_product_id': 0})
        self.env.cr.commit()
        return n_t, n_v

    # ------------------------------------------------------------------
    # 7. Import ordini PS → Odoo
    # ------------------------------------------------------------------

    # Stati PS che costituiscono un ordine da importare (pagato/in lavorazione)
    _ORDERS_CURSOR = 'ke_prestashop_sync.orders_cursor'
    # Consegne degli ordini importati (2026-12-09): niente SMS né email di spedizione da Odoo al cliente. Amazon
    # vieta di contattare i clienti (l'indirizzo anonimo inoltra comunque) e PrestaShop manda già le sue.
    _NO_CUSTOMER_MESSAGES = {'skip_sms': True, 'ke_no_delivery_mail': True}

    def _order_cancel_states(self):
        """Stati PS che annullano l'ordine: Annullato, Rimborsato, Errore di pagamento (id standard di PS)."""
        raw = self._param('order_cancel_states') or '6,7,8'
        return {int(x) for x in raw.split(',') if x.strip().isdigit()}

    def _order_state(self, state_id):
        """(nome, spedito) dello stato PS: dagli stati del negozio, letti una volta per giro."""
        if getattr(self, '_order_states_cache', None) is None:
            try:
                self._order_states_cache = self.client.get_order_states()
            except Exception as exc:  # noqa: BLE001 - senza gli stati valgono quelli standard
                _log.warning('Stati ordine PS non letti: %s', exc)
                self._order_states_cache = {}
        info = self._order_states_cache.get(state_id)
        if info:
            return info['name'] or self.client.order_state_label(state_id), info['shipped']
        return self.client.order_state_label(state_id), state_id in (4, 5)

    def import_orders_from_ps(self, log_rec, hours_back=24, date_from=None, date_to=None):
        """
        Ordini PS → ordini di vendita (2026-12-09).
        - Senza periodo (cron e "nuovi e aggiornati"): ordini creati o cambiati dall'ultimo import, cioè con
          data di modifica PS da quella dell'ultimo ordine visto (la prima volta: ultime hours_back ore).
        - Con periodo (date_from/date_to 'YYYY-MM-DD', anche per lo storico): ordini creati in quei giorni.
        Mai doppioni: un ordine già in Odoo (ps_order_id, indice univoco) si aggiorna e basta. Nuovo: confermato
        (riserva la merce in magazzino). Spedito su PS: consegna convalidata. Annullato su PS: annullato in
        Odoo. Già annullato prima di arrivare in Odoo: non si importa.
        """
        params = self.env['ir.config_parameter'].sudo()
        incremental = not (date_from or date_to)
        if incremental:
            since = params.get_param(self._ORDERS_CURSOR) or (
                datetime.now() - timedelta(hours=hours_back or 24)).strftime('%Y-%m-%d %H:%M:%S')
            heads = self.client.get_order_list('date_upd', since, '2100-01-01 00:00:00')
            lines = [f'Ordini creati o cambiati su PS dal {since}: {len(heads)}']
        else:
            start, end = f'{date_from or "2000-01-01"} 00:00:00', f'{date_to or "2100-01-01"} 23:59:59'
            heads = self.client.get_order_list('date_add', start, end)
            lines = [f'Ordini creati su PS dal {start[:10]} al {end[:10]}: {len(heads)}']

        cancel_states = self._order_cancel_states()
        total = len(heads)
        created = updated = skipped = err = 0
        cursor = None
        failed = False
        SaleOrder = self.env['sale.order']

        for i, head in enumerate(heads, 1):
            order_id = int(head.get('id') or 0)
            state_id = int(head.get('current_state') or 0)
            try:
                with self.env.cr.savepoint():
                    sale = SaleOrder.search([('ps_order_id', '=', order_id)], limit=1)
                    if sale:
                        if self._update_ps_order(sale, state_id, lines):
                            updated += 1
                        else:
                            skipped += 1
                    elif state_id in cancel_states:
                        lines.append(f'[SKIP] Ordine PS #{order_id}: annullato prima dell\'import')
                        skipped += 1
                    else:
                        sale = self._create_sale_order_from_ps(self.client.get_order(order_id), lines)
                        if sale:
                            lines.append(f'[NEW] Ordine PS #{order_id} → {sale.name}')
                            created += 1
                        else:
                            lines.append(f'[SKIP] Ordine PS #{order_id}: nessuna riga')
                            skipped += 1
                if not failed:
                    cursor = head.get('date_upd') or cursor
            except Exception as exc:
                _log.warning('import_orders: errore ordine ps_id=%s: %s', order_id, exc, exc_info=True)
                lines.append(f'[ERR] Ordine PS #{order_id}: {exc}')
                err += 1
                failed = True  # il prossimo giro riparte da questo ordine

            counters = {'products_total': created + updated + skipped + err, 'products_created': created,
                        'products_updated': updated, 'products_skipped': skipped, 'products_error': err}
            if self._tick(log_rec, i, total, lines, counters):
                self._finalize_cancelled(log_rec, lines, counters)
                return created, skipped, err

        if incremental and cursor:
            params.set_param(self._ORDERS_CURSOR, cursor)
        log_rec.write({
            'state': 'done' if err == 0 else 'error',
            'products_total': created + updated + skipped + err,
            'products_created': created,
            'products_updated': updated,
            'products_skipped': skipped,
            'products_error': err,
            'end_date': fields.Datetime.now(),
            'log_lines': '\n'.join(lines),
        })
        self.env.cr.commit()
        return created, skipped, err

    def _update_ps_order(self, sale, state_id, lines):
        """Ordine già in Odoo: stato PS, poi conferma, spedizione o annullamento. True se è cambiato qualcosa."""
        label, shipped = self._order_state(state_id)
        before = (sale.ps_order_state, sale.state, tuple(sale.picking_ids.mapped('state')))
        if sale.ps_order_state != label:
            sale.ps_order_state = label
        if state_id in self._order_cancel_states():
            self._cancel_sale(sale, lines)
        else:
            self._progress_sale(sale, shipped, lines)
        changed = before != (sale.ps_order_state, sale.state, tuple(sale.picking_ids.mapped('state')))
        if changed:
            lines.append(f'[UPD] Ordine PS #{sale.ps_order_id} → {sale.name}: {label}')
        return changed

    def _progress_sale(self, sale, shipped, lines):
        """Conferma l'ordine (riserva la merce); se spedito su PS convalida la consegna."""
        if sale.state == 'cancel':
            return
        if sale.state == 'draft':
            if not sale.order_line.filtered(lambda l: l.product_id and l.product_id.type != 'service'):
                return
            date_order = sale.date_order
            sale.action_confirm()
            sale.date_order = date_order  # action_confirm la porta a oggi
        start = self._param('orders_stock_from')
        if start and str(sale.date_order.date()) < start:
            # Prima della data "Scarica il magazzino dagli ordini dal": la giacenza ne tiene già conto.
            pickings = sale.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
            if pickings:
                pickings.action_cancel()
                sale.message_post(body=f'Ordine precedente al {start}: nessun movimento di magazzino (la giacenza '
                                       f'ne tiene già conto). Consegna {", ".join(pickings.mapped("name"))} annullata.')
            return
        if shipped:
            for picking in sale.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel')):
                for move in picking.move_ids:
                    move.quantity = move.product_uom_qty
                    move.picked = True  # Odoo 19: _action_done elabora solo i movimenti prelevati
                try:
                    picking.with_context(skip_immediate=True, skip_backorder=True, **self._NO_CUSTOMER_MESSAGES)._action_done()
                except Exception as exc:  # noqa: BLE001
                    lines.append(f'[ERR] {sale.name}: consegna {picking.name} da convalidare a mano: {exc}')
                    sale.message_post(body=f'Spedito su PrestaShop, consegna {picking.name} non convalidata: {exc}')

    def _cancel_sale(self, sale, lines):
        """Annullato su PS: annullato in Odoo, se la merce non è già uscita."""
        if sale.state == 'cancel':
            return
        if sale.picking_ids.filtered(lambda p: p.state == 'done'):
            if not sale.ps_order_cancel_warned:
                sale.ps_order_cancel_warned = True
                sale.message_post(body='Annullato o rimborsato su PrestaShop, ma la consegna è già convalidata in '
                                       'Odoo: se la merce rientra registra il reso.')
                lines.append(f'[ATTENZIONE] {sale.name}: annullato su PS dopo la spedizione, verifica il reso')
            return
        sale._action_cancel()

    @staticmethod
    def _ps_datetime_to_utc(value):
        """Data PS (ora italiana del negozio, 'YYYY-MM-DD HH:MM:SS') → UTC come la vuole Odoo."""
        try:
            local = datetime.strptime(value, '%Y-%m-%d %H:%M:%S')
        except (TypeError, ValueError):
            return None
        return local.replace(tzinfo=ZoneInfo('Europe/Rome')).astimezone(timezone.utc).replace(tzinfo=None)

    def _ps_team(self):
        """Team di vendita "PrestaShop" (canale nelle analisi vendite), creato al primo ordine."""
        team = self.env['crm.team'].search([('name', '=', 'PrestaShop')], limit=1)
        return team or self.env['crm.team'].create({'name': 'PrestaShop'})

    def _ps_service_product(self, code, name):
        """Prodotto servizio per spese di spedizione e sconti degli ordini PS."""
        product = self.env['product.product'].search([('default_code', '=', code)], limit=1)
        if not product:
            product = self.env['product.template'].create({
                'name': name, 'default_code': code, 'type': 'service', 'list_price': 0.0,
                'ps_sync_enabled': False, 'sale_ok': True, 'purchase_ok': False,
            }).product_variant_ids[:1]
        return product

    def _create_sale_order_from_ps(self, ps_order, lines=None):
        """Crea il sale.order dell'ordine PS, confermato (e convalidato se già spedito)."""
        lines = lines if lines is not None else []
        order_id = int(ps_order.get('id', 0))
        customer_id = int(ps_order.get('id_customer', 0))
        delivery_addr_id = int(ps_order.get('id_address_delivery', 0))
        invoice_addr_id = int(ps_order.get('id_address_invoice', 0) or delivery_addr_id)

        order_rows = ps_order.get('associations', {}).get('order_rows', [])
        if isinstance(order_rows, dict):
            order_rows = [order_rows]
        if not order_rows:
            return None

        partner = self._find_or_create_partner(customer_id)
        if not partner:
            raise ValueError(f'Impossibile trovare/creare il cliente PS #{customer_id}')
        shipping = self._find_or_create_address(partner, delivery_addr_id, 'delivery') or partner
        invoice = self._find_or_create_address(partner, invoice_addr_id, 'invoice') or partner

        order_lines = []
        for row in order_rows:
            ps_product_id = int(row.get('product_id', 0))
            qty = float(row.get('product_quantity', 1))
            unit_price = float(row.get('unit_price_tax_excl', row.get('product_price', 0)))
            product_name = row.get('product_name', '')

            # Prodotto PS di una variante (modalità prodotti separati) o
            # sostituito dalla famiglia con combinazioni: la variante è quella.
            own_variant = self.env['product.product'].search(
                ['|', ('ps_variant_product_id', '=', ps_product_id),
                 ('ps_legacy_product_id', '=', ps_product_id)], limit=1) if ps_product_id else None
            product = own_variant.product_tmpl_id if own_variant else self.env['product.template'].search(
                [('ps_product_id', '=', ps_product_id)], limit=1) if ps_product_id else None
            # Niente ricerca per nome (2026-12-09): poteva prendere un prodotto diverso con lo stesso nome.
            if product:
                variant = own_variant or self._order_row_variant(product, row)
                order_lines.append((0, 0, {
                    'product_id': variant.id,
                    'product_uom_qty': qty,
                    'price_unit': unit_price,
                    'name': product_name or variant.name,
                }))
            else:
                lines.append(f'[ATTENZIONE] Ordine PS #{order_id}: prodotto PS {ps_product_id} "{product_name}" '
                             f'non collegato a Odoo, riga sul prodotto generico')
                order_lines.append((0, 0, {
                    'product_id': self._get_generic_product().id,
                    'product_uom_qty': qty,
                    'price_unit': unit_price,
                    'name': f'[PS:{ps_product_id}] {product_name}',
                }))

        shipping_cost = float(ps_order.get('total_shipping_tax_excl') or 0)
        if shipping_cost:
            product = self._ps_service_product('PS-SHIPPING', 'Spese di spedizione PrestaShop')
            order_lines.append((0, 0, {'product_id': product.id, 'product_uom_qty': 1,
                                       'price_unit': shipping_cost, 'name': 'Spese di spedizione'}))
        discount = float(ps_order.get('total_discounts_tax_excl') or 0)
        if discount:
            product = self._ps_service_product('PS-DISCOUNT', 'Sconto PrestaShop')
            order_lines.append((0, 0, {'product_id': product.id, 'product_uom_qty': 1,
                                       'price_unit': -discount, 'name': 'Sconto'}))

        state_id = int(ps_order.get('current_state', 0))
        state_label, shipped = self._order_state(state_id)
        ps_reference = ps_order.get('reference', '')
        date_order = self._ps_datetime_to_utc(ps_order.get('date_add')) or fields.Datetime.now()

        order_vals = {
            'partner_id': partner.id,
            'partner_shipping_id': shipping.id,
            'partner_invoice_id': invoice.id,
            'date_order': date_order,
            'client_order_ref': ps_reference,
            'ps_order_id': order_id,
            'ps_order_state': state_label,
            'ps_order_reference': ps_reference,
            'team_id': self._ps_team().id,
            'note': f'Ordine PrestaShop #{order_id} — Rif: {ps_reference} — Pagamento: {ps_order.get("payment", "")}',
            'order_line': order_lines,
        }
        if int(self._param('warehouse_id') or 0):
            order_vals['warehouse_id'] = self._warehouse().id
        sale = self.env['sale.order'].create(order_vals)
        self._progress_sale(sale, shipped, lines)
        return sale

    def _map_country(self, ps_country_id):
        """Mappa un id_country PrestaShop su un res.country Odoo (via ISO code)."""
        if not ps_country_id:
            return self.env['res.country']
        try:
            ps_country = self.client.get_country(ps_country_id)
        except Exception:
            return self.env['res.country']
        iso = (ps_country.get('iso_code') or '').upper()
        if iso:
            return self.env['res.country'].search([('code', '=', iso)], limit=1)
        return self.env['res.country']

    def _find_or_create_partner(self, ps_customer_id):
        """Trova o crea il partner Odoo (contatto commerciale) del cliente PS."""
        try:
            ps_customer = self.client.get_customer(ps_customer_id)
        except Exception:
            ps_customer = {}

        email = ps_customer.get('email', '')
        first_name = ps_customer.get('firstname', '')
        last_name = ps_customer.get('lastname', '')
        full_name = f'{first_name} {last_name}'.strip() or f'Cliente PS #{ps_customer_id}'

        if email:
            partner = self.env['res.partner'].search([('email', '=', email)], limit=1)
            if partner:
                return partner

        return self.env['res.partner'].create({
            'name': full_name,
            'email': email,
            'company_type': 'person',
        })

    def _find_or_create_address(self, parent, ps_address_id, addr_type):
        """Trova o crea l'indirizzo (delivery/invoice) figlio del partner."""
        if not ps_address_id:
            return self.env['res.partner']
        try:
            addr = self.client.get_address(ps_address_id)
        except Exception:
            return self.env['res.partner']
        if not addr:
            return self.env['res.partner']

        name = f"{addr.get('firstname', '')} {addr.get('lastname', '')}".strip() or parent.name
        street = addr.get('address1', '') or ''
        zip_code = addr.get('postcode', '') or ''
        country = self._map_country(int(addr.get('id_country', 0) or 0))

        existing = self.env['res.partner'].search([
            ('parent_id', '=', parent.id),
            ('type', '=', addr_type),
            ('street', '=', street),
            ('zip', '=', zip_code),
        ], limit=1)
        if existing:
            return existing

        vals = {
            'parent_id': parent.id,
            'type': addr_type,
            'name': name,
            'street': street,
            'street2': addr.get('address2', '') or '',
            'city': addr.get('city', '') or '',
            'zip': zip_code,
            'phone': addr.get('phone', '') or addr.get('phone_mobile', '') or '',
        }
        if country:
            vals['country_id'] = country.id
        return self.env['res.partner'].create(vals)

    def _get_generic_product(self):
        """Recupera o crea un prodotto generico per righe senza match."""
        product = self.env['product.product'].search(
            [('default_code', '=', 'PS-GENERIC')], limit=1)
        if not product:
            tmpl = self.env['product.template'].create({
                'name': 'Prodotto PrestaShop (generico)',
                'default_code': 'PS-GENERIC',
                # Servizio (2026-12-09): una riga senza prodotto collegato non deve muovere magazzino né
                # finire sul sito.
                'type': 'service',
                'ps_sync_enabled': False,
                'list_price': 0.0,
            })
            product = tmpl.product_variant_ids[:1]
        return product
