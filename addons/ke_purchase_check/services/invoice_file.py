"""
Lettura del file della fattura del fornitore (2026-12-28). Per ora il CSV di Tubertini (FT_1_8317.csv): una riga per
articolo con codice, EAN, quantità, prezzo, sconto e importo. Verificato riga per riga sulla fattura 8317 in PDF:
stesse righe, stessi importi; il CSV non ha il piede (sconto finanziario, trasporto, totale), che si scrive a mano
nel controllo. L'XML della fattura elettronica (FatturaPA) sarà un altro formato qui.
"""
import csv
import io
import re
from dataclasses import dataclass

from odoo.exceptions import UserError

# Formati: etichetta, prefisso e suffisso dei codici in Odoo ("TUB-" + "24218" per il "24218XX" del file),
# sconto finanziario abituale (Tubertini: "BONIFICO ... SC5").
FORMATS = {
    'tubertini_csv': {'label': 'Tubertini (CSV)', 'prefix': 'TUB-', 'suffix': 'XX', 'financial_discount': 5.0},
}

_TUB_COLUMNS = {
    'code': 'CodiceArticolo', 'description': 'Descrizione', 'ean': 'EAN', 'qty': 'Qta', 'list_price': 'RRP',
    'price': 'Prezzo', 'discount': 'Sconto', 'amount': 'Totale', 'vat': 'Iva',
}
# "SC.MERCE": sconto merce, cioè omaggio (in fattura a 0, IVA "S15": esclusa).
_FREE = re.compile(r'^SC\.?\s*MERCE$', re.I)


@dataclass
class InvoiceRow:
    sequence: int
    code: str
    description: str
    ean: str
    qty: float
    list_price: float
    price: float
    discount_text: str
    discount: float
    amount: float
    free: bool
    vat: str


def number(text):
    """'1.234,56' → 1234.56; '3,660' → 3.66; '' → 0."""
    text = (text or '').strip().replace(' ', '')
    if not text:
        return 0.0
    if ',' in text:
        text = text.replace('.', '').replace(',', '.')
    try:
        return float(text)
    except ValueError:
        raise UserError(f'"{text}" non è un numero.') from None


def discount(text):
    """
    Sconto del fornitore in percentuale unica: '46+10' → 51.4 (a cascata), '50,00' → 50, '' → 0.
    Restituisce (percentuale, omaggio). Uno sconto che non si capisce ferma la lettura: meglio che indovinare.
    """
    text = (text or '').strip()
    if not text:
        return 0.0, False
    if _FREE.match(text):
        return 100.0, True
    if not re.fullmatch(r'\d+(?:[.,]\d+)?(?:\s*\+\s*\d+(?:[.,]\d+)?)*', text):
        raise UserError(f'Sconto "{text}" non riconosciuto: scrivi come va letto a chi mantiene il modulo.')
    rest = 1.0
    for part in text.split('+'):
        rest *= 1 - number(part) / 100
    return round((1 - rest) * 100, 6), False


def decode(data):
    for encoding in ('utf-8-sig', 'cp1252', 'latin-1'):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode('latin-1', errors='replace')


def parse(fmt, data):
    if fmt == 'tubertini_csv':
        return _tubertini_csv(decode(data))
    raise UserError(f'Formato "{fmt}" non gestito.')


def _tubertini_csv(text):
    reader = csv.DictReader(io.StringIO(text), delimiter=';')
    header = [h.strip() for h in (reader.fieldnames or [])]
    missing = [c for c in _TUB_COLUMNS.values() if c not in header]
    if missing:
        raise UserError(f'Il file non sembra il CSV di una fattura Tubertini: mancano le colonne {", ".join(missing)}.')
    rows = []
    for raw in reader:
        row = {k.strip(): (v or '').strip() for k, v in raw.items() if k}
        get = lambda key: row.get(_TUB_COLUMNS[key], '')
        if not get('code') and not get('ean'):
            continue
        pct, free = discount(get('discount'))
        rows.append(InvoiceRow(
            sequence=len(rows) + 1, code=get('code'), description=' '.join(get('description').split()),
            ean=get('ean'), qty=number(get('qty')), list_price=number(get('list_price')), price=number(get('price')),
            discount_text=get('discount'), discount=pct, amount=number(get('amount')), free=free, vat=get('vat')))
    if not rows:
        raise UserError('Nessuna riga di articoli nel file.')
    return rows


def ref_from_filename(name):
    """'FT_1_8317.csv' → '8317': il numero della fattura, se il nome lo dice."""
    match = re.search(r'FT_\d+_(\d+)', name or '', re.I)
    return match[1] if match else ''
