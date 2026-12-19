"""
Varianti delle famiglie da catalogo fornitore e inserzioni Amazon (2026-12-19).

Le mappe del Full Import (_MatchMaps) leggono codice ed EAN dal prodotto, vuoti quando ha più varianti: una
famiglia nata dal catalogo, mai vista su Amazon, non veniva riconosciuta e l'import creava un doppione
(58 degli 84 prodotti creati dall'import della Germania, es. PFS-1654124+ accanto a PFS-1654124).

- CatalogVariantIndex: variante di catalogo senza ASIN né inserzioni per EAN o codice; lo usa l'import.
- link_family: la famiglia diventa riconoscibile dalla sync (stessa regola di product_family_amazon.py).
- merge_blocker / merge_into_catalog: unione di un doppione già creato nella variante di catalogo.
"""
from markupsafe import Markup

from odoo.exceptions import UserError

_VARIANT_FIELDS = ('x_amazon_sku', 'x_amazon_asin', 'x_amazon_fnsku', 'x_amazon_sku_previous',
                   'x_amazon_image_url', 'x_amazon_gallery_pending', 'x_amazon_fba_qty_snapshot')
_FAMILY_FIELDS = ('x_amazon_product_type', 'x_amazon_category', 'x_amazon_brand', 'x_amazon_fulfillment',
                  'x_amazon_status')


def _helpers():
    from .sync_engine import _clean_code, _normalize_ean
    return _clean_code, _normalize_ean


class CatalogVariantIndex:
    """Varianti attive di famiglie, senza ASIN (nemmeno sulle inserzioni), per codice (senza "+") e per EAN."""

    def __init__(self, env):
        self.env = env
        clean_code, normalize_ean = _helpers()
        env.flush_all()
        env.cr.execute("""
            SELECT p.id, p.default_code, p.barcode
              FROM product_product p
              JOIN product_template t ON t.id = p.product_tmpl_id AND t.active
             WHERE p.active
               AND coalesce(p.x_amazon_asin, '') = ''
               AND NOT EXISTS (SELECT 1 FROM ke_amazon_listing l WHERE l.product_id = p.id AND coalesce(l.asin, '') <> '')
               AND (coalesce(t.x_amazon_parent_asin, '') <> ''
                    OR EXISTS (SELECT 1 FROM product_product o
                                WHERE o.product_tmpl_id = t.id AND o.active AND o.id <> p.id))
             ORDER BY p.id DESC""")
        self.by_code, self.by_ean, self.ean_of = {}, {}, {}
        for pid, code, barcode in env.cr.fetchall():   # id decrescente: a parità vince la più vecchia
            if code:
                self.by_code[clean_code(code)] = pid
            if barcode:
                self.by_ean[normalize_ean(barcode)] = pid
                self.ean_of[pid] = normalize_ean(barcode)

    def find(self, sku, ean=None):
        """(variante, motivo del dubbio o None). Prima l'EAN, poi il codice uguale allo SKU senza "+"."""
        clean_code, normalize_ean = _helpers()
        ean = normalize_ean(ean) if ean else ''
        pid = self.by_ean.get(ean) if ean else None
        if pid:
            return self.env['product.product'].browse(pid), None
        pid = self.by_code.get(clean_code(sku)) if sku else None
        if not pid:
            return self.env['product.product'], None
        doubt = 'EAN diverso su Amazon' if ean and self.ean_of.get(pid) not in (None, ean) else None
        return self.env['product.product'].browse(pid), doubt

    def forget(self, variant):
        for mapping in (self.by_code, self.by_ean):
            for key in [k for k, pid in mapping.items() if pid == variant.id]:
                del mapping[key]


def link_family(template, values):
    """Dati Amazon mancanti sulla famiglia di catalogo. Nome, prezzi, categoria e varianti non si toccano."""
    vals = {f: values[f] for f in _FAMILY_FIELDS if values.get(f) and not template[f]}
    if not template.x_amazon_parent_asin:
        vals['x_amazon_parent_asin'] = f'ODOO-FAM-{template.id}'
    if vals:
        template.write(vals)


def amazon_ids(variant):
    """(SKU, ASIN) della variante: suoi, del prodotto se ha una variante sola, o della prima inserzione."""
    tmpl = variant.product_tmpl_id
    single = len(tmpl.product_variant_ids) == 1
    listing = variant.env['ke.amazon.listing'].sudo().search(
        [('product_id', '=', variant.id), ('sku', '!=', False)], order='id', limit=1)
    return (variant.x_amazon_sku or (single and tmpl.x_amazon_sku) or listing.sku or '',
            variant.x_amazon_asin or (single and tmpl.x_amazon_asin) or listing.asin or '')


def merge_blocker(double, target):
    """Motivo per cui 'double' non si può unire in 'target', o None."""
    env = double.env
    if double == target or not double.active or not target.active:
        return 'prodotto archiviato o uguale'
    if double.product_tmpl_id == target.product_tmpl_id:
        return 'stessa famiglia'
    asin = amazon_ids(double)[1]
    if target.x_amazon_asin and target.x_amazon_asin != asin:
        return f'la variante di catalogo ha già un altro ASIN ({target.x_amazon_asin})'
    if env['stock.quant'].sudo().search_count(
            [('product_id', '=', double.id), ('reserved_quantity', '!=', 0)], limit=1):
        return 'ha giacenza riservata'
    if env['stock.move'].sudo().search_count(
            [('product_id', '=', double.id), ('state', 'not in', ('done', 'cancel'))], limit=1):
        return 'ha movimenti di magazzino aperti'
    if env['ke.amazon.inbound.plan.box.line'].sudo().search_count([('product_id', '=', double.id)], limit=1):
        return 'è in un piano di spedizione FBA'
    if 'mrp.bom' in env and env['mrp.bom.line'].sudo().search_count([('product_id', '=', double.id)], limit=1):
        return 'è componente di un kit'
    return None


def merge_into_catalog(double, target):
    """
    Unisce il doppione nella variante di catalogo: inserzioni, SKU/ASIN/FNSKU, giacenza interna e righe
    d'ordine ancora modificabili. Della variante di catalogo restano codice, EAN, nome, prezzo, costo e
    famiglia. Il doppione si archivia (mai eliminato). Ritorna {'listings', 'qty', 'order_lines', 'kept_lines'}.
    """
    env = double.env
    reason = merge_blocker(double, target)
    if reason:
        raise UserError(f'{double.default_code or double.display_name}: {reason}.')
    source_tmpl, target_tmpl = double.product_tmpl_id, target.product_tmpl_id
    single = len(source_tmpl.product_variant_ids) == 1
    sku, asin = amazon_ids(double)
    Quant = env['stock.quant'].sudo()
    with env.cr.savepoint():
        # Giacenza: stesso meccanismo di _merge_manual_into_variant (nessun movimento, come il dato iniziale).
        moved = 0.0
        for quant in Quant.search([('product_id', '=', double.id), ('quantity', '!=', 0),
                                   ('location_id.usage', 'in', ('internal', 'transit'))]):
            location, qty = quant.location_id, quant.quantity
            Quant._update_available_quantity(target, location, qty)
            Quant._update_available_quantity(double, location, -qty)
            moved += qty

        vals = {}
        for field in _VARIANT_FIELDS:
            value = double[field] or (single and field in source_tmpl._fields and source_tmpl[field])
            if value and not target[field]:
                vals[field] = value
        for field, value in (('x_amazon_sku', sku), ('x_amazon_asin', asin)):
            if value and not target[field]:
                vals[field] = value
        # Prima si liberano sul doppione: una ricerca per SKU o ASIN deve trovare solo la variante di catalogo.
        double.write({'x_amazon_sku': False, 'x_amazon_asin': False, 'x_amazon_fnsku': False})
        if single:
            source_tmpl.write({f: False for f in ('x_amazon_sku', 'x_amazon_asin', 'x_amazon_fnsku')
                               if f in source_tmpl._fields})
        if vals:
            target.write(vals)
        link_family(target_tmpl, {f: source_tmpl[f] for f in _FAMILY_FIELDS})

        listings = env['ke.amazon.listing'].sudo().search([('product_id', '=', double.id)])
        # Spostati dall'unione: non diventano "Abbinato a mano".
        listings.with_context(ke_import_listing=True).write({'product_id': target.id})
        env['ke.amazon.resell.offer'].sudo().search([('product_id', '=', double.id)]).write(
            {'product_id': target.id})

        moved_lines = kept_lines = 0
        for line in env['sale.order.line'].sudo().search([('product_id', '=', double.id)]):
            if line.product_updatable and line.state != 'cancel':
                # Prezzo e descrizione di Amazon: scritti insieme al prodotto non si ricalcolano.
                line.write({'product_id': target.id, 'price_unit': line.price_unit, 'name': line.name})
                moved_lines += 1
            else:
                kept_lines += 1

        source_tmpl.message_post(body=Markup(
            'Doppione di catalogo: <b>{}</b> ({}) unito nella variante <b>{}</b> e archiviato.').format(
            double.default_code or double.display_name, asin or '-', target.display_name))
        target_tmpl.message_post(body=Markup(
            'Variante <b>{}</b>: unito il doppione Amazon <b>{}</b> ({}). Inserzioni spostate: {}, '
            'giacenza spostata: {}.').format(
            target.default_code or target.display_name, sku or double.display_name, asin or '-',
            len(listings), f'{moved:g}'))
        others = source_tmpl.product_variant_ids - double
        double.write({'active': False})
        if not others:
            source_tmpl.write({'active': False})
    return {'listings': len(listings), 'qty': moved, 'order_lines': moved_lines, 'kept_lines': kept_lines}
