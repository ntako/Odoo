"""
Specifiche dalla descrizione nell'arricchimento (2026-11-28).

Colonna mappata a "Specifiche dalla descrizione" (_spec_text): dove le colonne delle specifiche della riga
sono vuote, lunghezza, diametro, peso, grammatura di lancio, carico di rottura, misura dell'amo, pezzi e
colore si leggono dalla descrizione (ke_product_catalog/spec_text.py). Con una specifica scelta sulla
colonna, solo quella. Mai sopra un valore che la riga ha nelle sue colonne; fonte "Fornitore" come le altre.

Colori in sigla (Pure Fishing "S PFGD PHP"): il nome si impara dalle righe dello stesso file che hanno sia la
descrizione sia il colore; le sigle che il file non spiega mai vanno nel riepilogo. Per quelle c'è il dizionario del
preset ("Sigle dei colori", una per riga "S MAC AYU = Mackerel Ayu"), che vale sopra quanto imparato dal file.
"""
import re
from collections import Counter

from odoo.addons.ke_product_catalog.spec_rules import SPEC_KEYS, parse_spec
from odoo.addons.ke_product_catalog.spec_text import TEXT_SPECS, ColorLexicon, specs_from_text, is_rod


def parse_color_codes(text):
    """Righe "sigla = colore" (anche "sigla: colore") → {sigla: colore}; le altre righe si ignorano."""
    codes = {}
    for line in str(text or '').splitlines():
        if re.search(r'[:=]', line):
            code, color = (p.strip() for p in re.split(r'\s*[:=]\s*', line, maxsplit=1))
            if code and color:
                codes[code] = color
    return codes


class TextSpecs:

    def __init__(self, lines_by, spec_lines, rows, value, text_lang, color_codes=''):
        self.lines = lines_by('_spec_text')
        self.codes = set()
        for line in self.lines:
            self.codes |= {line['spec']} if line['spec'] else set(TEXT_SPECS)
        self._value = value
        self._lang = text_lang
        self._category = lines_by('_supplier_category')
        self.found, self.unknown = Counter(), Counter()
        self.lexicon = None
        manual = parse_color_codes(color_codes)
        if 'color' in self.codes and (spec_lines.get('color') or manual):
            self.lexicon = ColorLexicon()
            for code, color in manual.items():
                self.lexicon.teach(code, color)
            for row in rows if spec_lines.get('color') else ():
                color = parse_spec('color', [value(row, l) for l in spec_lines['color']], text_lang)
                if color:
                    self.lexicon.learn(self.text(row), color[1])

    def text(self, row):
        return ' '.join(v for v in (self._value(row, l).strip() for l in self.lines) if v)

    def add(self, row, specs):
        """Aggiunge a specs (della riga) quelle che mancano e la descrizione dà."""
        missing = self.codes - set(specs)
        text = self.text(row) if missing else ''
        if not text:
            return
        category = ' / '.join(v for v in (self._value(row, l).strip() for l in self._category) if v)
        derived = specs_from_text(text, missing, rod=True if is_rod(category) else None)
        if 'color' in missing and 'color' not in derived and self.lexicon:
            color, tail = self.lexicon.lookup(text)
            spec = parse_spec('color', [color], self._lang) if color else None
            if spec:
                derived['color'] = spec
            elif tail:
                self.unknown[tail] += 1
        for code, spec in derived.items():
            specs[code] = spec
            self.found[code] += 1

    def summary(self):
        if not self.lines:
            return []
        labels = {c: SPEC_KEYS[c][1]['it_IT'] for c in self.found if c in SPEC_KEYS}
        out = ['Specifiche dalla descrizione (dove le colonne erano vuote): ' + (', '.join(
            f'{labels.get(c, c)} {n}' for c, n in self.found.most_common()) or 'nessuna')]
        if self.unknown:
            out.append(f'Colori in sigla che il file non spiega (nessuna riga con la sigla e il colore): '
                       f'{len(self.unknown)} sigle su {sum(self.unknown.values())} righe (es. '
                       + ', '.join(f'"{t}" {n}' for t, n in self.unknown.most_common(10)) + ')')
        return out
