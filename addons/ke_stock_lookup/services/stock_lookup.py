"""
Logica della schermata "Cerca merce" (2026-12-16): ricerca per codice e scrittura di quantità, spostamenti e
prezzo. Il wizard (wizard/stock_lookup.py) mostra e raccoglie, qui si decide e si scrive.
"""
from odoo.exceptions import UserError


def _ean_variants(code):
    """Lo stesso EAN come lo scrive chi lo salva: con o senza lo zero davanti (UPC 12 cifre ↔ EAN-13)."""
    out = [code]
    if code.isdigit():
        if len(code) == 13 and code.startswith('0'):
            out.append(code[1:])
        if len(code) == 12:
            out.append('0' + code)
    return out


def packagings_by_ean(env, code):
    """Imballi (product.uom: prodotto + "Confezione da N") con questo EAN (2026-12-21)."""
    return env['product.uom'].search([('barcode', 'in', _ean_variants(code))]).filtered('product_id.active')


def _by_ean(env, code):
    """Per EAN del pezzo o di un suo imballo."""
    return env['product.product'].search([('barcode', 'in', _ean_variants(code))]) \
        | packagings_by_ean(env, code).product_id


def _by_sku(env, code):
    """Codice esatto, dalla fonte più sicura: codice interno, codici fornitore, SKU/FNSKU/ASIN Amazon."""
    Product = env['product.product']
    products = Product.search(['|', ('default_code', '=ilike', code), ('default_code', '=ilike', code + '+')])
    if 'ke_supplier_code' in Product._fields:
        products |= Product.search([('ke_supplier_code', '=ilike', code)])
    sellers = env['product.supplierinfo'].search([('product_code', '=ilike', code)])
    products |= sellers.product_id | sellers.filtered(
        lambda s: not s.product_id and len(s.product_tmpl_id.product_variant_ids) == 1
    ).product_tmpl_id.product_variant_ids
    if 'ke.amazon.listing' in env:
        products |= env['ke.amazon.listing'].search(
            ['|', '|', ('sku', '=ilike', code), ('fnsku', '=ilike', code), ('asin', '=ilike', code)]).product_id
    return products


def find_products(env, code, by='all', limit=100):
    """
    Varianti con questo codice. by: 'ean' solo EAN, 'sku' solo codici, 'all' entrambi (EAN per primi).
    Più prodotti con lo stesso codice escono tutti: sceglie chi cerca (2026-12-18; prima vinceva la prima fonte).
    Con 'ean' e 'sku' basta anche una parte del codice; con 'all' no, lì prosegue la ricerca normale di Odoo.
    """
    code = (code or '').strip()
    Product = env['product.product']
    if not code:
        return Product
    if by == 'ean':
        products = _by_ean(env, code) or Product.search([('barcode', 'ilike', code)], limit=limit)
    elif by == 'sku':
        # Anche con un codice esatto: "MGP-5050100" mostra pure "MGP-5050100B", dopo.
        products = _by_sku(env, code)
        products |= Product.search([('default_code', 'ilike', code)], limit=limit, order='default_code')
        if 'ke_supplier_code' in Product._fields:
            products |= Product.search([('ke_supplier_code', 'ilike', code)], limit=limit)
        if 'ke.amazon.listing' in env:
            products |= env['ke.amazon.listing'].search([('sku', 'ilike', code)], limit=limit).product_id
    else:
        products = _by_ean(env, code) | _by_sku(env, code)
    return products.filtered('active')


def physical_warehouse(env):
    """
    Il magazzino dove sta davvero la merce: quello indicato in ke_amazon_sync ("Magazzino Generale"),
    altrimenti il primo dell'azienda. FBA e FBM sono quote per Amazon: lì non si corregge a mano.
    """
    wh_id = int(env['ir.config_parameter'].sudo().get_param('ke_amazon_sync.default_warehouse_id', 0) or 0)
    warehouse = env['stock.warehouse'].browse(wh_id).exists()
    return warehouse or env['stock.warehouse'].search([('company_id', '=', env.company.id)], limit=1)


def location_stock(env, product, warehouse):
    """[(ubicazione, quantità, riservata)] del prodotto nelle ubicazioni interne del magazzino, per nome."""
    groups = env['stock.quant']._read_group(
        [('product_id', '=', product.id), ('location_id', 'child_of', warehouse.view_location_id.id),
         ('location_id.usage', '=', 'internal')],
        ['location_id'], ['quantity:sum', 'reserved_quantity:sum'])
    rows = [(loc, qty or 0.0, reserved or 0.0) for loc, qty, reserved in groups if qty or reserved]
    return sorted(rows, key=lambda r: r[0].complete_name or '')


def other_stock(env, product, warehouse):
    """'FBA 12 · FBM 3': giacenza negli altri magazzini (solo da leggere)."""
    out = []
    for wh in env['stock.warehouse'].search([('id', '!=', warehouse.id), ('company_id', '=', env.company.id)]):
        groups = env['stock.quant']._read_group(
            [('product_id', '=', product.id), ('location_id', 'child_of', wh.view_location_id.id),
             ('location_id.usage', '=', 'internal')], [], ['quantity:sum'])
        qty = groups[0][0] if groups else 0
        if qty:
            out.append(f'{wh.code or wh.name} {qty:g}')
    return ' · '.join(out)


def _single_quant(env, product, location):
    quants = env['stock.quant'].search([('product_id', '=', product.id), ('location_id', '=', location.id)])
    if len(quants) > 1:
        raise UserError(f'{product.display_name} in {location.complete_name}: più lotti o colli, '
                        'da correggere dal menu Inventario.')
    return quants


def set_quantity(env, product, location, quantity):
    """Rettifica di inventario: l'ubicazione passa a 'quantity' (movimento verso/da Rettifiche di inventario)."""
    Quant = env['stock.quant'].with_context(inventory_mode=True)
    quant = _single_quant(env, product, location)
    if quant:
        if quant.reserved_quantity > quantity:
            raise UserError(f'{product.display_name} in {location.complete_name}: {quant.reserved_quantity:g} '
                            f'pezzi sono già riservati per ordini, la quantità non può scendere sotto.')
        quant.with_context(inventory_mode=True).inventory_quantity = quantity
    else:
        quant = Quant.create({'product_id': product.id, 'location_id': location.id,
                              'inventory_quantity': quantity})
    quant.with_context(inventory_name='Cerca merce: quantità corretta')._apply_inventory()


def move_quantity(env, product, location, destination, quantity):
    """Sposta 'quantity' pezzi da un'ubicazione all'altra (movimento interno già fatto)."""
    quant = _single_quant(env, product, location)
    free = (quant.quantity - quant.reserved_quantity) if quant else 0
    if quantity > free + 1e-6:
        raise UserError(f'{product.display_name}: in {location.complete_name} ci sono solo {free:g} pezzi '
                        'liberi da spostare.')
    vals = quant.with_context(inventory_name='Cerca merce: spostamento')._get_inventory_move_values(
        quantity, location, destination)
    env['stock.move'].create(vals)._action_done()
