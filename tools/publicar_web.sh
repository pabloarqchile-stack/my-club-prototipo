#!/bin/sh
# Copia la app a la carpeta app/ del repositorio de la página web (my-club-web),
# que GitHub Pages publica en https://app-myclub.cl/app/.
# Uso: tools/publicar_web.sh <ruta de la copia local de my-club-web>
# Después: en esa copia, git add app && git commit && git push.
set -e
WEB="$1"
[ -n "$WEB" ] && [ -f "$WEB/CNAME" ] || { echo "Uso: $0 <ruta de my-club-web>"; exit 1; }
APP="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$WEB/app"
cp "$APP/index.html" "$APP/config.js" "$APP/manifest.webmanifest" "$APP/sw.js" "$WEB/app/"
rsync -a --delete "$APP/icons/" "$WEB/app/icons/"
rsync -a --delete "$APP/i18n/" "$WEB/app/i18n/"
echo "App copiada en $WEB/app ($(grep -o "myclub-v[0-9]*" "$WEB/app/sw.js"))"
