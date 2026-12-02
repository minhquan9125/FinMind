"""Background price collection is limited to the ten project companies."""
BACKGROUND_SYMBOLS=tuple('BID CTG MBB TCB VCB FPT CMG ELC ICT ITD'.split())
UNIVERSE_SOURCE='project-company-scope'
UNIVERSE_OBSERVED_AT='2026-12-01'

def resolve_background(rows):
    mapping={}
    for row in rows:
        symbol=row['symbol']
        if symbol not in BACKGROUND_SYMBOLS:continue
        if symbol in mapping or row['exchange']!='HOSE':
            raise ValueError('Ambiguous background company mapping')
        mapping[symbol]=row['exchange']
    return mapping,sorted(set(BACKGROUND_SYMBOLS)-mapping.keys())
