"""Genera i18n/{en,pt,fr}.js desde tools/i18n/textos.json.

Uso (desde la raíz del repo):  python3 tools/i18n/generar.py
textos.json: {"texto en español": ["inglés", "portugués", "francés"] | null}
  - null = se deja sin traducir a propósito (nombres propios, código).
  - Un texto con \u0000 es un patrón: cada \u0000 es una parte variable y en la traducción
    se escribe {1}, {2}… en el orden que corresponda. La traducción puede omitir una parte
    (p. ej. la "s" del plural), pero no inventar otras.
"""
import json, re, pathlib

AQUI = pathlib.Path(__file__).parent
REPO = AQUI.parent.parent
LANGS = ['en', 'pt', 'fr']
DATES = {
    'en': dict(dias=['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'], diasC=['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'],
               meses=['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'],
               mesesC=['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'],
               fLong='{w}, {m} {d}, {y}', fMed='{m} {d}, {y}', fDM='{m} {d}', fMY='{m} {y}', fShort='{w}{d} {m}{y}'),
    'pt': dict(dias=['domingo', 'segunda-feira', 'terça-feira', 'quarta-feira', 'quinta-feira', 'sexta-feira', 'sábado'], diasC=['dom', 'seg', 'ter', 'qua', 'qui', 'sex', 'sáb'],
               meses=['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro'],
               mesesC=['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez'],
               fLong='{w}, {d} de {m} de {y}', fMed='{d} de {m} de {y}', fDM='{d} de {m}', fMY='{m} de {y}', fShort='{w}{d} {m}{y}'),
    'fr': dict(dias=['dimanche', 'lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi'], diasC=['dim', 'lun', 'mar', 'mer', 'jeu', 'ven', 'sam'],
               meses=['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre'],
               mesesC=['janv', 'févr', 'mars', 'avr', 'mai', 'juin', 'juil', 'août', 'sept', 'oct', 'nov', 'déc'],
               fLong='{w} {d} {m} {y}', fMed='{d} {m} {y}', fDM='{d} {m}', fMY='{m} {y}', fShort='{w}{d} {m}{y}'),
}
textos = json.load(open(AQUI / 'textos.json'))
out = {l: {'x': {}, 'p': []} for l in LANGS}
probs = []
for key, tt in textos.items():
    if tt is None:
        continue
    if len(tt) != 3:
        probs.append(f'{key!r}: deben ser 3 traducciones'); continue
    nph = key.count('\x00')
    for l, t in zip(LANGS, tt):
        got = set(int(x) for x in re.findall(r'\{(\d+)\}', t))
        if not got <= set(range(1, nph + 1)):
            probs.append(f'{key!r} {l}: usa {sorted(got)} y el original tiene {nph} partes variables'); continue
        if nph:
            out[l]['p'].append([key, t])
        elif t and t != key:
            out[l]['x'][key] = t
if probs:
    for p in probs: print('PROBLEMA', p)
    raise SystemExit(1)
(REPO / 'i18n').mkdir(exist_ok=True)
for l in LANGS:
    d = {'lang': l, 'x': out[l]['x'], 'p': out[l]['p'], 'd': DATES[l]}
    (REPO / 'i18n' / f'{l}.js').write_text('// My Club · textos en ' + l + ' (generado por tools/i18n/generar.py; no editar a mano).\nwindow.MC_I18N = ' + json.dumps(d, ensure_ascii=False, separators=(',', ':')) + ';\n')
print({l: (len(out[l]['x']), len(out[l]['p'])) for l in LANGS})
