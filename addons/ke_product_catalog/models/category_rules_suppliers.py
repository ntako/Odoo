"""
Regole predefinite per i listini dei fornitori (2026-12-03), caricate insieme alle altre da "Carica regole
predefinite". Nascono dalla classificazione del 3/12 (3.173 prodotti in produzione):
- Trabucco: il codice categoria del listino ("001/COMP", "016/SURF"…) → categoria del sito;
- Lineaeffe: il listino non ha categorie, si guarda il nome (abbreviazioni "MUL.", "GALL.", "TOTAN.", misure
  "MM.70 GR.21 COL.529" = esca dura, "D.0,165" = filo); per i codici LNF- e TRA- ("Solo codici"; per Trabucco solo
  se il codice del listino non basta), in quest'ordine:
  la prima che trova vince (priorità crescente);
- Tubertini: il "Gruppo" del listino ("Canne Bolognesi", "Ami Legati", "Monofili Mulinello"…) → categoria;
- C4 / H.Dessault: sottocategorie di "Subacquea e snorkeling", prima dal nome, poi dalla categoria del listino;
  quello che non trova niente va in "Accessori" (debole).
Tupla: (priorità, tipo, testo, si applica a, categoria, debole, tranne se il nome contiene, solo codici).
"""
import re

P = 'Pesca / '
SUB = 'Subacquea e snorkeling / '

# Codice categoria del listino Trabucco → categoria (sotto "Pesca / ").
TRABUCCO = {
    '001/ACCESS': 'Galleggianti / Accessori',
    '001/ANT/30': 'Galleggianti / Mare',
    '001/ANT/45': 'Galleggianti / Mare',
    '001/COMP': 'Galleggianti / Acque interne',
    '001/HOBBY': 'Galleggianti / Acque interne',
    '001/LAGO': 'Galleggianti / Trota lago',
    '001/MATCH': 'Galleggianti / Inglese',
    '001/PIOM45': 'Galleggianti / Mare',
    '001/SLID45': 'Galleggianti / Scorrevoli',
    '001/VELA': 'Galleggianti / Acque interne',
    '001/WAG': 'Galleggianti / Inglese',
    '002/AKU_L': 'Ami / Ami legati',
    '002/AKU_P': 'Ami',
    '002/DRN': 'Ami / Acque interne',
    '002/FDR_P': 'Ami / Acque interne',
    '002/HIS_L': 'Ami / Ami legati',
    '002/HIS_P': 'Ami / Mare',
    '002/LUC': 'Ami / Acque interne',
    '002/PSW_L': 'Ami / Ami legati',
    '002/PSW_P': 'Ami / Acque interne',
    '002/SHK_P': 'Ami / Mare',
    '002/XPS_P': 'Ami / Acque interne',
    '021/AMI': 'Ami / Trota',
    '003/CAST': 'Mulinelli / Mosca',
    '003/FD': 'Mulinelli / Frizione anteriore',
    '003/FDR': 'Mulinelli / Frizione anteriore',
    '003/POWER': 'Mulinelli / Frizione anteriore',
    '003/RD': 'Mulinelli / Frizione posteriore',
    '003/RUN': 'Mulinelli / Bobine',
    '003/SURF': 'Mulinelli / Surfcasting',
    '003/TROLL': 'Mulinelli / Traina e drifting',
    '020/040': 'Mulinelli / Frizione anteriore',
    '020/220': 'Mulinelli / Mosca',
    '019/KK-020': 'Mulinelli / Carpfishing',
    '004/ABB': 'Abbigliamento',
    '019/KK-130': 'Abbigliamento',
    '020/150': 'Abbigliamento',
    '020/230': 'Abbigliamento / Cappelli',
    '024/CG-3': 'Abbigliamento',
    '004/LUG': 'Borse e foderi / Borse generiche',
    '024/CG-2': 'Borse e foderi / Borse generiche',
    '005/BRAID': 'Fili / Trecciati',
    '020/052': 'Fili / Trecciati',
    '005/MONO': 'Fili / Nylon',
    '005/MONO/010': 'Fili / Fluorocarbon',
    '005/MONO/020': 'Fili / Nylon',
    '005/MONO/030': 'Fili / Nylon',
    '005/MONO/040': 'Fili / Nylon',
    '005/MONO/050': 'Fili / Nylon',
    '005/MONO/060': 'Fili / Nylon',
    '005/MONO/070': 'Fili / Nylon',
    '005/MONO/080': 'Fili / Nylon',
    '005/MONO/100': 'Fili / Nylon',
    '005/MONO/110': 'Fili / Nylon',
    '005/MONO/200': 'Fili / Nylon',
    '005/MONO/210': 'Fili / Nylon',
    '021/LINE': 'Fili / Nylon',
    '020/051': 'Fili / Nylon',
    '019/KK-070': 'Fili / Nylon',
    '020/240': 'Fili / Code',
    '006/GNT-FD': 'Esche e pasture / Sfarinati',
    '006/GNT-MT': 'Esche e pasture / Sfarinati',
    '006/GNT-XP': 'Esche e pasture / Sfarinati',
    '006/ING': 'Esche e pasture / Mais',
    '006/PAST': 'Esche e pasture / Sfarinati',
    '006/ULT': 'Esche e pasture / Sfarinati',
    '006/XP-SW': 'Esche e pasture / Sfarinati',
    '006/XP3000': 'Esche e pasture / Sfarinati',
    '007/GUI': 'Canne / Vette',
    '010/VETTE': 'Canne / Vette',
    '008/HAN': 'Guadini, nasse e bilance / Teste di guadino',
    '008/HAN/INN': 'Guadini, nasse e bilance / Teste di guadino',
    '008/HAN/TLS': 'Guadini, nasse e bilance / Pali per guadino',
    '008/NET': 'Guadini, nasse e bilance / Nasse',
    '019/KK-080': 'Guadini, nasse e bilance / Guadini',
    '020/130': 'Guadini, nasse e bilance / Guadini',
    '008/ACC': 'Accessori / Bilance',
    '008/REST': 'Reggicanne e supporti',
    '009/SINK': 'Piombi',
    '019/KK-120': 'Piombi / Carpfishing',
    '021/PIOMBI': 'Piombi',
    '010/SWIVEL': 'Minuteria / Girelle',
    '021/SWIV': 'Minuteria / Girelle',
    '010/MATCH': 'Accessori / Elastici e materiale per montaggio',
    '010/SURF': 'Accessori / Accessori surfcasting',
    '010/UMB': 'Attrezzatura da campo / Ombrelloni',
    '011/BOX': 'Valigette e scatole',
    '011/CHAIR': 'Panieri',
    '011/SEAT-1': 'Panieri / Pedane',
    '011/SEAT-2': 'Panieri / Moduli',
    '011/SEAT-3': 'Panieri',
    '014/ACC': 'Panieri / Accessori',
    '014/CAT': 'Accessori / Fionde e ricambi',
    '014/FEEDER': 'Piombi / Pasturatori',
    '012/BOLO': 'Canne / Bolognesi',
    '042/012/BOLO': 'Canne / Bolognesi',
    '012/SHORT': 'Canne / Bolognesi',
    '012/SPINN': 'Canne / Spinning',
    '012/TROTAT': 'Canne / Trota torrente',
    '013/ROUB': 'Canne / Spondini e roubaisienne',
    '013/T-POLE': 'Canne / Fisse',
    '015/CARP': 'Canne / Carpfishing',
    '019/KK-010': 'Canne / Carpfishing',
    '015/FDR-T': 'Canne / Feeder e ledgering',
    '015/FEEDER': 'Canne / Feeder e ledgering',
    '042/015/FEEDER': 'Canne / Feeder e ledgering',
    '015/MAT-T': 'Canne / Inglesi e match',
    '015/MATCH': 'Canne / Inglesi e match',
    '015/SPEC': 'Canne / Luccio e siluro',
    '024/CG-1': 'Canne / Luccio e siluro',
    '016/BOAT': 'Canne / Bolentino',
    '016/BOAT-T': 'Canne / Bolentino',
    '016/HOBBY': 'Canne / All round',
    '016/SURF': 'Canne / Surfcasting e beach ledgering',
    '016/SURF-T': 'Canne / Surfcasting e beach ledgering',
    '042/016/SURF': 'Canne / Surfcasting e beach ledgering',
    '016/TROLL': 'Canne / Traina e drifting',
    '020/010': 'Canne / Spinning',
    '020/020': 'Canne / Jigging e slow pitch',
    '020/030': 'Canne / Da viaggio',
    '020/200': 'Canne / Mosca',
    '042/020/200': 'Canne / Mosca',
    '020/210': 'Canne / Spinning',
    '042/020/210': 'Canne / Spinning',
    '021/ROD_LK': 'Canne / Trota lago',
    '018/ARTIF': 'Esche artificiali / Egi',
    '018/SABIKI': 'Ami / Sabiki',
    '018/SOFT': 'Esche artificiali / Soft baits',
    '020/060': 'Esche artificiali / Hard baits',
    '020/070': 'Esche artificiali / Soft baits',
    '020/080': 'Esche artificiali / Wire baits',
    '020/090': 'Esche artificiali / Wire baits',
    '020/100': 'Esche artificiali / Jigs',
    '020/120': 'Ami / Assist hook',
    '019/KK-110': 'Ami / Carpfishing',
    '019/KK-060': 'Accessori / Avvisatori e segnalatori',
    '019/KK-030': 'Attrezzatura da campo / Tende',
    '019/KK-090': 'Attrezzatura da campo / Sedie',
    '019/KK-040': 'Borse e foderi / Borse carpfishing',
    '020/115': 'Accessori / Pinze',
    '020/140': 'Borse e foderi / Borse porta artificiali',
    '020/250': 'Valigette e scatole / Porta mosche',
    '021/BOMB': 'Galleggianti / Bombarde',
    '018/ACC': 'Accessori / Accessori vari',
    '007/ACC': 'Accessori / Accessori vari',
    '037/SECT': 'Canne / Vette',
    '039/SECT': 'Canne / Vette',
    '041/SECT': 'Canne / Vette',
    '042/SECT': 'Canne / Vette',
    '042/008': 'Guadini, nasse e bilance / Teste di guadino',
    '099/SFT': 'Minuteria / Componenti per il montaggio',
    '021/ACC': 'Accessori / Accessori vari',
    '010/VARI': 'Accessori / Accessori vari',
}

# Gruppo del listino Tubertini (2026-12-03) → categoria completa; misti ("Non a Catalogo", "Varia") alla
# categoria padre, e così i gruppi larghi ("Guadini" ha anche le teste, "Monofili …" anche fluorocarbon, "Guanti, Cappelli
# e Cuffie"): un prodotto già in una sottocategoria del ramo non si sposta, uno nuovo prende il ramo e la seconda
# passata delle regole del ramo affina. "ESPOSITORI E MATERIALE PUBBL." → Altro / Materiale espositivo (EXPO).
TUBERTINI = {
    'Accessori Canne e Roubasienne': 'Pesca / Accessori',
    'Accessori Non a Catalogo': 'Pesca / Accessori',
    'Accessori Traina': 'Pesca / Accessori',
    'Accessori Vari': 'Pesca / Accessori',
    'Accessori per Panchetti': 'Pesca / Panieri / Accessori',
    'Additivi e Leganti': 'Pesca / Esche e pasture / Colla',
    'Aghi': 'Pesca / Accessori / Strumenti da costruzione',
    'Ami Acque Interne e Mare': 'Pesca / Ami',
    'Ami Drifting, Big Game e Bolentino': 'Pesca / Ami / Drifting, bolentino e traina',
    'Ami Legati': 'Pesca / Ami / Ami legati',
    'Ami Per Artificiali': 'Pesca / Ami / Spinning',
    'Ami Senza Ardiglione': 'Pesca / Ami / Acque interne',
    'Ami T-Layer': 'Pesca / Ami / Acque interne',
    'Ancorette': 'Pesca / Ami / Ancorette',
    'Antenne Galleggianti': 'Pesca / Galleggianti / Accessori',
    'Artificiali Cultiva Jig': 'Pesca / Esche artificiali / Jigs',
    'Artificiali Lanquanfishing Jig': 'Pesca / Esche artificiali / Jigs',
    'Artificiali Light Trolling': 'Pesca / Esche artificiali',
    'Artificiali Non a Catalogo': 'Pesca / Esche artificiali',
    'Artificiali Owner Squid': 'Pesca / Esche artificiali / Egi',
    'Artificiali Owner e Cultiva': 'Pesca / Esche artificiali / Jigs',
    'Artificiali Ryobi': 'Pesca / Esche artificiali',
    'Artificiali Seika Acqua Dolce': 'Pesca / Esche artificiali',
    'Artificiali Seika Inchiku': 'Pesca / Esche artificiali / Jigs',
    'Artificiali Seika Jig': 'Pesca / Esche artificiali',
    'Artificiali Seika Mare': 'Pesca / Esche artificiali',
    'Artificiali Seika Soft': 'Pesca / Esche artificiali / Soft baits',
    'Artificiali Seika Squid': 'Pesca / Esche artificiali / Egi',
    'Assist Hooks': 'Pesca / Ami / Assist hook',
    'Bobine, Manovelle e Varie': 'Pesca / Mulinelli / Bobine',
    'Boiles e Pellet': 'Pesca / Esche e pasture',
    'Bombarde': 'Pesca / Galleggianti / Bombarde',
    'Borse Seika e Ethnic': 'Pesca / Borse e foderi',
    'Borse Termiche': 'Pesca / Borse e foderi / Borse frigo',
    'Borse Varie': 'Pesca / Borse e foderi',
    'Buffetteria Non a Catalogo': 'Pesca / Panieri / Accessori',
    'Calze': 'Pesca / Abbigliamento / Intimo',
    'Canne All Round': 'Pesca / Canne / All round',
    'Canne Beach Ledgering': 'Pesca / Canne / Surfcasting e beach ledgering',
    'Canne Bolentino': 'Pesca / Canne / Bolentino',
    'Canne Bolognesi': 'Pesca / Canne / Bolognesi',
    'Canne Drifting': 'Pesca / Canne / Traina e drifting',
    'Canne Feeder': 'Pesca / Canne / Feeder e ledgering',
    'Canne Fisse': 'Pesca / Canne / Fisse',
    'Canne Fuori Catalogo': 'Pesca / Canne',
    'Canne Inglesi': 'Pesca / Canne / Inglesi e match',
    # Kit carp, pezzi match, Lake Rider: sono tutti roubasienne (le parole carp/match/lake li mandavano altrove).
    'Canne Roubasienne': 'Pesca / Canne / Spondini e roubaisienne',
    'Canne Spinning': 'Pesca / Canne',
    'Canne Surf Casting': 'Pesca / Canne / Surfcasting e beach ledgering',
    'Canne Traina': 'Pesca / Canne / Traina e drifting',
    'Canne Travel': 'Pesca / Canne / Da viaggio',
    'Canne Trota Lago': 'Pesca / Canne / Trota lago',
    'Canne Trota Torrente': 'Pesca / Canne / Trota torrente',
    'Canne Vertical': 'Pesca / Canne / Eging',
    'Carrelli Per Panchetti': 'Pesca / Panieri / Carrelli e kit trasporto',
    'Completi': 'Pesca / Abbigliamento',
    'Dyneema': 'Pesca / Fili / Trecciati',
    'Elastici Roubasienne': 'Pesca / Accessori / Elastici e materiale per montaggio',
    'Esca Pronta': 'Pesca / Esche e pasture / Inneschi pronti',
    'Felpe, Camicie e Polo': 'Pesca / Abbigliamento',
    'Fionde': 'Pesca / Accessori / Fionde e ricambi',
    'Fluorocarbon': 'Pesca / Fili / Fluorocarbon',
    'Foderi Portacanne': 'Pesca / Borse e foderi / Portacanne',
    'Forbici e Pinze': 'Pesca / Accessori',   # misto: la seconda passata sceglie Pinze o Forbici dal nome
    'Galleggianti Cralusso': 'Pesca / Galleggianti / Accessori',
    'Galleggianti Inglesi': 'Pesca / Galleggianti / Inglese',
    'Galleggianti Non a Catalogo': 'Pesca / Galleggianti',
    'Galleggianti Pro Acqua Ferma': 'Pesca / Galleggianti / Acque interne',
    'Galleggianti Pro Acqua Lenta': 'Pesca / Galleggianti / Acque interne',
    'Galleggianti Pro Acqua Veloce': 'Pesca / Galleggianti / Acque interne',
    'Galleggianti Pro Mare': 'Pesca / Galleggianti / Mare',
    'Galleggianti Star Light': 'Pesca / Galleggianti / Acque interne',
    'Galleggianti Vari': 'Pesca / Galleggianti',
    'Galleggianti e Articoli Trota': 'Pesca / Galleggianti / Trota lago',
    'Giacche': 'Pesca / Abbigliamento',
    'Girelle': 'Pesca / Minuteria',
    'Gommoni e Accessori': 'Nautica / Gommoni e canotti',
    'Guadini': 'Pesca / Guadini, nasse e bilance',
    'Guanti, Cappelli e Cuffie': 'Pesca / Abbigliamento',
    'Ingredienti': 'Pesca / Esche e pasture',
    'Ingredienti Van Den Eynde': 'Pesca / Esche e pasture',
    'Integratori': 'Pesca / Esche e pasture / Pasture liquide',
    'Minuteria Non a Catalogo': 'Pesca / Minuteria',
    'Minuteria Varia': 'Pesca / Minuteria',
    'Moduli per Panchetti': 'Pesca / Panieri / Moduli',
    'Monofili Affondanti': 'Pesca / Fili',
    'Monofili Lenze e Terminali': 'Pesca / Fili',
    'Monofili Momoi': 'Pesca / Fili',
    'Monofili Mulinello': 'Pesca / Fili',
    'Monofili Non a Catalogo': 'Pesca / Fili',
    'Monofili Personalizzati': 'Pesca / Fili',
    'Moschettoni e Attacchi': 'Pesca / Minuteria',
    'Mulinelli Elettrici': 'Pesca / Mulinelli / Elettrici',
    'Mulinelli Frizione Anteriore': 'Pesca / Mulinelli',
    'Mulinelli Non a Catalogo': 'Pesca / Mulinelli',
    'Mulinelli Rotanti': 'Pesca / Mulinelli / Casting',
    'Nylon fluorocarbon dyneema': 'Pesca / Fili',
    'Occhiali': 'Pesca / Abbigliamento / Occhiali',
    'Ombrelloni': 'Pesca / Attrezzatura da campo / Ombrelloni',
    'Outdoor': 'Pesca / Accessori / Strumenti da costruzione',
    'Panieri': 'Pesca / Panieri',
    'Pantaloni e Salopette': 'Pesca / Abbigliamento / Pantaloni e salopette',
    'Pastura Acqua Dolce': 'Pesca / Esche e pasture / Sfarinati',
    'Pastura Acqua Salata': 'Pesca / Esche e pasture / Sfarinati',
    'Pasture Non a Catalogo': 'Pesca / Esche e pasture / Pellet',
    'Pasture Van Den Eynde': 'Pesca / Esche e pasture',
    'Pile': 'Pesca / Abbigliamento / Pile e softshell',
    'Porta Esche e Pasture': 'Pesca / Accessori / Porta esche',
    'Powerflex': 'Pesca / Fili / Cavetti in acciaio',
    'Reti e Varie': 'Pesca / Guadini, nasse e bilance',
    'Ricambi Canne': 'Pesca / Canne',
    'Ricambi Per Panchetti': 'Pesca / Panieri / Accessori',
    'Rings': 'Pesca / Minuteria',
    'Rulli e Supporti': 'Pesca / Reggicanne e supporti',
    'Sabiki': 'Pesca / Ami / Sabiki',
    'Shock Leaders': 'Pesca / Fili / Shock leader',
    'T-Shirt': 'Pesca / Abbigliamento / T-shirt',
    'Terminali Bolentino': 'Pesca / Minuteria / Terminali',
    'Terre Van Den Eynde': 'Pesca / Esche e pasture / Sfarinati',
    'Teste Piombate': 'Pesca / Ami / Jig head',
    'Vettini': 'Pesca / Canne / Vette',
}

# Lineaeffe: (testo nel nome, categoria sotto "Pesca / "), nell'ordine in cui valgono.
LINEAEFFE = [
    (r'ROD BANDS?|SALVA ?ANELLI|GUIDE PROTECTOR|AERATOR|OSSIGENATOR', 'Accessori / Accessori vari'),   # "Aeratore a pile"
    (r'FLY LINE|CODA DI TOPO', 'Fili / Code'),
    (r'\b\d\s*(\+\s*\d\s*)?B\.?\s?B\b', 'Mulinelli'),   # anche "VIGOR COMMANDO 1B.B."
    (r'\b(MM|CM)\.?\s*\d+([.,]\d+)?\b.*\bGR?\.?\s*\d.*\b(FLOAT|SINK|COL\.?|C\.?\s*\d{3}\b)', 'Esche artificiali / Hard baits'),
    (r'LAMPAD|TORCIA|HEADLAMP|FRONTALE', 'Accessori / Torce'),
    (r'KEEP ?NET|\bNASSA\b', 'Guadini, nasse e bilance / Nasse'),
    (r'\bD\.\s*0[,.]\d|\bMM\.\s*0[,.]\d|\bX\s*\d{2,4}\s*M(T)?\.?\s*D\.', 'Fili / Nylon'),
    (r'\bLURE\b|NED RIG|\bSHAD\b|\bGRUB\b', 'Esche artificiali / Soft baits'),
    (r'\b\d\s*AMI\b|BOLENTINO|\bPATERNOSTER|MONTATURA', 'Minuteria / Terminali'),
    (r'CARRETE|MOULINET|ROLLE\b', 'Mulinelli'),
    (r'BOGA', 'Accessori / Boga grip'),
    (r'TOTAN', 'Esche artificiali / Egi'),
    (r'GALLEG', 'Galleggianti'),
    (r'\bCIMA\b.*\b(VETRO|CARBON)|CIMINO|\bVETT', 'Canne / Vette'),
    (r'\bMUL\.|\bREEL\b|MULINELL|\bBOB\.?(?:ALU|GRAF)|\bFD\b.*\bBB\b|\bRD\b.*\bBB\b|\d\+\d\s*BB', 'Mulinelli'),
    (r'\bBOBINA\b|SPARE SPOOL', 'Mulinelli / Bobine'),
    (r'\bCANNA\b|\bCAN\.|\bROD\b(?!\s*(HOLDER|STAND|BAG|POD))|\bTELE\b', 'Canne'),
    (r'TOTANAR|\bTOT\.|SQUID|\bEGI\b|OCTOPUS|SEPPIA|CALAMAR', 'Esche artificiali / Egi'),
    (r'\bJIG\b|JIGGING|INCHIKU|TENYA|KABURA', 'Esche artificiali / Jigs'),
    (r'\bGALL\.|GALLEGG|\bFLOAT', 'Galleggianti'),
    (r'\bBOMBARD', 'Galleggianti / Bombarde'),
    (r'PIOMBO|\bLEAD\b|SINKER|PIOMBI', 'Piombi'),
    (r'PASTURATOR|FEEDER CAGE|METHOD', 'Piombi / Pasturatori'),
    (r'GIRELL|SWIVEL', 'Minuteria / Girelle'),
    (r'MOSCHETT|\bSNAP\b', 'Minuteria / Moschettoni'),
    (r'SPLIT RING|\bANELLINI\b', 'Minuteria / Split ring'),
    (r'PERLIN|\bBEADS?\b', 'Minuteria / Perline'),
    (r'\bSTOPPER', 'Minuteria / Stopper'),
    (r'MONTATURA|TERMINAL|\bRIG\b|SABIKI', 'Minuteria / Terminali'),
    (r'\bAMO\b|\bAMI\b|\bHOOKS?\b|ANCORETT|TREBLE', 'Ami'),
    (r'TRECCIAT|\bBRAID|\bPE\s*X?\d', 'Fili / Trecciati'),
    (r'FLUOROCARB|\bFC\b', 'Fili / Fluorocarbon'),
    (r'\bFILO\b|\bLINE\b|NYLON|MONOFIL|\bMT\.?\s*\d{2,4}\b.*\bD\.?\s*0', 'Fili / Nylon'),
    (r'GUADINO|LANDING NET|\bTESTA\b.*GUAD|\bTESTA\b', 'Guadini, nasse e bilance / Teste di guadino'),
    (r'\bNASSA\b|KEEP ?NET', 'Guadini, nasse e bilance / Nasse'),
    (r'\bMANICO\b|\bHANDLE\b', 'Guadini, nasse e bilance / Pali per guadino'),
    (r'VALIGETT|BAULETT|(?<!SEAT )\bBOX\b|SCATOL|CASSETT|\bBOOK|BOOKLET|PORTA ?AMI|PORTA ?ESCHE', 'Valigette e scatole'),
    (r'\bBORSA|\bBAG\b|ZAINO|BACKPACK|SACCA', 'Borse e foderi / Borse generiche'),
    (r'FODERO|ROD CASE|HOLDALL', 'Borse e foderi / Portacanne'),
    (r'TERMICO|FRIGO', 'Borse e foderi / Borse frigo'),
    (r'SECCHIO|BACINELL|BUCKET', 'Accessori / Accessori vari'),
    (r'REGGICANN|ROD HOLDER|PICCHETT|PUNTALE|ROD POD|TRIPOD', 'Reggicanne e supporti'),
    (r'AVVISATOR|CAMPANELL|BITE ALARM|SEGNALATOR|STARLIGHT|NIGHTLIGHT|LUCE CHIM|CHIMICA', 'Accessori / Avvisatori e segnalatori'),
    (r'LAMPAD|TORCIA|FRONTALE|HEADLAMP', 'Accessori / Torce'),
    (r'PINZA|PLIER', 'Accessori / Pinze'),
    (r'FORBIC|SCISSOR|CUTTER', 'Accessori / Forbici e tagliafilo'),
    (r'COLTELL|KNIFE', 'Accessori / Coltelli'),
    (r'SLAMATOR|DISGORGER', 'Accessori / Slamatori'),
    (r'BILANCIA|\bSCALE\b', 'Accessori / Bilance'),
    (r'FIONDA|CATAPULT', 'Accessori / Fionde e ricambi'),
    (r'ELASTIC|SILICON TUBE|TUBO SILICON|GUAINA', 'Accessori / Elastici e materiale per montaggio'),
    (r'ISEI|\bAKI\b|SHIRO|TROUT\s+GR\.|SPOON', 'Esche artificiali / Wire baits'),
    (r'\b(MM|CM)\.?\s*\d+([.,]\d+)?\b.*\b(GR?)\.?\s*\d.*\b(COL\.?|C\.?\s*\d{3}\b)', 'Esche artificiali / Hard baits'),
    (r'\bD\.\s*0[,.]\d|\bMM\.\s*0[,.]\d', 'Fili / Nylon'),
    (r'FEEDER', 'Piombi / Pasturatori'),
    (r'STARL', 'Accessori / Avvisatori e segnalatori'),
    (r'FALCETTO|SICKLE', 'Esche artificiali / Soft baits'),
    (r'\bMAIS\b|PASTURA|BOILIE|PELLET|ATTRATT|AROMA|COLLA', 'Esche e pasture'),
    (r'GRANCHI|SHAD|\bWORM|VERME|GRUB|CREATURE|SOFT', 'Esche artificiali / Soft baits'),
    (r'MINNOW|CRANK|POPPER|STICKBAIT|PENCIL|\bLURE', 'Esche artificiali / Hard baits'),
    (r'CUCCHIAIN|ONDULANT|SPOON|SPINNER|ROTANT', 'Esche artificiali / Wire baits'),
    (r'GIACCA|GIUBB|PANTALON|SALOPETTE|FELPA|T-SHIRT|MAGLIA|BERRETT|CAPPELL|CAP\b|GUANT|CALZE|(?<!A )\bPILE\b', 'Abbigliamento'),
    (r'STIVAL|WADER', 'Abbigliamento / Stivali e waders'),
    (r'SEDIA|CHAIR|LETTINO|BEDCHAIR', 'Attrezzatura da campo / Sedie'),
    (r'OMBRELL|UMBRELLA|TENDA|BROLLY', 'Attrezzatura da campo / Ombrelloni'),
    (r'PANIERE|PEDANA|\bSEAT', 'Panieri'),
    (r'ANELLO|\bANELLI\b|RING GUIDE|APICAL', 'Canne / Vette'),
]

# C4 / H.Dessault: nome (vince) e categoria del listino ("C4 FREEDIVING / Mute") → sottocategoria.
C4_NAME = [
    (r'WATER ?RAIL|PROFILO CONSTANT', 'Fucili, aste e ricambi'),
    (r'\bBOA\b|\bBOE\b|PEDAGNO|PLANCETT|SAGOL', 'Boe e accessori'),
    (r'BORSA|BORSE|ZAINO|SACCA|EXTREME \d|BUCKET|\bBAG\b', 'Borse'),
    (r'MUTA|SOTTOMUTA|GIACCA|PANTALON', 'Mute'),
    (r'CALZAR|GUANT|CAPPUCC|CAPPELL|SCALDACOLLO|NEOPRENE', 'Calzari, guanti e cappucci'),
    (r'MONOPINNA|PINNE|PINNA', 'Pinne'), (r'\bPALA\b|\bPALE\b', 'Pale'), (r'SCARPETT', 'Scarpette'),
    (r'MASCHER|M[ÁA]SCARA|LENTI|ANTIVAHO|ANTIFOG', 'Maschere'), (r'SNORKEL|BOCCAGLI|AERATORE', 'Snorkel'),
    (r'PIOMB|ZAVORR|CINTUR|SCHIENALIN|COLLARE|SEGMENT|DYNO', 'Zavorre e cinture'),
    (r'FUCILE|\bASTA\b|\bASTE\b|ELASTIC|GREYBULL|ORANGEBULL|MULINELLO|SPETTON|ARBALETE', 'Fucili, aste e ricambi'),
    (r'COLTELL|NAIFU|RONIN', 'Coltelli'), (r'TORC', 'Torce'), (r'COMPUTER', 'Computer'),
]
C4_SUPPLIER = [
    (r'ACCESSORI MUTE|/\s*MUTE?\s*$', 'Mute'), (r'neoprene|GUANTI|ABBIGLIAMENTO|CALZAR', 'Calzari, guanti e cappucci'),
    (r'/\s*Pinne|RICAMBI PINNE|Ricambi per pinne', 'Pinne'), (r'/\s*Pale', 'Pale'), (r'scarpett', 'Scarpette'),
    (r'MASCHER', 'Maschere'), (r'Boccagli|SNORKEL', 'Snorkel'), (r'Piombi|Cinture|SCHIENALIN', 'Zavorre e cinture'),
    (r'Fucili|/\s*ASTE|ELASTICI|MULINELLI', 'Fucili, aste e ricambi'), (r'BOE', 'Boe e accessori'),
    (r'Coltell', 'Coltelli'), (r'Torcia', 'Torce'), (r'COMPUTER', 'Computer'), (r'BORSE', 'Borse'),
    (r'Accessori|DETERGENTI', 'Accessori'),
]
C4_CODES = r'^C4C-'
# Gruppi Tubertini "vari": deboli, vince qualsiasi altra regola (Salvaguadino, Bait Box Offshore).
TUBERTINI_WEAK = {'Accessori Vari', 'Borse Varie'}
# Trabucco 010/VARI e 010/MATCH sono misti (forbici, pinze, lampade, fish finder, perline…); renderli deboli sposta
# ~80 prodotti con risultati misti (da rivedere a parte). Per pinze, forbici e coltelli vince il nome (2026-12-06).
TRABUCCO_NAME = [
    (r'PLIER|PINZA', 'Pesca / Accessori / Pinze', r'HOLDER|PORTA'),
    (r'FORBIC|SCISSOR|CUTTER', 'Pesca / Accessori / Forbici e tagliafilo', None),
    (r'COLTELL|KNIFE', 'Pesca / Accessori / Coltelli', None),
]
# Nome prima del gruppo del listino (priorità 9): "Trabucco Mulinello Sonic" sta in "Artificiali Seika Acqua Dolce".
# "Mulinello" come seconda o terza parola; non bobine, ricambi, borse, fili "… MULINELLO".
TUBERTINI_NAME = [
    # All'inizio di ciascun nome: le regole leggono "nome italiano | nome inglese" ("Trabucco SONIC | Trabucco
    # Mulinello Sonic" in produzione).
    (r'(?:^|\|\s*)(?:[^\s|]+\s+){0,2}(?:-\s+)?Mulinello\b', 'Pesca / Mulinelli', r'bobin|ripara|\bpart\b|borsa'),
]


# ----------------------------------------------------------------------
# Pure Fishing (2026-12-03): categorie del listino che le regole predefinite non coprono, e nomi per i prodotti
# arrivati da Amazon senza categoria del fornitore (nomi anche in spagnolo: "Carrete", "Señuelo").
PURE_CODES = r'^(PFS|SAV|PRF|SVS|PMC)-'
# Deboli quelle sul ramo padre: nella seconda passata vincono le regole del ramo (guadino/nassa/manico, stivale/wader).
PURE_SUPPLIER_WEAK = {'Footwear / Shoes', 'Terminal Tackle / Kits', 'Nets / Net Accessories'}
PURE_SUPPLIER = {
    'Footwear / Shoes': 'Pesca / Abbigliamento / Stivali e waders',
    'Terminal Tackle / Kits': 'Pesca / Minuteria',
    'Nets / Net Accessories': 'Pesca / Guadini, nasse e bilance',
    'Gear Storage / Storage Trunks': 'Pesca / Valigette e scatole / Valigette',
    'Reels / Spare Parts': 'Pesca / Mulinelli / Bobine',
}
TODO = 'Altro / Da classificare'   # "si applica a": i prodotti lì o senza categoria
# Materiale per il negozio (rastrelliere, espositori, kit rebrand): mai prodotti da pesca.
PURE_MERCH = r'rod rack|rebrand|display|\bstand\b|wallbay|paper bag'
# In ordine: vince la prima (priorità 50 + posizione).
PURE_NAME = [
    (r'sunglass|occhiali|gafas', 'Pesca / Abbigliamento / Occhiali'),
    (r'jacket|chaqueta|giacca|coverall|thermo ?suit|thermal', 'Pesca / Abbigliamento'),
    # Esche prima dei mulinelli: i nomi inglesi di Amazon sbagliano ("Crappie Nibble" = "Carrete Unisex").
    (r'señuelo|swimbait|\bshad\b|paddletail|pulsetail|squid|needlefish|pencil|rattlin|spoon|artificiale|atificiale|'
     r'\bdex\b|power hog|line thru|cannibal|perch pro kit|\blrf\b', 'Pesca / Esche artificiali'),
    (r'powerbait|gulp|trout bait|esca di trota|pasta trota|nibble', 'Pesca / Esche e pasture / Inneschi pronti'),
    (r'\bspool\b|bobina(?! fissa)', 'Pesca / Mulinelli / Bobine'),
    (r'mulinell|carrete|\breels?\b|\d\s*\+\s*\d\s*bb\b', 'Pesca / Mulinelli'),
    (r'steelon|leader wire', 'Pesca / Minuteria / Terminali'),
    (r'braid|trecciat|fluoro|monofil|\blenza\b|sedal|\bline\b(?! thru)', 'Pesca / Fili'),
    (r'cooler|frigo', 'Pesca / Borse e foderi / Borse frigo'),
    (r'rig wallet', 'Pesca / Valigette e scatole / Porta terminali'),
    (r'tackle|herramientas|stowaway|waterproof case|\btrunk\b', 'Pesca / Valigette e scatole'),
    (r'\bbag\b|borsa|bolsa|softsider', 'Pesca / Borse e foderi'),
    (r'cuchillo|coltell|knife', 'Pesca / Accessori / Coltelli'),
    (r'side cutter|taglierin|scissor|tijeras', 'Pesca / Accessori / Forbici e tagliafilo'),
    (r'drogue|ancora galleggiante', 'Pesca / Accessori / Accessori traina e barca'),
    (r'indicator|segnalator', 'Pesca / Accessori / Avvisatori e segnalatori'),
]


# Materiale per il negozio (2026-12-03, categoria chiesta dall'utente, non pubblicata sul sito): espositori,
# display, striscioni, cataloghi, rastrelliere da negozio. Le rastrelliere per i clienti ("Fishing Storage / Rod
# Racks") restano in Portacanne.
EXPO = 'Altro / Materiale espositivo'
EXPO_SUPPLIER = [
    (r'^\s*010/ESP\s*$', r'^TRA-'),
    (r'^\s*ESPOSITORI E MATERIALE PUBBL\.?\s*$', r'^TUB-'),
    (r'^\s*Other / Merchandising\s*$', PURE_CODES),
]

# Nomi dei prodotti ancora senza categoria (2026-12-04), di qualsiasi fornitore: le abbreviazioni dei listini
# Lineaeffe e Trabucco (GIR., PIOM., GUAD., SCAT., S.J.…) e i nomi presi da Amazon, anche in spagnolo e francese.
# Solo per "Altro / Da classificare" o senza categoria; priorità 120+ in ordine, dopo le regole dei listini. Le
# regole sui rami (Ami, Piombi, Mulinelli…) scelgono poi la sottocategoria. Dal più specifico al più generico:
# prima il materiale espositivo, i prodotti non da pesca, le esche, gli accessori; canne e fili per ultimi.
_EG = 'Esche artificiali / '
_MN = 'Minuteria / '
_AC = 'Accessori / '
_PB = 'Piombi / '
_EP = 'Esche e pasture'
TODO_NAME = [
    (r'WALL DISPLAY|ACCESSORIES DISPLAY', EXPO),
    # Fuori dalla pesca
    (r'RICETRASMETTITORE|\bVHF\b', 'Nautica / Elettronica'),
    (r'GRASA|VASELINA', 'Nautica / Altro'),
    (r'INFLATABLE BOAT', 'Nautica / Gommoni e canotti'),
    (r'CUCHILLO SUBMARINO', SUB + 'Coltelli'),
    (r'M[AÁ]SCARA DE BUCEO', SUB + 'Maschere'),
    (r'PINNE DA SUBACQ', SUB + 'Pinne'),
    (r'COMPUTER SUBACQ', SUB + 'Computer'),
    (r'WEIGHT VEST|CHALECO PARA PLOMOS', SUB + 'Zavorre e cinture'),
    (r'ARBALET|FUCILE SUB|PESCA SUBACQ', SUB + 'Fucili, aste e ricambi'),
    (r'BRACCIOLI(?!.*(FLUORO|TERMINAL|\bAMI\b|\d\s*MM))|FLOTADOR|SALVAGENT|GONFIABIL|BABY FLOAT|NATACI[OÓ]N|TOPPE DI RIPARAZIONE', 'Mare e spiaggia / Gonfiabili e salvagenti'),
    (r'PISCIN', 'Mare e spiaggia'),
    (r'RACCHETTON|RAQUETAS|PALAS DE P[AÁ]DEL|FRISBEE|PALLONE|BEACH SOCCER|BAL[OÓ]N|CARTE DA GIOCO|PLEIN AIR|AIRE LIBRE',
     'Mare e spiaggia / Giochi'),
    (r'STUOIA DA SPIAGGIA|FERMA ?ASCIUGAMAN|MOLLETT', 'Mare e spiaggia / Teli e asciugamani'),
    (r'PARAGUAS', 'Mare e spiaggia / Ombrelloni'),
    (r'STENDIBIANCHERIA|TANICA', 'Campeggio e outdoor'),
    # Abbigliamento
    (r'OCCHIALI|SUN ?GLASSES|POLARIZ', P + 'Abbigliamento / Occhiali'),
    (r'GORRA|\bCAP\b(?!S)', P + 'Abbigliamento / Cappelli'),
    (r'GLOVES|FINGER PROTECTION', P + 'Abbigliamento / Guanti'),
    (r'CARDIGAN|HEADSCARF|FISHING VEST', P + 'Abbigliamento'),
    (r'THERMIC BOOTS|STIV\.|STIVAL|WADER', P + 'Abbigliamento / Stivali e waders'),
    # Elettronica e luci
    (r'AERATOR|OSSIGENATOR|AIR PUMP', P + _AC + 'Accessori vari'),   # "Aeratore a pile"
    (r'BATTERIA AA', P + _AC + 'Accessori vari'),
    (r'\bLAMP\b|L[AÁ]MPARA|FLASH ?LIGHT|CAPS LIGHT|TORCIA|(LUCE|LAMPADA|LED)\s+FRONTALE|^FRONTALE', P + _AC + 'Torce'),
    (r'FISH ?FINDER|BAIT BOAT|BATTERY|CHARGER|REMOTE CONTROL', 'Nautica / Elettronica'),
    (r'STARLIGHT|SUN LIGHT|LUCE CHIM|CAMPAN|CAMP\.(DOPPIO|SINGOLO)|\bBELL\b|STRIKE ALERT', P + _AC + 'Avvisatori e segnalatori'),
    # Contenitori
    (r'RIG (ORGANI|BILLETERA|BOX|WALLET)|SINGLE RIG|STINGER STOCKER|BUSTA O\.P\.P', P + 'Valigette e scatole / Porta terminali'),
    (r'PORTA ARTIFICIALI', P + 'Valigette e scatole / Porta artificiali'),
    (r'SEAT ?BOX', P + 'Panieri'),
    (r'COOLER|FRIGO', P + 'Borse e foderi / Borse frigo'),
    (r'COVER FOR .*RODS|ROD COVER', P + 'Borse e foderi / Portacanne'),
    (r'\bBAG\b|BOLSA|BORSA', P + 'Borse e foderi'),
    # Esche artificiali (prima di ami e piombi: "Egi Hook", "Squid Jig 3.5 18g")
    (r'SQUID MINNOW', P + _EG + 'Hard baits'),
    (r'TOTANAR|\bEGI|EGINNO|JIBIONERA|SQUID|CALAMAR|TURLUTTE|SEPIA|SEPPIA|OCTOPUS|OCTO CATCHER|POLPER|\bPOLPO\b|KANJAC|'
     r'GLAVOC|\bGIRA\b|TETERA|PRINCESS|\bS\.\s?J\.', P + _EG + 'Egi'),
    (r'CURL TAIL|STR\.TAIL|POWER TAIL|BLACK MINNOW|\bSHAD\b|\bGRUB\b|RUBBER CRAB|H\.CATCH T\.|HIPER CATCH|\bUNAGI\b|'
     r'\bKUGI\b|SUPER JILL', P + _EG + 'Soft baits'),
    (r'\b(CHIKA|KIMI|UMI)\s+(COL|CM)', P + _EG + 'Jigs'),
    (r'CUCCH|ONDUL|SPOON|\bTOBY\b|FLASH BLADE', P + _EG + 'Wire baits'),
    (r'MINN|JERK|SEÑUELO|LEURRE|\bLURE|STICKBAIT|POPPER|PENCIL|TOPWAT|SUSPENDING|SLOW SINK|SL\.SINK|FLOATING|CRANK|'
     r'MINI TROLL|CL\.\d+\s*CM\d+\s*G\d|NOM\.GINGA|ALIVE MIN', P + _EG + 'Hard baits'),
    # Terminali e minuteria
    (r'SABIKI|MONTAT(?!URE)|PATERNOSTER|TROLLING RIGS', P + _MN + 'Terminali'),
    (r'\d+\s*AMI LEG|SNELLED', P + 'Ami / Ami legati'),
    (r'SLAMAT|DISGORG|APRIBOCCA|REMOVEDOR DE GANCHO', P + _AC + 'Slamatori'),
    (r'ANZUELOS CON PILAS|NEEDLE|\bAGO\b|AGOXBOIL|HAIR TYER|LOOP TIER|STRIPPER|SPLICING|BOBBIN|\bDRILL\b|'
     r'INFILAVERMI|KNOT|VERNICE|PINTURA|EPOSSID|THE GLUE', P + _AC + 'Strumenti da costruzione'),
    (r'INFILA BOMBARDE|ANTENNE', P + 'Galleggianti / Accessori'),
    (r'ANCORET|TREBLE', P + 'Ami / Ancorette'),
    (r'\bAMI\b|\bAMO\b|ANZUELO|HOOK|HAMECON|BAITHOLDER|KAPTURA|ABERDEEN|\bGANCI', P + 'Ami'),   # \b: non "sgancio"
    (r'CAV\.ACC|\b7X7\b|TITANIUM|WIRE|\bW\.L\.|W\.LEADER|W\.LDR|CARBON CTD', P + 'Fili / Cavetti in acciaio'),
    (r'PIOM.*PLASTIF', P + _PB + 'Plastificati'),
    (r'GIR\.|GIREL|SWIVEL|(ROLLING|ROLL\.|HELI|SHOCK|UNI-LINK|MK2) SW', P + _MN + 'Girelle'),
    (r'SAFETY CLIP|BOLT CLIP|CROSS CLIP|SPEED LOCK|SPRING LOCK|COMPRA LOCK|KWIK CHANGE|QUICK CHANGE|ANGLE LOCK|'
     r'ADJUSTABLE CONNECTOR|QUICK LOCK', P + _MN + 'Attacchi'),
    (r'MOSCH|\bSNAP\b|QUICK LINK|POWER CLIP|SPEEDY|ENGANCHE', P + _MN + 'Moschettoni'),
    (r'ANELLINE SILICONE|ANELLINE\+TUBINI', P + _MN + 'Componenti per il montaggio'),
    (r'SPLIT RING|ANELLINE', P + _MN + 'Split ring'),
    (r'SOLID RINGS?|OVAL RING|ROUND RING|RUN RINGS', P + _MN + 'Solid ring'),
    (r'PAST\. ANTI TANG', P + _PB + 'Pasturatori'),
    (r'ANTI ?TANG', P + _MN + 'Anti-tangle'),
    (r'CRIMP|TUBINI', P + _MN + 'Crimps'),
    (r'PERLIN|MICROSFERE|\bBEADS?\b|RUBBER CONES', P + _MN + 'Perline'),
    (r'STOPPER|\bSTOPS?\b|RING STOP|BAIT STOP|STOP SET', P + _MN + 'Stopper'),
    (r'SLEEVE|SILICON|SILIC\.|SHRINK|ELAST|\bPVA\b|P\.V\.A|RICARICA RETE|BAIT BANDS|\bTUBE\b', P + _AC + 'Elastici e materiale per montaggio'),
    (r'BOOMS?\b|BRACCIOLO|TRAVE|CROSS ARM|TIP CONNECTOR|MAGGOT CLIP|MEAT LINK|BAIT DISCS|PIUMA .*MONTATURE|TINSEL|'
     r'METAL SLICES|PALL\.POLIST|FOAM|SCORRIFILO|CONIC GUMME', P + _MN + 'Componenti per il montaggio'),
    # Fionde prima di piombi e pasture ("Fionda ... per pastura")
    (r'FIONDA|CATAPULT|BAITPULT|THROWING STICK|THROW BOILES', P + _AC + 'Fionde e ricambi'),
    # Piombi e pasturatori
    (r'SPLIT SHOT|\bSTYL\b', P + _PB + 'Pallini spaccati'),
    (r'TORPILL', P + _PB + 'Torpille e sfere'),
    (r'SONDA', P + _PB + 'Sonde'),
    (r'CHEBURASK', P + _PB + 'Cheburashka'),
    (r'AFFONDATORE', P + _PB + 'Per affondatore'),
    (r'GALLEGGIANTE PASTURATORE|PASTURATORE GALLEGG|FLOATING FEEDER', P + 'Galleggianti / Galleggianti pasturatori'),
    (r'PASTUR\.|PASTURATOR|PAST\.\s*\'|\bSPOD\b', P + _PB + 'Pasturatori'),
    (r'PIOMB|PIOM\.|\bLEAD\b|SURF BOMB|TUNA BOMB|POP-UP WGH', P + 'Piombi'),
    # Esche e pasture
    (r'GROUNDB|PASTURA|PAST\.\s*(CARPA|CAVEDANO|MARE)|SUPR\.G\.BAIT', P + _EP + ' / Sfarinati'),
    (r'\bCORN\b', P + _EP + ' / Mais'),
    (r'TIGER NUT|\bSEED\b|FORMAGGIO|MAGIC GUM|DISIDRATANTE|\bPASTA\b|\bOMURA\b|EFFERVESCENT|POP UP|FIESTA', P + _EP),
    # Galleggianti
    (r'VETRINO|SUPER BOMB|BOMBARD', P + 'Galleggianti / Bombarde'),
    (r'\bGALL?\.|GALLEGG|WATER BALL', P + 'Galleggianti'),
    # Accessori
    (r'BILANCELL', P + 'Guadini, nasse e bilance'),
    (r'CINTURA PORTACAN', P + 'Borse e foderi / Portacanne'),
    (r'TIRANOD', P + _AC + 'Strumenti da costruzione'),
    (r'TELESFERIC|TELEFERIC', P + _AC + 'Accessori surfcasting'),
    (r'CALIBR', P + _AC + 'Accessori vari'),
    (r'AVVOLG|ROUND WINDER', P + _AC + 'Avvolgilenza'),
    (r'PINZ|ALICATES|PLIER|FORCEPS', P + _AC + 'Pinze'),
    (r'TIJERAS|SCISSOR|FORBIC|CUTTER|TAGLIAFIL|NIPPER', P + _AC + 'Forbici e tagliafilo'),
    (r'COLTELL|KNIFE|CUCHILLO', P + _AC + 'Coltelli'),
    (r'RAFFIO|AEROPLANINO|FISH SKI|DIVERGENTE|CONTAMETRI', P + _AC + 'Accessori traina e barca'),
    (r'OSSIGENATORE|SECCHI|FIOCINA|TOWEL|TOALLA|SPRAY|VELCRO|PROTECTOR|SALVAPUNTE|BAIT CRUSHER|DIP CONTAINER|MARKER',
     P + _AC + 'Accessori vari'),
    (r'\bNET\b|\bGUAD|LAND\.NET|NASS[AE]|\bNASA\b|CRAB CAGE|CRAB CATCHER', P + 'Guadini, nasse e bilance'),
    (r'BELLY BOAT', P + 'Belly boat'),
    (r'BANK STICK|ROD STAND|ROD POD|HIGH POD|TREPPIEDI|TRIPOD|REGG\.|U REST|BUTT GRIP|SPIKE|PORTACANNE A V|POLE ARM',
     P + 'Reggicanne e supporti'),
    (r'PANCHETTO', P + 'Panieri'),
    (r'FOLDING STOOL', P + 'Attrezzatura da campo / Sedie'),
    (r'CARRELLO|TROLLEY', P + 'Attrezzatura da campo'),
    (r'SCAT\.|SCA\.X|\bSCX|SCATOL|\bPOLY \d|\bBOX\b|TACKLE SYSTEM|\bCAJA\b|GIBERNETTA', P + 'Valigette e scatole'),
    # Mulinelli, canne, fili
    (r'CARRETE|MOULINET|\bREEL\b|MULINELL|\d\s*(\+\s*\d\s*)?B\.?\s?B\b', P + 'Mulinelli'),   # anche "1B.B."
    (r'TOP GUIDE|LEG GUIDE|GUIDAFILO|\bCIMA\b|II PZ\.CARBONIO|AN\.SCORREV', P + 'Canne / Vette'),
    (r'\bCANNA\b|\bLB\.?\s*\d|\d\s*SECT\b|SURFCAST|BEACH CASTER|\bACTION\b|FUJI|QUIVER TIP|POWER GAME|SPECIAL TEAM|'
     r'TELECARP|SPECIMEN|STALKER|PRO CAST|\bSHINEN\b|\bRONIN\b|\bVIGOR\b|\bFF (BLACK ACE|GT SPINNING|GUARDIANA|'
     r'LEVANTERA|SEA EMPEROR|SPARTAN|TALIS)', P + 'Canne'),
    (r'SHOCK LEADER|CONIC|FX-SHOCK', P + 'Fili / Shock leader'),
    (r'BRAID|TRENZ|SPECTRA|\bGFS\s*\dX|\b\dX\b.*SP\.X', P + 'Fili / Trecciati'),
    (r'\bMT\.?\s*\d{2,4}\b|NYLON|MONOFIL|HIKARU|\bTAKE\b|\bNOBU\b|DACRON|\bTOP (GREEN|YELLOW)|GREY STAR|CAMOU CARP|'
     r'AKASHI|SPEC\.CASTING', P + 'Fili / Nylon'),
    (r'LEADCORE|HI-GRAVITY|READY-CORE', P + 'Fili'),
]


def rules():
    """Regole dei listini, come category_rules_default.rules() più "solo codici"."""
    out = []
    for code, target in TRABUCCO.items():
        out.append((10, 'supplier', rf'^\s*{re.escape(code)}\s*$', [], P + target, False, None, r'^TRA-'))
    for group, target in TUBERTINI.items():
        out.append((10, 'supplier', rf'^\s*{re.escape(group)}\s*$', [], target, group in TUBERTINI_WEAK, None, r'^TUB-'))
    for pattern, target, exclude in TUBERTINI_NAME:
        out.append((9, 'name', pattern, [], target, False, exclude, r'^TUB-'))
    for pattern, target, exclude in TRABUCCO_NAME:
        out.append((9, 'name', pattern, [], target, False, exclude, r'^TRA-'))
    for group, target in PURE_SUPPLIER.items():
        out.append((10, 'supplier', rf'^\s*{re.escape(group)}\s*$', [], target, group in PURE_SUPPLIER_WEAK, None, PURE_CODES))
    for pattern, codes in EXPO_SUPPLIER:
        out.append((10, 'supplier', pattern, [], EXPO, False, None, codes))
    # Senza categoria fornitore utile ("Prologic Rod Rack 12 plus 12" è "Other / Other"): dal nome.
    out.append((49, 'name', PURE_MERCH, [TODO], EXPO, False, None, PURE_CODES))
    for i, (pattern, target) in enumerate(PURE_NAME):
        out.append((50 + i, 'name', pattern, [TODO], target, False, PURE_MERCH, PURE_CODES))
    for i, (pattern, target) in enumerate(LINEAEFFE):
        # Anche Trabucco (2026-12-03): codici misti come 020/110, 019/KK-100 non dicono il tipo, il nome sì; con un
        # codice utile vince la regola del codice (priorità 10).
        out.append((40 + i, 'name', pattern, [], P + target, False, None, r'^(LNF|TRA)-'))
    for i, (pattern, target) in enumerate(C4_NAME):
        out.append((5, 'name', pattern, [], SUB + target, False, None, C4_CODES))
    for pattern, target in C4_SUPPLIER:
        out.append((8, 'supplier', pattern, [], SUB + target, False, None, C4_CODES))
    out.append((90, 'name', r'.', [], SUB + 'Accessori', True, None, C4_CODES))
    for i, (pattern, target) in enumerate(TODO_NAME):
        out.append((120 + i, 'name', pattern, [TODO], target, False, None, None))
    return out
