"""Textos que manda la base (errores y avisos) en las migraciones: literales y concatenaciones con ||."""
import json, re, sys, pathlib

REPO = pathlib.Path(sys.argv[1])
TOK = re.compile(r"""'(?:[^']|'')*'|\|\||::\w+(?:\[\])?|[(),;]|--[^\n]*|[\w.$%]+|\S""")
SKIP = {'then', 'else', 'end', 'when', 'from', 'where', 'as', 'and', 'or', 'into', 'values', 'using', 'loop', 'if', 'elsif', 'return', 'select', 'perform', 'raise', 'exception', 'notice', 'in', 'is', 'not', 'case', 'on'}


def term_end(t, i, step):
    """Index past the term starting at t[i] going in direction step (1 or -1)."""
    open_, close = ('(', ')') if step == 1 else (')', '(')
    j = i
    while 0 <= j < len(t):
        x = t[j]
        if x == open_:
            d = 0
            while True:
                if t[j] == open_: d += 1
                elif t[j] == close: d -= 1
                if d == 0: break
                j += step
            j += step
            continue
        if x.startswith('::'):
            j += step; continue
        if re.fullmatch(r'[\w.$]+', x) and x.lower() not in SKIP:
            j += step
            if step == 1 and j < len(t) and t[j] == '(':
                continue
            if step == -1 and j >= 0 and re.fullmatch(r'[\w.$]+', t[j]) and t[j].lower() not in SKIP:
                break
            continue
        break
    return j


keys = {}
for f in sorted((REPO / 'supabase' / 'migrations').glob('*.sql')):
    q = re.sub(r'--[^\n]*', '', f.read_text())
    t = [m.group(0) for m in TOK.finditer(q)]
    used = set()
    for i, x in enumerate(t):
        if i in used or not x.startswith("'"):
            continue
        # sube la cadena hacia la izquierda
        start = i
        while start - 1 >= 0 and t[start - 1] == '||':
            k = start - 2
            if t[k].startswith("'"): start = k; continue
            start = term_end(t, k, -1) + 1
        parts, j = [], start
        while True:
            if t[j].startswith("'"):
                parts.append(t[j][1:-1].replace("''", "'")); used.add(j); j += 1
            else:
                e = term_end(t, j, 1)
                if e == j: break
                parts.append('\x00'); j = e
            if j < len(t) and t[j] == '||':
                j += 1; continue
            break
        sk = ''.join(parts)
        # raise exception '... % ...', args
        k = start - 1
        if k >= 1 and t[k].lower() == 'exception':
            sk = sk.replace('%', '\x00')
        txt = sk.replace('\x00', ' ')
        if not re.search(r'[A-Za-zÁÉÍÓÚÑáéíóúñ]{3,}', txt) or re.search(r'[\^\\\[]|\b(select|insert|update|where)\b', txt, re.I):
            continue
        if ' ' not in sk.strip() and not re.search(r'[áéíóúñ]', sk) and not sk[:1].isupper():
            continue
        if re.fullmatch(r'[\w./:-]+', sk.strip()) and not sk[:1].isupper():
            continue
        keys[re.sub(r'\s+', ' ', sk).strip()] = f.name

json.dump(sorted(keys), open(sys.argv[2], 'w'), ensure_ascii=False, indent=0)
print(len(keys), 'sql keys', sum(1 for k in keys if '\x00' in k), 'patrones', sum(len(k.split()) for k in keys), 'palabras')
