"""Lista los textos de la app que aún no están en tools/i18n/textos.json.

Uso (desde la raíz del repo):  python3 tools/i18n/extraer.py
Escribe tools/i18n/pendientes.json con los textos nuevos (valor null). Tradúcelos, pásalos a
textos.json (o márcalos null si no se traducen) y corre generar.py.
"""
import json, re, subprocess, sys, tempfile, pathlib

AQUI = pathlib.Path(__file__).parent
REPO = AQUI.parent.parent
with tempfile.TemporaryDirectory() as tmp:
    tmp = pathlib.Path(tmp)
    subprocess.run([sys.executable, AQUI / '_extraer_js.py', REPO, tmp / 'js.json'], check=True, stdout=subprocess.DEVNULL)
    subprocess.run([sys.executable, AQUI / '_extraer_sql.py', REPO, tmp / 'sql.json'], check=True, stdout=subprocess.DEVNULL)
    d = json.load(open(tmp / 'js.json'))['js']
    sql = json.load(open(tmp / 'sql.json'))
keys = []
for k in d:  # Descarta lo que parece código (clases CSS, rutas, nombres de funciones).
    s = k.replace('\x00', '')
    if re.search(r'[=;{}]|\bA\.\w+\(|^\.|^#|=>|\$\(|^[\w-]+\(|\bvar\(--|px\b|^/[\w/:-]*$|^[\w.-]+@|\.(png|svg|jpg|pdf|csv|xlsx|js|json|html)\b', s) and not re.search(r'[áéíóúñ¿¡]', s) and len(re.findall(r'[A-Za-zÁÉÍÓÚÑáéíóúñ]{3,}', s)) < 4:
        continue
    if re.fullmatch(r'[a-z0-9]+([-_][a-z0-9]+)+', s) or re.fullmatch(r'[a-z]+[A-Z]\w*', s) or re.fullmatch(r'[a-z]{1,2}\d*', s) or re.fullmatch(r'[\w-]*\d[\w-]*', s) and ' ' not in s:
        continue
    keys.append(k)
keys += [k for k in sql if k not in d]
textos = json.load(open(AQUI / 'textos.json'))
pend = {k: None for k in keys if k not in textos}
f = AQUI / 'pendientes.json'
if pend:
    f.write_text(json.dumps(pend, ensure_ascii=False, indent=0))
elif f.exists():
    f.unlink()
print(len(keys), 'textos en la app;', len(pend), 'sin traducir -> tools/i18n/pendientes.json')
