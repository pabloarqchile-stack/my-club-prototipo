"""Extrae los textos visibles en español de index.html (y de las migraciones SQL).

Cada literal de JS se convierte en un "esqueleto": ${...} pasa a ser \x00.
Se corta por etiquetas HTML y se guardan los trozos con letras.
Los trozos con \x00 son patrones (se traducen con {0}, {1}...).
"""
import json, re, sys, pathlib

REPO = pathlib.Path(sys.argv[1])
OUT = pathlib.Path(sys.argv[2])
src = (REPO / 'index.html').read_text()
a = src.index('<script>\n', src.index('config.js')) + 9
b = src.rindex('</script>')
js = src[a:b]
# Datos de ejemplo del modo demo: contenido, no interfaz.
_i, _j = js.index('function seed() {'), js.index('// --- Cuentas, ID correlativo')
js = js[:_i] + js[_j:]
js = re.sub(r'const CV_SEED = .*\n', '', js)
# Funciones que devuelven HTML: sus ${} cortan el texto como una etiqueta.
HTMLF = set(re.findall(r'(?:const|function)\s+(\w+)\s*=?\s*(?:\([^)]*\)|\w+)?\s*(?:=>)?\s*\{?[^\n]{0,80}?`\s*<', js))
HTMLF |= set(re.findall(r'function\s+(\w+)\s*\([^)]*\)\s*\{[^\n]*?return\s*`\s*<', js))
HTMLF = {n for n in HTMLF if len(n) > 2} | {'goBtn', 'avatar', 'photoView', 'qr', 'esc'} - {'esc'}
html_static = src[:a]



def read_template(s, i):
    """s[i] == '`'. Returns (skeleton, nested_exprs, end_index)."""
    i += 1
    out, exprs = [], []
    while i < len(s):
        c = s[i]
        if c == '\\':
            out.append(s[i:i + 2]); i += 2; continue
        if c == '`':
            return ''.join(out), exprs, i + 1
        if c == '$' and s[i + 1:i + 2] == '{':
            j, depth = i + 2, 1
            while depth:
                ch = s[j]
                if ch in '\'"':
                    j = read_quoted(s, j)[1]; continue
                if ch == '`':
                    j = read_template(s, j)[2]; continue
                if ch == '{': depth += 1
                elif ch == '}': depth -= 1
                j += 1
            e = s[i + 2:j - 1]
            exprs.append(e)
            htmly = '<' in e or re.search(r'\b(' + '|'.join(sorted(HTMLF)) + r')\(', e) if HTMLF else False
            out.append('<x>' if htmly else '\x00'); i = j; continue
        out.append(c); i += 1
    raise ValueError('template sin cerrar')


def read_quoted(s, i):
    q = s[i]; j = i + 1; out = []
    while s[j] != q:
        if s[j] == '\\':
            out.append(s[j:j + 2]); j += 2; continue
        if s[j] == '\n':
            return None, j
        out.append(s[j]); j += 1
    return ''.join(out), j + 1


def literals(s):
    """Yield every string literal skeleton (recursing into template expressions)."""
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if c == '/' and s[i + 1:i + 2] == '/':
            i = s.find('\n', i); i = n if i < 0 else i; continue
        if c == '/' and s[i + 1:i + 2] == '*':
            i = s.find('*/', i) + 2; continue
        if c == '/':
            # regex literal? previous significant char
            k = i - 1
            while k >= 0 and s[k] in ' \t': k -= 1
            if k < 0 or s[k] in '(,=:[!&|?{};+-*%<>~^\n' or s[k - 5:k + 1].endswith('return'):
                j = i + 1; cls = False
                while j < n:
                    if s[j] == '\\': j += 2; continue
                    if s[j] == '[': cls = True
                    elif s[j] == ']': cls = False
                    elif s[j] == '/' and not cls: break
                    elif s[j] == '\n': break
                    j += 1
                i = j + 1; continue
        if c in '\'"':
            v, j = read_quoted(s, i)
            if v is not None: yield v
            i = j; continue
        if c == '`':
            sk, exprs, j = read_template(s, i)
            yield sk
            for e in exprs:
                yield from literals(e)
            i = j; continue
        i += 1


def unesc(t):
    return (t.replace("\\'", "'").replace('\\"', '"').replace('\\n', '\n').replace('\\`', '`')
             .replace('&nbsp;', ' ').replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>').replace('&quot;', '"'))


CODEY = re.compile(r'^[\w\-./#:%\[\]=()>+*,;!|&?{}$\x00@\'"]*$')
WORD = re.compile(r'[A-Za-zÁÉÍÓÚÑáéíóúñü]{2,}')
ATTR = re.compile(r'\b(?:placeholder|aria-label|title|alt)="([^"]*)"')
ES_HINT = re.compile(r'[áéíóúñ¿¡ÁÉÍÓÚÑ]|\b(de|la|el|los|las|del|que|con|por|para|sin|una|un|es|tu|su|al|y|o|en|se|no|ya)\b', re.I)

keys = {}


def add(t, where):
    t = re.sub(r'\s+', ' ', unesc(t)).strip()
    if not t or not WORD.search(t.replace('\x00', ' ')):
        return
    if t.startswith(('http', 'mailto:', 'data:')):
        return
    if '\x00' not in t and ' ' not in t and CODEY.match(t) and not ES_HINT.search(t) and not t[:1].isupper():
        where = 'word'  # single lowercase token: maybe a key, maybe visible
    keys.setdefault(t, set()).add(where)


def split_html(sk, where):
    for m in ATTR.finditer(sk):
        add(m.group(1), where + ':attr')
    # remove tags (their attributes are handled above)
    body = re.sub(r'<[a-zA-Z/!][^<>]*>', '\x01', sk)
    for part in body.split('\x01'):
        add(part, where)


for lit in literals(js):
    if 'class=' in lit or '<' in lit:
        split_html(lit, 'html')
    else:
        add(lit, 'js')

split_html(re.sub(r'<style>.*?</style>', '', html_static, flags=re.S), 'static')

# --- SQL: mensajes de error y avisos ---
sql_keys = {}
for f in sorted((REPO / 'supabase' / 'migrations').glob('*.sql')):
    q = f.read_text()
    for m in re.finditer(r"raise exception\s+'((?:[^']|'')*)'", q, re.I):
        sql_keys.setdefault(m.group(1).replace("''", "'").replace('%', '\x00'), 'raise')
    # concatenaciones con || : se juntan las partes literales
    for m in re.finditer(r"_notify\((.*?)\);", q, re.S):
        sql_keys.setdefault(m.group(1)[:400], 'notify')

res = {
    'js': {k: sorted(v) for k, v in keys.items()},
    'sql_raise': [k for k, v in sql_keys.items() if v == 'raise'],
    'sql_notify': [k for k, v in sql_keys.items() if v == 'notify'],
}
OUT.write_text(json.dumps(res, ensure_ascii=False, indent=0))
print(len(res['js']), 'js keys;', sum(1 for v in keys.values() if v == {'word'}), 'solo palabras;',
      sum(1 for k in keys if '\x00' in k), 'patrones;', len(res['sql_raise']), 'raise;', len(res['sql_notify']), 'notify')
print('palabras totales', sum(len(k.split()) for k in keys))
