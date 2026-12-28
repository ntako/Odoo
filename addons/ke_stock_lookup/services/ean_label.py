"""
Etichetta EAN del prodotto (2026-12-28): per rimettere l'etichetta a un pezzo (o a una confezione) arrivato con il
codice rovinato. 40x30 mm, lo stesso rotolo delle etichette FNSKU (GK420t, ZD411, 203 dpi): nome, variante, codice
del produttore e codice a barre.

Il codice a barre è disegnato come in ke_amazon_sync (etichetta FNSKU): rettangoli SVG in millimetri, un modulo =
0,25 mm = 2 punti esatti della testina, nessun viewBox (lxml lo porta in minuscolo e wkhtmltopdf perde la scala),
nessuna richiesta di rete.
"""
import re

from markupsafe import Markup
from reportlab.graphics.barcode import createBarcodeDrawing
from reportlab.graphics.shapes import Group, Rect

MODULE_MM = 0.25

# Prefisso del fornitore davanti al codice del produttore: "TUB-", "PFS-", "SUDP-", "C4C-"…
_PREFIX = re.compile(r'^[A-Z][A-Z0-9]{1,5}-(?=.)')


def ean_check_ok(code):
    """Cifra di controllo GS1 (EAN-8, UPC-A, EAN-13, GTIN-14)."""
    if not code.isdigit() or len(code) not in (8, 12, 13, 14):
        return False
    digits = [int(c) for c in code]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(digits[:-1])))
    return (10 - total % 10) % 10 == digits[-1]


def symbology(code):
    """
    Tipo di codice a barre per il codice dato: EAN-13 (anche per gli UPC da 12 cifre, con lo zero davanti: stesse
    barre), EAN-8, altrimenti Code128 (GTIN-14 delle scatole, codici non GS1). None se non è un EAN valido ma ne ha
    l'aspetto (cifra di controllo sbagliata): meglio non stampare un codice che il lettore non riconoscerà.
    """
    if code.isdigit() and len(code) in (8, 12, 13):
        if not ean_check_ok(code):
            return None
        return ('EAN8', code[:7]) if len(code) == 8 else ('EAN13', code.zfill(13)[:12])
    return 'Code128', code


def barcode_svg(code, module_mm=MODULE_MM):
    """Codice a barre come SVG con le barre in millimetri; alto quanto il contenitore."""
    kind, value = symbology(code)
    drawing = createBarcodeDrawing(kind, value=value, barWidth=1, barHeight=1, humanReadable=False, quiet=False)
    bars, stack = [], [drawing]
    while stack:
        node = stack.pop()
        if isinstance(node, Rect):
            bars.append(node)
        elif isinstance(node, Group):
            stack.extend(node.contents)
        elif hasattr(node, 'draw'):
            stack.append(node.draw())
    # Il rettangolo largo quanto tutto il disegno è lo sfondo, non una barra; le barre di guardia dell'EAN (più
    # lunghe) qui hanno l'altezza delle altre.
    x0 = min((bar.x for bar in bars if bar.width < drawing.width), default=0)
    rects = ''.join(
        f'<rect x="{(bar.x - x0) * module_mm:g}mm" y="0" width="{bar.width * module_mm:g}mm" height="100%"/>'
        for bar in sorted(bars, key=lambda bar: bar.x) if bar.width < drawing.width and bar.width > 0)
    right = max((bar.x + bar.width for bar in bars if bar.width < drawing.width), default=0)
    return Markup(f'<svg xmlns="http://www.w3.org/2000/svg" fill="#000" width="{(right - x0) * module_mm:g}mm" '
                  f'height="100%" style="display:block;margin:0 auto;">{rects}</svg>')


def manufacturer_code(product):
    """
    Codice del produttore: il codice interno senza il prefisso del fornitore (TUB-12345 → 12345, PFS-1004767 →
    1004767), deciso con l'utente il 2026-12-28. Senza un prefisso riconoscibile, il codice del fornitore nella
    scheda Acquisti; se non c'è, il codice interno com'è.
    """
    code = (product.default_code or '').strip()
    if code and _PREFIX.match(code):
        return _PREFIX.sub('', code)
    supplier = product.seller_ids.filtered(lambda s: s.product_code and s.product_id in (product, product.browse()))
    return (supplier[:1].product_code or code or '').strip()


def variant_text(product):
    """Valori della variante su una riga ("Rosso · 10 g"): su 40 mm "Colore: Rosso, Peso: 10 g" non ci sta."""
    return ' · '.join(product.product_template_attribute_value_ids.mapped('name'))


def label_values(product, code, pack=None):
    """Testi dell'etichetta. 'code' è l'EAN da stampare (del pezzo o della confezione 'pack')."""
    return {
        'name': product.name,
        'variant': variant_text(product),
        'code': manufacturer_code(product),
        'pack': pack.name if pack else '',
        'barcode': code,
        'svg': barcode_svg(code),
    }
