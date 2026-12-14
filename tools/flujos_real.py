"""Prueba la app en modo real: navegador -> API -> Postgres con las migraciones.

Las funciones SQL y la seguridad son las reales. La API de Supabase se emula aquí
(Auth y /rest/v1/rpc), así que esta prueba NO reemplaza probar contra el proyecto.
Cada usuario usa un contexto de navegador separado, como un teléfono distinto.

Uso, desde la raíz:  pip install pgserver psycopg2-binary playwright  &&  python tools/flujos_real.py
"""
import functools
import hashlib
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlparse

import pgserver
import psycopg2
from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from probar_base import RAIZ, preparar, rut

WEB, API = 8125, 8126
PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGP8z8DAwMDAxAABDAwMAAAVAQMBqWWoZAAAAABJRU5ErkJggg=='
TOKENS, LOCK = {}, threading.Lock()


def clave(p):
    return hashlib.sha256(p.encode()).hexdigest()


class Api(http.server.BaseHTTPRequestHandler):
    altas = 0  # Registros recibidos: detecta envíos dobles.
    db = None

    def log_message(self, *a):
        pass

    def responder(self, code, body=None):
        d = b'' if body is None else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', '*')
        self.send_header('Access-Control-Allow-Methods', '*')
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(d)))
        self.end_headers()
        self.wfile.write(d)

    def do_OPTIONS(self):
        self.responder(204)

    def uid(self):
        return TOKENS.get(self.headers.get('Authorization', '').replace('Bearer ', ''))

    def usuario(self, u):
        with self.db.cursor() as q:
            q.execute('select id, email, raw_user_meta_data from auth.users where id = %s', (u,))
            f = q.fetchone()
        self.db.commit()
        return {'id': str(f[0]), 'email': f[1], 'user_metadata': f[2] or {}}

    def sesion(self, u):
        t = os.urandom(12).hex()
        TOKENS[t] = str(u)
        return {'access_token': t, 'refresh_token': 'r' + t, 'expires_in': 3600, 'user': self.usuario(u)}

    def handle_any(self, metodo):
        if not self.headers.get('apikey'):
            return self.responder(401, {'message': 'Falta apikey'})
        n = int(self.headers.get('Content-Length') or 0)
        cuerpo = json.loads(self.rfile.read(n) or '{}')
        url = urlparse(self.path)
        with LOCK:
            if url.path.startswith('/functions/'):
                return self.responder(404, {'message': 'Función no desplegada'})
            if url.path.startswith('/rest/v1/rpc/'):
                return self.rpc(url.path.rsplit('/', 1)[1], cuerpo)
            return self.auth(metodo, url, cuerpo)

    def do_POST(self):
        self.handle_any('POST')

    def do_PUT(self):
        self.handle_any('PUT')

    def do_GET(self):
        self.handle_any('GET')

    def auth(self, metodo, url, b):
        ruta = url.path.replace('/auth/v1/', '')
        if ruta == 'signup':
            Api.altas += 1
            time.sleep(0.6)  # Supabase tarda unos segundos mientras envía el email de confirmación.
            if len(b['password']) < 6:
                return self.responder(422, {'error_code': 'weak_password', 'msg': 'débil'})
            try:
                with self.db.cursor() as q:
                    q.execute('insert into auth.users (email, encrypted_password, raw_user_meta_data) values (%s, %s, %s) returning id',
                              (b['email'], clave(b['password']), json.dumps(b.get('data') or {})))
                    u = q.fetchone()[0]
                self.db.commit()
            except psycopg2.Error:
                self.db.rollback()
                return self.responder(422, {'error_code': 'user_already_exists', 'msg': 'existe'})
            return self.responder(200, self.usuario(u))  # Igual que Supabase con confirmación de email: sin sesión.
        if ruta == 'token':
            with self.db.cursor() as q:
                q.execute('select id from auth.users where email = %s and encrypted_password = %s', (b.get('email'), clave(b.get('password') or '')))
                f = q.fetchone()
            self.db.commit()
            if not f:
                return self.responder(400, {'error_code': 'invalid_credentials', 'msg': 'mal'})
            return self.responder(200, self.sesion(f[0]))
        u = self.uid()
        if ruta == 'user' and metodo == 'GET':
            return self.responder(200, self.usuario(u))
        if ruta == 'user' and metodo == 'PUT':
            with self.db.cursor() as q:
                if b.get('password'):
                    q.execute('update auth.users set encrypted_password = %s where id = %s', (clave(b['password']), u))
            self.db.commit()
            return self.responder(200, self.usuario(u))
        return self.responder(200, {})

    def rpc(self, fn, args):
        u = self.uid()
        nombres = ', '.join(f'{k} => %s::uuid[]' if k == 'p_teams' else f'{k} => %s' for k in args)
        vals = [v if k in ('p_ids', 'p_teams') else json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in args.items()]
        try:
            with self.db.cursor() as q:
                q.execute("select set_config('request.jwt.claims', %s, true), set_config('role', %s, true)",
                          (json.dumps({'sub': u or ''}), 'authenticated' if u else 'anon'))
                q.execute(f'select public.{fn}({nombres})', vals)
                r = q.fetchone()[0]
            self.db.commit()
            return self.responder(200, r)
        except psycopg2.Error as e:
            self.db.rollback()
            return self.responder(400, {'message': e.diag.message_primary, 'code': e.pgcode})


class Web(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


class Telefono:
    """Un dispositivo: contexto de navegador propio, sin nada compartido."""

    def __init__(self, br, errores):
        self.ctx = br.new_context(locale='es-CL', viewport={'width': 390, 'height': 844}, service_workers='block')
        self.ctx.route('**/config.js', lambda r: r.fulfill(
            content_type='text/javascript', body=f"window.MYCLUB_CONFIG = {{ url: 'http://127.0.0.1:{API}', key: 'clave-publica' }};"))
        self.p = self.ctx.new_page()
        self.p.on('pageerror', lambda e: errores.append(str(e)))
        self.p.on('console', lambda m: errores.append(m.text) if m.type == 'error' and 'status of 4' not in m.text else None)
        self.ir('/login')

    def ir(self, ruta):
        self.p.goto(f'http://127.0.0.1:{WEB}/index.html#{ruta}')
        self.p.wait_for_timeout(350)

    def f(self, sel, v):
        self.p.fill(sel, v)

    def tap(self, texto):
        self.p.locator('button', has_text=texto).first.click()
        self.p.wait_for_timeout(350)

    def texto(self):
        return self.p.inner_text('#phone')

    def registrar(self, tipo, nombre, r, email, clave_='ClaveSegura1', extra=None, doble=False):
        self.ir('/registro')
        self.p.locator(f'#rg-{tipo} button.li').first.click()
        self.p.wait_for_timeout(150)
        self.f('#rg-name', nombre)
        self.f('#rg-rut', r)
        self.f('#rg-email', email)
        self.f('#rg-phone', '+56912345678')
        self.f('#rg-pass', clave_)
        if extra:
            extra(self)
        self.p.check('#rg-legal')
        self.tap('Completar Registro')
        if doble:  # Segundo toque mientras el primero espera respuesta.
            self.p.evaluate("document.querySelector('#rg-pass') && A.completeReg()")
        self.p.wait_for_timeout(700)

    def entrar(self, email, clave_='ClaveSegura1'):
        self.ir('/login')
        self.f('#lg-em', email)
        self.f('#lg-pw', clave_)
        self.tap('INGRESAR')
        self.p.wait_for_timeout(700)

    def cerrar_hoja(self):
        if self.p.locator('button', has_text='Entendido').count():
            self.tap('Entendido')
            self.p.wait_for_timeout(250)


def correr(br, check, errores):
    club = Telefono(br, errores)

    # --- Pantalla de ingreso con base conectada ---
    t = club.texto()
    check('ingreso muestra enlace de clave', 'RECUPERAR MI CLAVE' in t)
    check('ingreso sin datos precargados', club.p.input_value('#lg-em') == '' and club.p.input_value('#lg-pw') == '')

    # --- El demo sigue funcionando junto a la base ---
    club.entrar('demo', 'demo')
    check('ingreso demo único pide elegir perfil', 'Modo demo' in club.texto() and club.p.locator('.sheet .li').count() == 6)
    club.p.locator('.sheet button.li', has_text='Club').first.click()
    club.p.wait_for_timeout(400)
    check('demo entra al perfil elegido con datos inventados', club.p.evaluate('role()') == 'directivo' and 'Halcones' in club.texto())
    antes = club.p.evaluate('S.movements.length')
    club.p.evaluate("A.addExpense()")
    club.p.wait_for_timeout(200)
    check('demo no permite ingresar datos', club.p.evaluate('S.movements.length') == antes and 'crea una cuenta' in club.p.inner_text('#toasts'))
    club.p.evaluate("A.doAddSport()")
    club.p.wait_for_timeout(200)
    check('demo tampoco usa la base', club.p.evaluate('!!S.session.real') is False and 'crea una cuenta' in club.p.inner_text('#toasts'))
    club.ir('/d/finanzas')
    check('demo muestra la función con sus datos', 'No pudimos abrir' not in club.texto() and 'todavía no guarda' not in club.texto())
    club.p.evaluate('A.logout()')
    club.p.wait_for_timeout(300)
    club.entrar('demo@myclub.cl', 'demo')
    check('cuenta demo entra con datos de ejemplo', 'Matías' in club.texto())
    club.ir('/perfil')
    check('demo conserva cambiar de rol', 'Cambiar de rol' in club.texto())
    club.p.evaluate('A.logout()')
    club.p.wait_for_timeout(300)

    # --- Registro de club ---
    def datos_club(tel):
        tel.f('#rg-date', '1995-03-20')
        tel.f('#rg-num', '12345')
        for i, n in enumerate(['Ana Pérez', 'Luis Soto', 'Rosa Díaz']):
            tel.p.locator('.dir-n').nth(i).fill(n)

    club.registrar('club', 'Club Real', rut(76086428), 'CLUB@real.cl', 'corta', datos_club)
    check('exige clave de 8 caracteres', '8 caracteres' in club.p.inner_text('#rg-err'))
    club.f('#rg-pass', 'ClaveSegura1')
    club.tap('Completar Registro')
    club.p.wait_for_timeout(1300)
    check('pide confirmar email', 'Confirma tu email' in club.texto())
    club.cerrar_hoja()
    club.entrar('club@real.cl', 'incorrecta')
    check('clave incorrecta', 'incorrectos' in club.p.inner_text('#lg-err'))
    club.entrar('club@real.cl')
    check('ID de club correlativo', 'C00000001' in club.texto())
    club.cerrar_hoja()
    t = club.texto()
    check('no aparece ningún dato inventado', not any(x in t for x in ('Halcones', 'Matías', 'Patricia', 'Ingresos del mes')))
    pestanas = club.p.inner_text('#tabbar')
    check('club tiene los mismos menús que el demo', all(x in pestanas for x in ('Inicio', 'Finanzas', 'Aprobaciones', 'Mensajes', 'Perfil')))
    club.ir('/d/finanzas')
    t = club.texto()
    check('finanzas parte vacía', '$0' in t and 'Honorarios' not in t and 'todavía no guarda' not in t)

    # --- Logo, deportes y equipos ---
    club.ir('/perfil/editar')
    t = club.texto()
    check('nombre, RUT y fecha bloqueados', 'datos que no se pueden cambiar' in t.lower() and club.p.locator('#ed-name').count() == 0)
    club.p.set_input_files('input[type=file]', files=[{'name': 'logo.png', 'mimeType': 'image/png', 'buffer': __import__('base64').b64decode(PNG)}])
    club.p.wait_for_timeout(900)
    club.ir('/d/deportes')
    club.tap('Agregar deporte')
    club.p.select_option('#ds-s', 'Fútbol')
    club.p.locator('.sheet button', has_text='Agregar').first.click()
    club.p.wait_for_timeout(500)
    check('deporte como tarjeta con su pictograma', '⚽' in club.p.inner_text('.sp-card >> nth=0') and 'Sin entrenador a cargo' in club.texto())
    club.p.locator('.sp-card', has_text='Fútbol').click()
    club.p.wait_for_timeout(350)
    club.p.locator('.sec .lnk', has_text='Agregar').click()
    club.p.wait_for_timeout(250)
    check('sin entrenadores vinculados lo avisa', 'Aún no hay entrenadores vinculados' in club.p.inner_text('.sheet'))
    club.f('#dt-n', 'Fútbol Adulto')
    club.p.locator('.sheet button', has_text='Crear categoría').click()
    club.p.wait_for_timeout(500)
    check('equipo creado', 'Fútbol Adulto' in club.texto())
    club.ir('/d/deportes')
    club.tap('Agregar deporte')
    opciones = club.p.locator('#ds-s option').all_inner_texts()
    check('lista con deportes olímpicos', len(opciones) == 58 and 'Esgrima' in opciones and 'Fútbol' not in opciones)
    club.p.select_option('#ds-s', 'Esgrima')
    club.p.locator('.sheet button', has_text='Agregar').last.click()
    club.p.wait_for_timeout(500)
    check('deporte olímpico agregado', 'Esgrima' in club.texto())
    club.tap('Agregar deporte')
    club.tap('OTRO')
    club.f('#ds-n', "<b>D'Art</b>")
    club.p.locator('.sheet button', has_text='Agregar').last.click()
    club.p.wait_for_timeout(200)
    check('OTRO rechaza caracteres peligrosos', 'solo letras' in club.p.inner_text('#ds-err'))
    club.f('#ds-n', 'esgrima')
    club.p.locator('.sheet button', has_text='Agregar').last.click()
    club.p.wait_for_timeout(200)
    check('OTRO no duplica', 'ya está' in club.p.inner_text('#ds-err'))
    club.f('#ds-n', 'Pádel')
    club.p.locator('.sheet button', has_text='Agregar').last.click()
    club.p.wait_for_timeout(500)
    check('OTRO agrega el nombre escrito', 'Pádel' in club.texto() and 'undefined' not in club.texto())

    # --- Persistencia: recarga y sesión ---
    club.ir('/d/deportes/Fútbol')
    club.p.reload()
    club.p.wait_for_timeout(700)
    check('datos siguen tras recargar', 'Fútbol Adulto' in club.texto())

    # --- Deportista en otro dispositivo, con vínculo desde el registro ---
    dep = Telefono(br, errores)

    def datos_dep(tel):
        tel.f('#rg-birth', '1990-05-05')
        tel.f('#rg-height', '180')
        tel.f('#lk-id', 'c00000001')
        tel.tap('VINCULAR AL CLUB')
        tel.p.wait_for_timeout(400)

    dep.registrar('jugador', 'Pedro Real', rut(12345678), 'pedro@real.cl', extra=datos_dep)
    dep.p.wait_for_timeout(600)
    dep.cerrar_hoja()
    dep.entrar('pedro@real.cl')
    check('ID de deportista', 'D00000001' in dep.texto())
    dep.cerrar_hoja()
    check('solicitud pendiente', 'Pendiente' in dep.texto())
    # El logo cargado en el otro dispositivo llega a esta cuenta.
    src = dep.p.evaluate("S.clubs[0].logo || ''")
    check('logo del club llega a otro dispositivo', src.startswith('data:image/png'))

    club.ir('/d/solicitudes')
    club.p.reload()
    club.p.wait_for_timeout(700)
    check('club ve la solicitud del otro dispositivo', 'Pedro Real' in club.texto())
    club.tap('Aceptar')
    club.p.wait_for_timeout(500)
    dep.p.reload()
    dep.p.wait_for_timeout(700)
    check('deportista queda Hábil en su dispositivo', 'Hábil' in dep.texto())
    dep.ir('/notificaciones')
    check('deportista recibe aviso real', 'aceptó la incorporación' in dep.texto())
    dep.tap('Marcar todas como leídas')
    dep.p.reload()
    dep.p.wait_for_timeout(700)
    check('aviso leído persiste', 'Marcar todas' not in dep.texto())

    # --- Edición de perfil ---
    dep.ir('/perfil/editar')
    dep.f('#ed-height', '182')
    dep.tap('Guardar cambios')
    dep.p.wait_for_timeout(600)
    dep.p.reload()
    dep.p.wait_for_timeout(700)
    check('perfil editado persiste', '182 cm' in dep.texto())
    check('perfil real sin controles de demo', not any(x in dep.texto() for x in ('Cambiar de rol', 'Modo demo', 'Restablecer demo', 'datos ficticios')))

    # --- Apoderado y pupilo ---
    apo = Telefono(br, errores)
    apo.registrar('apoderado', 'Carla Real', rut(11111112), 'carla@real.cl')
    apo.p.wait_for_timeout(500)
    apo.cerrar_hoja()
    apo.entrar('carla@real.cl')
    apo.cerrar_hoja()
    check('apoderado sin pupilos ve cómo seguir', 'Registra a tu hijo' in apo.texto())
    apo.ir('/a/registrar-hijo')
    apo.f('#rh-name', 'Sofía Real')
    apo.f('#rh-rut', rut(23456789))
    apo.f('#rh-birth', '2013-04-04')
    apo.f('#rh-id', 'C00000001')
    apo.tap('VINCULAR AL CLUB')
    apo.p.wait_for_timeout(400)
    apo.tap('Registrar y solicitar incorporación')
    apo.p.wait_for_timeout(800)
    apo.cerrar_hoja()
    check('pupilo registrado', 'Sofía Real' in apo.texto())
    club.ir('/d/solicitudes')
    club.p.reload()
    club.p.wait_for_timeout(700)
    club.tap('Aceptar')
    club.p.wait_for_timeout(500)
    apo.p.reload()
    apo.p.wait_for_timeout(700)
    check('pupilo aceptado por el club', 'Hábil' in apo.texto())

    # --- Menor con cuenta propia y apoderado por ID ---
    menor = Telefono(br, errores)
    menor.registrar('jugador', 'Lucas Menor', rut(21000001), 'lucas@real.cl', extra=lambda tel: tel.f('#rg-birth', '2014-02-02'))
    menor.p.wait_for_timeout(500)
    menor.cerrar_hoja()
    menor.entrar('lucas@real.cl')
    menor.cerrar_hoja()
    code = menor.p.evaluate('acct().id')
    check('menor crea su propia cuenta', code.startswith('D') and 'dale tu ID' in menor.texto())
    check('menor de 14 sin apoderado no ve unirse a un club', 'Unirme a un club' not in menor.texto())
    menor.ir('/unirme')
    check('unirse explica que falta el apoderado', 'menores de 14' in menor.texto() and menor.p.locator('#jn-id').count() == 0)
    otro14 = Telefono(br, errores)

    def datos_14(tel):
        tel.f('#rg-birth', '2015-03-03')
        tel.f('#lk-id', 'C00000001')
        tel.tap('VINCULAR AL CLUB')
        tel.p.wait_for_timeout(400)

    otro14.registrar('jugador', 'Niño Con Club', rut(21000002), 'nino@real.cl', extra=datos_14)
    check('registro de menor de 14 no acepta club', 'sin ID de club' in otro14.p.inner_text('#rg-err'))
    apo.ir('/a/vincular-pupilo')
    apo.f('#gl-id', 'D99999999')
    apo.tap('Enviar solicitud')
    apo.p.wait_for_timeout(300)
    check('ID inexistente', 'No encontramos' in apo.p.inner_text('#gl-err'))
    apo.f('#gl-id', code.lower())
    apo.tap('Enviar solicitud')
    apo.p.wait_for_timeout(500)
    t = apo.texto()
    check('solicitud pendiente sin mostrar al menor', code in t and 'Lucas' not in t and 'Simular' not in t)
    menor.ir('/inicio')
    menor.p.reload()
    menor.p.wait_for_timeout(700)
    menor.tap('Revisar solicitud de apoderado')
    check('menor ve quién lo pide', 'Carla Real' in menor.texto())
    menor.tap('Aceptar')
    menor.p.wait_for_timeout(500)
    apo.p.reload()
    apo.p.wait_for_timeout(700)
    apo.ir('/a/pupilos')
    check('apoderado ve al pupilo aceptado', 'Lucas' in apo.texto() and 'Sofía' in apo.texto())
    apo.p.evaluate("S.ui.kid = S.players.find(p => p.name === 'Lucas Menor').id; rerender()")
    apo.p.wait_for_timeout(300)
    check('pantalla del pupilo con cuenta abre', 'No pudimos abrir' not in apo.texto() and 'Lucas Menor' in apo.texto())
    menor.ir('/unirme')
    check('con apoderado aceptado ya puede unirse', menor.p.locator('#jn-id').count() == 1)
    menor.ir('/apoderados')
    menor.tap('Quitar')
    menor.p.wait_for_timeout(500)
    apo.p.reload()
    apo.p.wait_for_timeout(700)
    apo.ir('/a/pupilos')
    check('vínculo quitado', 'Lucas' not in apo.texto() and 'Sofía' in apo.texto())

    # --- Entrenador ---
    ent = Telefono(br, errores)

    def datos_ent(tel):
        tel.p.locator('#lk-id').press_sequentially('CLUB re', delay=30)
        tel.p.wait_for_timeout(700)
        check('escribir el nombre muestra el club con su logo', tel.p.locator('#lk-list .li img.clog').count() == 1 and 'Club Real' in tel.p.inner_text('#lk-list'))
        tel.p.locator('#lk-list button.li').first.click()
        tel.p.wait_for_timeout(200)
        check('tocar el club lo selecciona', 'Club encontrado' in tel.p.inner_text('#lk-res') and tel.p.input_value('#lk-id') == 'Club Real')

    ent.registrar('entrenador', 'Tomás Real', rut(22222223), 'tomas@real.cl', extra=datos_ent)
    ent.p.wait_for_timeout(500)
    ent.cerrar_hoja()
    ent.entrar('tomas@real.cl')
    ent.cerrar_hoja()
    check('entrenador espera aprobación', 'El club debe aprobar' in ent.texto() or 'Vincúlate' in ent.texto())
    check('sin botón de simulación', 'Simular aprobación' not in ent.texto())
    club.ir('/d/solicitudes')
    club.p.reload()
    club.p.wait_for_timeout(700)
    club.tap('Aceptar')
    club.p.wait_for_timeout(500)
    ent.p.reload()
    ent.p.wait_for_timeout(700)
    ent.ir('/e/plantel')
    check('entrenador aceptado ve el plantel real', 'Pedro Real' in ent.texto() and 'Sofía Real' in ent.texto())

    # --- Federación y proveedor: cuenta real, sin estadísticas inventadas ---
    fed = Telefono(br, errores)
    fed.registrar('federacion', 'Federación Real', rut(14141414), 'fed@real.cl')
    fed.p.wait_for_timeout(500)
    fed.cerrar_hoja()
    fed.entrar('fed@real.cl')
    fed.cerrar_hoja()
    check('federación sin datos inventados', 'F00000001' in fed.texto() and 'Dashboard' in fed.p.inner_text('#tabbar'))
    pro = Telefono(br, errores)
    pro.registrar('proveedor', 'Proveedor Real', rut(15151515), 'prov@real.cl')
    pro.p.wait_for_timeout(500)
    pro.cerrar_hoja()
    pro.entrar('prov@real.cl')
    pro.cerrar_hoja()
    check('proveedor con su propia cuenta', 'P00000001' in pro.texto() and 'Deportes Andes' not in pro.texto())
    pro.ir('/perfil')
    check('perfil de proveedor abre', 'Proveedor Real' in pro.texto() and 'No pudimos abrir' not in pro.texto())

    # --- Todos los perfiles: mismos menús e íconos, pantallas vacías y sin datos inventados ---
    inventado = ('Halcones', 'Matías', 'Carolina', 'Patricia', 'Rodrigo Saavedra', 'Deportes Andes', 'Atlético Biobío', 'Náutico', 'Contreras', 'Simular', 'simulad', 'de ejemplo', ' demo', 'Demo')
    for nombre, tel in (('club', club), ('deportista', dep), ('apoderado', apo), ('entrenador', ent), ('federación', fed), ('proveedor', pro)):
        info = tel.p.evaluate('''() => { const r = role(); return { tabs: TABS[r].length, tabsVistas: document.querySelectorAll('#tabbar .tab').length, home: HOME[r].length, rutas: ROUTES.filter(x => !x.public && !x.path.includes(':') && (!x.roles || x.roles.includes(r)) && x.path !== '/nueva-clave').map(x => x.path) }; }''')
        check(f'{nombre}: todas las pestañas', info['tabs'] == info['tabsVistas'] == 5)
        tel.ir('/inicio')
        check(f'{nombre}: todos los accesos del inicio', tel.p.locator('#view .tile').count() == info['home'])
        malas, datos = [], []
        for ruta in info['rutas']:
            tel.p.evaluate("r => { location.hash = '#' + r }", ruta)
            tel.p.wait_for_timeout(90)
            if tel.p.evaluate('location.hash') != '#' + ruta:
                malas.append(ruta + ' (redirige)')
            t = tel.p.inner_text('#view')
            if 'No pudimos abrir' in t:
                malas.append(ruta)
            if any(x in t for x in inventado):
                datos.append(ruta)
        check(f'{nombre}: {len(info["rutas"])} pantallas abren: {malas[:6]}', not malas)
        check(f'{nombre}: sin datos inventados: {datos[:6]}', not datos)

    # --- Módulos conectados: lo que registra una persona lo ve otra en su teléfono, y persiste ---
    def recarga(tel, ruta):
        tel.ir(ruta)
        tel.p.reload()
        tel.p.wait_for_timeout(700)
        return tel.texto()

    def hoja(tel, accion, campos, enviar):
        tel.p.evaluate(accion)
        tel.p.wait_for_timeout(200)
        for sel, v in campos.items():
            if tel.p.locator(sel).evaluate('e => e.tagName') == 'SELECT':
                tel.p.select_option(sel, v)
            else:
                tel.p.fill(sel, v)
        tel.p.evaluate(enviar)
        tel.p.wait_for_timeout(600)

    # Entrenador a cargo del deporte y de cada categoría
    club.ir('/d/deportes')
    club.p.reload()
    club.p.wait_for_timeout(700)
    club.p.locator('.sp-card', has_text='Fútbol').click()
    club.p.wait_for_timeout(400)
    check('tocar el deporte abre sus categorías', 'Fútbol Adulto' in club.texto() and 'entrenador a cargo' in club.texto().lower())
    equipo = club.p.evaluate("S.teams.find(t => t.name === 'Fútbol Adulto').id")
    check('se eligen solo entrenadores vinculados', club.p.evaluate("clubCoaches().map(a => a.name)") == ['Tomás Real'])
    ent_id = club.p.evaluate("clubCoaches()[0].id")
    hoja(club, "A.sportSheet('Fútbol')", {'#sc-c': ent_id}, "A.saveSportCoach('Fútbol')")
    t = recarga(club, '/d/deportes')
    check('tarjeta muestra al entrenador a cargo', 'Tomás Real' in club.p.inner_text('.sp-card >> nth=0'))
    hoja(club, f"A.teamSheetEdit('{equipo}')", {'#te-e': ent_id}, f"A.saveTeam('{equipo}')")
    t = recarga(club, '/d/deportes/Fútbol')
    check('categoría con el entrenador elegido', 'Entrenador: Tomás Real' in t and 'Tomás Real' in t.upper().split('CATEGORÍAS')[0].title() or 'TOMÁS REAL' in t.upper().split('CATEGORÍAS')[0])
    check('queda la cuenta del entrenador', club.p.evaluate(f"team('{equipo}').coachId") == ent_id)
    hoja(club, "A.teamSheet('Fútbol')", {'#dt-n': 'Fútbol Sub-11'}, "A.addTeam('Fútbol')")
    recarga(club, '/d/deportes/Fútbol')
    check('categoría nueva parte con el entrenador a cargo', club.p.evaluate("(S.teams.find(t => t.name === 'Fútbol Sub-11') || {}).coach") == 'Tomás Real')
    club.p.evaluate("A.delTeam(S.teams.find(t => t.name === 'Fútbol Sub-11').id)")
    club.p.wait_for_timeout(600)
    hoja(club, f"A.teamSheetEdit('{equipo}')", {'#te-n': 'Fútbol Adulto'}, f"A.saveTeam('{equipo}')")
    check('editar sin tocar el entrenador lo mantiene', 'Entrenador: Tomás Real' in recarga(club, '/d/deportes/Fútbol'))
    club.ir('/d/entrenadores')
    check('entrenadores del club por deporte', 'por deporte' in club.texto().lower() and 'Tomás Real' in club.texto())

    # Categorías y matrícula
    club.ir('/d/deportes')
    hoja(club, f"A.matSheet('Fútbol')", {'#dm-a': '30000'}, "A.saveMat('Fútbol')")
    check('matrícula aplicada a la categoría', '$30.000' in recarga(club, '/d/deportes/Fútbol'))
    check('matrícula cargada al deportista', '$30.000' in recarga(dep, '/pagos'))
    hoja(club, f"A.teamSheetEdit('{equipo}')", {'#te-n': 'Fútbol Primera', '#te-m': '25000'}, f"A.saveTeam('{equipo}')")
    t = recarga(club, '/d/deportes/Fútbol')
    check('categoría editada con su monto', 'Fútbol Primera' in t and '$25.000' in t)
    check('el cobro pendiente toma el monto nuevo', '$25.000' in recarga(dep, '/pagos'))
    hoja(club, "A.teamSheet('Fútbol')", {'#dt-n': 'Fútbol Sub-13'}, "A.addTeam('Fútbol')")
    nuevo_eq = club.p.evaluate("S.teams.find(t => t.name === 'Fútbol Sub-13').id")
    check('categoría nueva hereda la matrícula del deporte', club.p.evaluate(f"team('{nuevo_eq}').matricula") == 25000)
    club.p.evaluate(f"A.delTeamSheet('{equipo}')")
    club.p.wait_for_timeout(300)
    check('categoría con deportistas no se elimina', 'tiene deportistas' in club.p.inner_text('#toasts'))
    club.p.evaluate(f"A.delTeam('{nuevo_eq}')")
    club.p.wait_for_timeout(600)
    check('categoría vacía se elimina', 'Fútbol Sub-13' not in recarga(club, '/d/deportes/Fútbol'))

    # Finanzas y pagos
    hoja(club, 'A.expenseSheet()', {'#eg-n': 'Arriendo cancha', '#eg-a': '45000'}, 'A.addExpense()')
    recarga(club, '/d/finanzas')
    check('egreso guardado en la base', club.p.evaluate("S.movements.some(m => m.concept === 'Arriendo cancha')"))
    dep.ir('/pagos')
    check('deportista no ve las finanzas del club', dep.p.evaluate("S.movements.length") == 0)
    cobro = dep.p.evaluate("S.charges.find(c => c.kind === 'matricula').id")
    dep.ir('/pagar/' + cobro)
    t = dep.texto()
    check('sin cuenta conectada no hay botón en línea', 'Pagar con Mercado Pago' not in t and 'aún no activa el pago en línea' in t)
    # El club agrega su cuenta para transferencias y conecta Mercado Pago
    club.ir('/d/pagos-club')
    club.f('#cb-n', '12345678')
    club.p.evaluate('A.saveBank()')
    club.p.wait_for_timeout(600)
    token = 'TEST-' + '1234567890' * 3
    hoja(club, "A.payKeySheet('mercadopago')", {'#pk-t': token}, "A.savePayKey('mercadopago')")
    check('club queda conectado', 'Conectado' in recarga(club, '/d/pagos-club'))
    check('el token no queda en el navegador', token not in club.p.evaluate('JSON.stringify(S) + localStorage.getItem("myclub-real-ui-v1")'))
    t = recarga(dep, '/pagar/' + cobro)
    check('deportista ve el botón y la cuenta del club', 'Pagar con Mercado Pago' in t and '12345678' in t and 'Webpay' not in t)
    dep.tap('Pagar con Mercado Pago')
    dep.p.wait_for_timeout(500)
    check('sin activar avisa y no marca pagado', 'aún no están activados' in dep.p.inner_text('#toasts') and dep.p.evaluate(f"S.charges.find(c => c.id === '{cobro}').status") == 'pendiente')
    club.p.reload()
    club.p.wait_for_timeout(700)
    hoja(club, f"A.manualSheet('{cobro}')", {'#mp-m': 'Transferencia'}, f"A.manualPay('{cobro}')")
    club.p.wait_for_timeout(500)
    check('club registra el pago y emite comprobante', 'Comprobante' in club.texto())
    recarga(dep, '/pagos')
    check('deportista ve su cobro pagado', dep.p.evaluate(f"S.charges.find(c => c.id === '{cobro}').status") == 'pagado')
    check('pago entra a las finanzas del club', club.p.evaluate("(async () => { await refreshReal(); return S.movements.some(m => m.category === 'Matrículas'); })()"))

    # Ingresos: el club por deporte, cargos propios y el entrenador a sus categorías
    def en_base(tel, expr):
        return tel.p.evaluate(f"(async () => {{ await refreshReal(); return {expr}; }})()")
    club.ir('/d/finanzas')
    hoja(club, "A.incomeSheet('Viaje')", {'#in-n': 'Torneo de verano', '#in-a': '12000', '#in-s': 'sport:Fútbol'}, 'A.addIncome()')
    r = en_base(club, "S.incomeItems.some(i => i.name === 'Torneo de verano' && i.confirm && i.playerIds.length > 0) + '|'")
    check('club crea ingreso por deporte', r.startswith('true'))
    check('deportista recibe el cobro del torneo', 'Torneo de verano' in recarga(dep, '/pagos'))
    hoja(club, 'A.incomeCatSheet()', {'#ic-n': 'Rifa'}, 'A.addIncomeCat()')
    club.p.evaluate('closeSheet()')
    check('cargo propio guardado', en_base(club, "S.incomeCats.some(c => c.name === 'Rifa')"))
    t = recarga(ent, '/e/ingresos')
    check('entrenador ve crear ingresos y el cargo propio', 'CREAR ingreso' in t and 'Rifa' in t and 'Agregar cargo' in t)
    hoja(ent, "A.incomeSheet('Camiseta')", {'#in-n': 'Viaje a Rancagua', '#in-a': '9000'}, 'A.addIncome()')
    check('entrenador crea ingreso', en_base(ent, "S.charges.some(c => c.concept === 'Viaje a Rancagua')"))
    check('entrenador sigue sus cobros', 'Viaje a Rancagua' in recarga(ent, '/e/ingresos'))
    check('deportista recibe el cobro del entrenador', 'Viaje a Rancagua' in recarga(dep, '/pagos'))
    check('club ve el cobro del entrenador', en_base(club, "S.charges.some(c => c.concept === 'Viaje a Rancagua' && c.status === 'pendiente')"))

    # Mensajes masivos por deporte, categoría y perfil
    hoja(club, "A.teamSheet('Fútbol')", {'#dt-n': 'Fútbol Sub-15'}, "A.addTeam('Fútbol')")
    otro = en_base(club, "S.teams.find(t => t.name === 'Fútbol Sub-15').id")

    def masivo(titulo, sp, cat, perfiles):
        club.ir('/d/masivo')
        club.f('#bc-t', titulo)
        club.f('#bc-b', 'Texto del aviso')
        club.p.select_option('#bc-s', sp)
        club.p.evaluate('A.bcSport()')
        club.p.select_option('#bc-c', cat)
        club.p.evaluate(f"document.querySelectorAll('input[name=bc-to]').forEach(i => i.checked = {perfiles}.includes(i.value))")
        club.p.evaluate('A.broadcast()')
        club.p.wait_for_timeout(800)
    club.ir('/d/masivo')
    t = club.texto()
    check('formulario con deporte, categoría y perfiles', all(x in t for x in ('TODOS los deportes', 'TODAS las categorías', 'Dirigentes', 'Entrenadores', 'Apoderados', 'Deportistas')))
    masivo('Aviso a otra categoría', 'Fútbol', otro, "['jugadores']")
    masivo('Aviso a mi categoría', 'Fútbol', equipo, "['jugadores']")
    masivo('Aviso a entrenadores', 'todos', 'todos', "['entrenadores']")
    vistos = dep.p.evaluate("(async () => { await refreshReal(); return myBroadcasts().map(b => b.title).join('|') + '#' + S.notifs.map(n => n.text).join('|'); })()")
    check('mensaje llega a su categoría', 'Aviso a mi categoría' in vistos.split('#')[0] and 'Mensaje masivo: Aviso a mi categoría' in vistos.split('#')[1])
    check('mensaje de otra categoría no le llega', 'Aviso a otra categoría' not in vistos)
    check('mensaje a entrenadores no le llega', 'Aviso a entrenadores' not in vistos)
    check('entrenador recibe su mensaje', en_base(ent, "myBroadcasts().some(b => b.title === 'Aviso a entrenadores')"))

    # Calendario y asistencia
    ent.ir('/e/nuevo-evento')
    ent.p.evaluate("""() => { const hoy = addDays(today(), 3); S.events.push({ id: uid('e'), type: 'partido', clubId: curTeam().clubId, sport: curTeam().sport, teamId: curTeam().id, date: hoy, time: '10:00', place: 'Cancha 1', title: 'Partido real', cited: [], present: [], result: null, stats: {}, rival: 'Rival' }); save(); }""")
    ent.p.wait_for_timeout(500)
    check('deportista ve el evento del entrenador', 'Partido real' in recarga(dep, '/calendario'))
    check('apoderado ve el evento de su pupilo', 'Partido real' in recarga(apo, '/calendario') or apo.p.evaluate("S.events.some(e => e.title === 'Partido real')"))

    # Muro y mensajes
    dep.ir('/muro')
    dep.p.evaluate("""() => { S.posts.unshift({ id: uid('po'), by: me().name, clubId: myClubs()[0], official: false, date: today(), text: 'Hola equipo real', media: null, likes: [], likesBase: 0, comments: [] }); save(); }""")
    dep.p.wait_for_timeout(500)
    check('publicación llega a otra persona', ent.p.evaluate("(async () => { await refreshReal(); return S.posts.some(p => p.text === 'Hola equipo real'); })()"))
    dep.p.evaluate("""() => { const c = { id: uid('ch'), type: 'directo', title: 'Tomás Real', members: [me().id, 'E00000001'], names: { [me().id]: me().name, E00000001: 'Tomás Real' }, msgs: [] }; S.chats.push(c); save(); location.hash = '#/chat/' + c.id; }""")
    dep.p.wait_for_timeout(600)
    dep.f('#ch-in', 'Mensaje de prueba')
    dep.p.evaluate("A.send(location.hash.split('/')[2])")
    dep.p.wait_for_timeout(1800)
    check('chat real no inventa respuestas', dep.p.evaluate("S.chats[0].msgs.length") == 1)
    check('el otro recibe el mensaje', ent.p.evaluate("(async () => { await refreshReal(); return S.chats.some(c => c.msgs.some(m => m.text === 'Mensaje de prueba')); })()"))

    # Federación y proveedor
    fed.p.evaluate("""() => { S.communiques.unshift({ id: uid('co'), sport: acct().sport, scope: 'nacional', title: 'Comunicado real', body: 'Texto', date: today() }); save(); }""")
    fed.p.wait_for_timeout(500)
    check('comunicado de la federación persiste', 'Comunicado real' in recarga(fed, '/f/comunicados'))
    pro.p.evaluate("""() => { myProv().items.push({ id: uid('it'), name: 'Balones', price: 15000, desc: '' }); save(); }""")
    pro.p.wait_for_timeout(500)
    check('catálogo llega al marketplace del club', club.p.evaluate("(async () => { await refreshReal(); return S.providers.some(p => (p.items || []).some(i => i.name === 'Balones')); })()"))

    # Permisos desde la propia app
    dep.p.evaluate("""() => { S.movements.push({ id: 'hack', clubId: myClubs()[0], type: 'ingreso', amount: 1, concept: 'Hack', category: 'x', date: today() }); save(); }""")
    dep.p.wait_for_timeout(800)
    check('la base rechaza finanzas escritas por un deportista', 'permiso' in dep.p.inner_text('#toasts').lower() and not dep.p.evaluate("S.movements.some(m => m.id === 'hack')"))

    # --- Deportista registrado por su apoderado: el apoderado le da acceso y entra con su propia cuenta ---
    sofia = apo.p.evaluate("S.players.find(p => p.name === 'Sofía Real').id")
    apo.ir('/a/pupilos')
    apo.p.evaluate(f"S.ui.kid = '{sofia}'; rerender()")
    apo.p.wait_for_timeout(300)
    check('apoderado ve dar acceso propio', 'Dar acceso propio a Sofía' in apo.texto())
    hoja(apo, f"A.kidAccessSheet('{sofia}')", {'#ka-em': 'Sofia@Real.cl'}, f"A.kidAccess('{sofia}')")
    check('acceso autorizado', en_base(apo, f"player('{sofia}').accessEmail") == 'sofia@real.cl')
    sof = Telefono(br, errores)
    Api.altas = 0
    sof.registrar('jugador', 'Sofía Real', rut(23456789), 'sofia@real.cl', extra=lambda tel: tel.f('#rg-birth', '2013-04-04'), doble=True)
    sof.p.wait_for_timeout(800)
    check('tocar dos veces no registra dos veces', Api.altas == 1)
    sof.cerrar_hoja()
    sof.entrar('sofia@real.cl')
    sof.cerrar_hoja()
    check('Sofía entra con su mismo perfil y club', sof.p.evaluate(f"acct().type === 'jugador' && acct().refId === '{sofia}' && activeMems('{sofia}').length > 0"))
    check('apoderado la sigue viendo y recibe el aviso', en_base(apo, f"!!player('{sofia}').accountId && S.notifs.some(n => n.text.includes('propia cuenta'))"))

    # --- Reglas de cobro, cuerpo técnico e infraestructura ---
    club.ir('/d/finanzas')
    hoja(club, "A.incomeSheet('Mensualidad')", {'#in-a': '25000', '#in-s': 'team:' + equipo}, 'A.addIncome()')
    club.p.wait_for_timeout(500)
    check('mensualidad vence a fin de mes', en_base(club, "S.charges.some(c => c.kind === 'mensual' && c.amount === 25000 && c.due === monthEnd(today()))"))
    t = recarga(dep, '/pagos')
    check('deportista ve el vencimiento', 'Mensualidad' in t and 'vence' in t)

    # Estado por mensualidades vencidas
    pid_est = dep.p.evaluate("subj().id")
    cid_est = club.p.evaluate("cid()")

    def vencidas(meses):
        with Api.db.cursor() as q:
            for mes in meses:
                rid = f'est_{mes}'
                q.execute('insert into public.records (kind, id, club_ids, player_id, data) values (%s, %s, %s::uuid[], %s, %s)',
                          ('charges', rid, [cid_est], pid_est, json.dumps({'id': rid, 'playerId': pid_est, 'clubId': cid_est, 'teamId': equipo, 'kind': 'mensual', 'cat': 'Mensualidad', 'amount': 1000, 'status': 'pendiente', 'concept': f'Mensualidad vieja {mes}', 'paidAt': None, 'due': f'2020-{mes:02d}-28'})))
        Api.db.commit()

    def pagar(ids):
        club.p.evaluate(f"SB.rpc('record_manual_payment', {{ p_ids: {json.dumps(ids)}, p_method: 'Efectivo' }})")
        club.p.wait_for_timeout(500)
    estado = lambda tel: tel.p.evaluate(f"(async () => {{ await refreshReal(); const m = S.memberships.find(x => x.playerId === '{pid_est}' && x.clubId === '{cid_est}' && ['habil', 'suspendido'].includes(x.status)); return memStatus(m); }})()")
    vencidas([1, 2])
    check('dos meses vencidos sigue hábil', estado(dep) == 'habil')
    vencidas([3])
    check('tres meses queda en revisión', estado(dep) == 'revision' and estado(club) == 'revision')
    check('deportista ve el aviso de revisión', 'En revisión' in recarga(dep, '/pagos'))
    vencidas([4, 5])
    check('cinco meses queda suspendido', estado(club) == 'suspendido')
    check('entrenador también lo ve suspendido', estado(ent) == 'suspendido')
    t = recarga(club, '/d/jugadores')
    check('club ve meses vencidos y estado', '5 mensualidades vencidas' in t and 'Suspendido' in t)
    pagar(['est_1'])
    check('pagar uno pasa a revisión', estado(club) == 'revision')
    pagar(['est_2', 'est_3'])
    check('pagar lo necesario vuelve a hábil', estado(club) == 'habil')
    pagar(['est_4', 'est_5'])

    # Partidos y torneos: nada aparece ni se cobra hasta llegar al mínimo
    hoja(club, 'A.matchSheet()', {'#mt-n': 'Final real', '#mt-p': 'Estadio', '#mt-a': '6000', '#mt-m': '1', '#mt-s': 'team:' + equipo}, 'A.matchCreate()')
    club.p.wait_for_timeout(500)
    cv = en_base(club, "S.incomeItems.find(i => i.name === 'Final real').id")
    check('convocatoria creada sin calendario ni cobro', en_base(club, "!S.events.some(e => e.title === 'Final real') && !S.charges.some(c => c.concept === 'Final real')"))
    check('club ve la convocatoria', 'Final real' in recarga(club, '/convocatorias') and 'Esperando mínimo' in club.texto())
    t = recarga(dep, '/calendario')
    check('deportista la ve para confirmar en el calendario', 'Final real' in t and 'Confirmar' in t)
    dep.p.evaluate(f"A.partAnswer('{cv}','{pid_est}',true)")
    dep.p.wait_for_timeout(700)
    check('al llegar al mínimo se agenda', en_base(dep, "S.events.some(e => e.title === 'Final real')"))
    check('se cobra con la fecha del partido', en_base(dep, f"(c => c && c.amount === 6000 && c.due === S.incomeItems.find(i => i.id === '{cv}').matchDate)(S.charges.find(c => c.concept === 'Final real'))"))
    check('entrenador ve el partido en sus eventos', en_base(ent, "S.events.some(e => e.title === 'Final real')"))
    check('entrenador abre el módulo', 'Crear partido o torneo' in recarga(ent, '/convocatorias'))
    t = recarga(club, '/convocatorias/' + cv)
    check('club ve quién confirmó', 'CONFIRMARON (1)' in t.upper() and 'En calendario' in t)
    hoja(ent, 'A.matchSheet()', {'#mt-n': 'Copa coach', '#mt-a': '1000', '#mt-m': '1'}, 'A.matchCreate()')
    ent.p.wait_for_timeout(500)
    check('entrenador crea convocatoria', en_base(ent, "S.incomeItems.some(i => i.name === 'Copa coach')"))
    pcv = dep.p.evaluate("(async () => { await refreshReal(); return S.incomeItems.find(i => i.name === 'Copa coach').id; })()")
    dep.p.evaluate(f"A.partAnswer('{pcv}','{pid_est}',false)")
    dep.p.wait_for_timeout(500)

    # Encuestas con formato de formulario y dashboard
    def encuesta(tel, titulo):
        tel.p.evaluate("SV=null;go('/encuestas/nueva')")
        tel.p.wait_for_timeout(400)
        tel.f('#sv-title', titulo)
        tel.p.evaluate("SV.message='Cuéntanos';SV.questions[0].text='Horario';SV.questions[0].options=['Mañana','Tarde'];SV.questions.push({text:'Nota',type:'escala',required:true,options:['',''],min:1,max:5,minLabel:'Mala',maxLabel:'Buena'},{text:'Comentario',type:'parrafo',required:false,options:['',''],min:1,max:5,minLabel:'',maxLabel:''});A.svPublish()")
        tel.p.wait_for_timeout(800)
    club.p.evaluate("go('/encuestas')")
    club.p.wait_for_timeout(300)
    check('club tiene el menú encuestas', 'Crear encuesta' in club.texto())
    encuesta(club, 'Encuesta real')
    sid = en_base(club, "S.surveys.find(s => s.title === 'Encuesta real').id")
    check('encuesta publicada y en la lista', 'Encuesta real' in recarga(club, '/encuestas'))
    t = recarga(dep, '/encuestas')
    check('deportista la ve pendiente', 'Encuesta real' in t and 'Pendiente' in t)
    t = recarga(dep, '/encuestas/' + sid)
    check('formulario con sus preguntas', 'Horario' in t and 'Mañana' in t and 'Comentario' in t)
    dep.p.evaluate('A.svSubmit(%r)' % sid)
    dep.p.wait_for_timeout(300)
    check('exige las obligatorias', not en_base(dep, f"S.surveys.find(s => s.id === '{sid}').answered"))
    dep.p.locator('input[name="sva-q1"]').nth(1).check()
    dep.p.locator('input[name="sva-q2"]').nth(3).check()
    dep.p.fill('#sva-q3', 'Muy bien')
    dep.p.evaluate('A.svSubmit(%r)' % sid)
    dep.p.wait_for_timeout(700)
    check('respuesta enviada una vez', 'Ya respondiste' in recarga(dep, '/encuestas/' + sid))
    t = recarga(club, '/encuestas/' + sid)
    check('dashboard del club con resultados', 'Participación' in t and 'Tarde' in t and '100%' in t and 'Promedio' in t and 'Muy bien' in t)
    check('el dashboard no muestra el nombre de quien responde', dep.p.evaluate("me().name") not in t)
    encuesta(ent, 'Encuesta del entrenador')
    t = recarga(ent, '/encuestas')
    check('entrenador crea y ve su encuesta', 'Encuesta del entrenador' in t and 'Encuesta real' not in t)
    club.p.evaluate('A.svStatus(%r,false)' % sid)
    club.p.wait_for_timeout(500)
    check('club cierra la encuesta', 'Cerrada' in recarga(club, '/encuestas'))
    hoja(club, "A.incomeSheet('Viaje')", {'#in-n': 'Clásico real', '#in-a': '9000', '#in-s': 'team:' + equipo}, 'A.addIncome()')
    check('partido no cobra antes de confirmar', en_base(club, "S.incomeItems.some(i => i.name === 'Clásico real') && !S.charges.some(c => c.concept === 'Clásico real')"))
    t = recarga(dep, '/pagos')
    check('deportista ve la convocatoria', 'Clásico real' in t)
    item = dep.p.evaluate("S.incomeItems.find(i => i.name === 'Clásico real').id")
    pid_dep = dep.p.evaluate("subj().id")
    dep.p.evaluate(f"A.partAnswer('{item}','{pid_dep}',true)")
    dep.p.wait_for_timeout(600)
    cb = f'part_{item}_{pid_dep}'
    check('al confirmar nace el cobro', en_base(dep, f"S.charges.some(c => c.id === '{cb}' && c.partial)"))
    recarga(dep, '/pagar/' + cb)
    check('ofrece pago parcial', dep.p.locator('#pa-on').count() == 1)
    t = recarga(club, '/d/finanzas')
    hoja(club, f"A.manualSheet('{cb}')", {'#mp-a': '4000'}, f"A.manualPay('{cb}')")
    club.p.wait_for_timeout(500)
    check('abono deja saldo', en_base(dep, f"S.charges.find(c => c.id === '{cb}').amount === 5000"))
    club.ir('/d/cuerpo')
    hoja(club, 'A.tsSheet()', {'#ts-n': 'Marta Kine', '#ts-r': rut(18000021), '#ts-c': 'Kinesiólogo', '#ts-k': 'honorarios', '#ts-f-sesion': '20000'}, "A.saveTs('')")
    check('club agrega integrante', en_base(club, "S.techStaff.some(x => x.name === 'Marta Kine' && x.rates.sesion === 20000)"))
    tid_ = club.p.evaluate("S.techStaff.find(x => x.name === 'Marta Kine').id")
    club.p.evaluate(f"A.tsSheet('{tid_}'); A.tsPaySheet('{tid_}')")
    club.p.wait_for_timeout(500)
    club.p.evaluate(f"A.payStaff('{tid_}')")
    club.p.wait_for_timeout(300)
    check('sin boleta no paga', 'boleta' in club.p.inner_text('#tp-err').lower())
    club.p.set_input_files('#tp-d', {'name': 'boleta.pdf', 'mimeType': 'application/pdf', 'buffer': b'%PDF-1.4 prueba'})
    club.p.evaluate(f"A.payStaff('{tid_}')")
    club.p.wait_for_timeout(700)
    check('pago con boleta queda registrado', en_base(club, "S.staffPays.some(x => x.docType === 'Boleta de honorarios' && x.amount === 20000) && S.movements.some(m => m.category === 'Cuerpo técnico')"))
    t = recarga(club, '/d/infra')
    check('infraestructura invita a crear recintos', 'Sin recintos' in t)
    hoja(club, 'A.facSheet()', {'#fc-n': 'Gimnasio real', '#fc-t': 'Gimnasio'}, "A.saveFac('')")
    club.p.wait_for_timeout(300)
    hoja(club, 'A.bookSheet()', {'#bk-t': 'Entrenamiento', '#bk-a': '18:00', '#bk-b': '19:00'}, "document.querySelector('input[name=bk-w]').checked = true; A.saveBook()")
    check('horario semanal guardado', en_base(club, "S.bookings.some(b => b.weekly && b.title === 'Entrenamiento')"))
    t = recarga(club, '/d/infra')
    check('agenda muestra el horario', '18:00 a 19:00' in t)
    hoja(club, 'A.bookSheet()', {'#bk-t': 'Choque', '#bk-a': '18:30', '#bk-b': '19:30'}, 'A.saveBook()')
    check('no permite horarios que chocan', 'choca' in club.p.inner_text('#bk-err'))
    club.p.evaluate('closeSheet()')
    club.p.wait_for_timeout(250)

    # --- Club: apoderados, entrenadores y directivos con funciones por persona ---
    t = recarga(club, '/inicio')
    check('club ve Apoderados, Entrenadores y Directivos', all(x in t for x in ('Apoderados', 'Entrenadores', 'Directivos')))
    club.ir('/d/apoderados')
    club.p.wait_for_timeout(500)
    check('club lista a sus apoderados', 'Apoderado de' in club.p.inner_text('#ap-box'))
    t = recarga(club, '/d/entrenadores')
    check('club lista a sus entrenadores', club.p.evaluate('clubCoaches().length') > 0 and 'por categoría' in t.lower())
    rd = rut(18000011)

    def funciones(lista):
        return f"document.querySelectorAll('input[name=dr-p]').forEach(i => i.checked = {lista}.includes(i.value))"
    club.ir('/d/directivos')
    hoja(club, 'A.dirSheet()', {'#dr-n': 'Teresa Tesorera', '#dr-r': rd, '#dr-e': 'Teresa@Real.cl', '#dr-c': 'Tesorera'}, f"{funciones(['finanzas', 'solicitudes'])}; A.saveDir('')")
    check('club crea un directivo', en_base(club, "S.directors.some(d => d.email === 'teresa@real.cl' && d.perms.length === 2 && !d.accountId)"))
    did = club.p.evaluate("S.directors.find(d => d.email === 'teresa@real.cl').id")
    check('directorio sin cuenta se ofrece', 'directorio sin cuenta' in recarga(club, '/d/directivos').lower())
    intruso = Telefono(br, errores)
    intruso.registrar('dirigente', 'Intruso Uno', rut(18000012), 'intruso@real.cl')
    intruso.p.wait_for_timeout(500)
    intruso.cerrar_hoja()
    intruso.entrar('intruso@real.cl')
    check('sin ficha del club no entra como directivo', 'crearte primero' in intruso.p.inner_text('#lg-err'))
    tes = Telefono(br, errores)
    tes.registrar('dirigente', 'Teresa Tesorera', rd, 'teresa@real.cl')
    tes.p.wait_for_timeout(500)
    tes.cerrar_hoja()
    tes.entrar('teresa@real.cl')
    tes.cerrar_hoja()
    check('directivo entra vinculado al club', tes.p.evaluate("acct().type === 'dirigente' && role() === 'directivo' && !!cid()"))
    t = tes.texto()
    check('directivo ve solo sus funciones', all(x in t for x in ('Finanzas', 'Solicitudes')) and not any(x in t for x in ('Asambleas', 'Directivos', 'Deportes del club')))
    check('pestañas según funciones', 'Finanzas' in tes.p.inner_text('#tabbar') and 'Aprobaciones' not in tes.p.inner_text('#tabbar'))
    for ruta in ('/d/asambleas', '/d/directivos', '/d/pagos-club'):
        recarga(tes, ruta)
        check(f'directivo no abre {ruta}', tes.p.evaluate('location.hash') == '#/inicio')
    check('directivo abre Finanzas', 'CREAR ingreso' in tes.p.evaluate("(S.ui.finTab = 'ing', save(), go('/d/finanzas'), new Promise(r => setTimeout(() => r(document.querySelector('#view').innerText), 300)))"))
    check('directivo no ve la cuenta del club', 'Cuenta y pagos en línea' not in tes.texto())
    hoja(tes, "A.incomeSheet('Camiseta')", {'#in-n': 'Camiseta directiva', '#in-a': '8000', '#in-s': 'club'}, 'A.addIncome()')
    check('directivo con finanzas crea ingresos', en_base(club, "S.charges.some(c => c.concept === 'Camiseta directiva')"))
    club.ir('/d/directivos')
    hoja(club, f"A.dirSheet('{did}')", {}, f"{funciones(['asambleas'])}; A.saveDir('{did}')")
    t = recarga(tes, '/inicio')
    check('el club cambia las funciones', 'Asambleas' in t and 'Finanzas' not in tes.p.inner_text('#view') and tes.p.locator('#view .tile').count() == 1)
    recarga(tes, '/d/finanzas')
    check('función desactivada ya no abre', tes.p.evaluate('location.hash') == '#/inicio')
    club.ir('/d/directivos')
    hoja(club, f"A.dirSheet('{did}')", {}, f"document.querySelector('input[name=dr-a]').checked = false; A.saveDir('{did}')")
    check('acceso desactivado corta la entrada', 'Sin acceso al club' in recarga(tes, '/inicio'))
    check('club lo ve desactivado', 'Desactivado' in recarga(club, '/d/directivos'))

    # --- Cuentas recién creadas, sin club ni pupilos: igual ven todos sus accesos ---
    for tipo, nombre_, r_, email_ in (('apoderado', 'Ana Nueva', rut(16000001), 'ana@real.cl'), ('entrenador', 'Beto Nuevo', rut(16000002), 'beto@real.cl'), ('jugador', 'Cata Nueva', rut(16000003), 'cata@real.cl')):
        nuevo = Telefono(br, errores)
        nuevo.registrar(tipo, nombre_, r_, email_, extra=(lambda tel: tel.f('#rg-birth', '1990-01-01')) if tipo == 'jugador' else None)
        nuevo.p.wait_for_timeout(500)
        nuevo.cerrar_hoja()
        nuevo.entrar(email_)
        nuevo.cerrar_hoja()
        info = nuevo.p.evaluate('''() => ({ home: HOME[role()].length, tabs: TABS[role()].length })''')
        check(f'{tipo} nuevo ve todos sus accesos', nuevo.p.locator('#view .tile').count() == info['home'] and nuevo.p.locator('#tabbar .tab').count() == info['tabs'])
        rotas = []
        for i in range(info['home']):
            nuevo.ir('/inicio')
            nuevo.p.locator('#view .tile').nth(i).click()
            nuevo.p.wait_for_timeout(120)
            if 'No pudimos abrir' in nuevo.p.inner_text('#view'):
                rotas.append(i)
        check(f'{tipo} nuevo abre todos sus accesos: {rotas}', not rotas)

    # --- RUT repetido: el email queda libre para reintentar ---
    otro = Telefono(br, errores)
    otro.registrar('jugador', 'Copia', rut(12345678), 'copia@real.cl', extra=lambda tel: tel.f('#rg-birth', '1980-01-01'))
    otro.p.wait_for_timeout(500)
    otro.cerrar_hoja()
    otro.entrar('copia@real.cl')
    check('RUT repetido se informa', 'Ya existe' in otro.p.inner_text('#lg-err'))

    # --- Cerrar sesión y eliminar cuenta ---
    dep.ir('/perfil')
    dep.p.evaluate('A.deleteAsk()')
    dep.p.wait_for_timeout(250)
    dep.f('#del-pw', 'equivocada')
    dep.tap('Eliminar definitivamente')
    dep.p.wait_for_timeout(500)
    check('eliminar exige la clave', 'no es correcta' in dep.p.inner_text('#del-err'))
    dep.f('#del-pw', 'ClaveSegura1')
    dep.tap('Eliminar definitivamente')
    dep.p.wait_for_timeout(800)
    dep.entrar('pedro@real.cl')
    check('cuenta eliminada ya no entra', 'incorrectos' in dep.p.inner_text('#lg-err'))
    check('sesión real no deja datos en el demo local', 'pedro@real.cl' not in (dep.p.evaluate("localStorage.getItem('myclub-demo-v1')") or ''))

    club.p.evaluate('A.logout()')
    club.p.wait_for_timeout(400)
    club.p.reload()
    club.p.wait_for_timeout(400)
    check('cerrar sesión funciona', club.p.evaluate('location.hash') == '#/login')


def main():
    d = tempfile.mkdtemp(prefix='myclub-e2e-')
    srv = pgserver.get_server(d)
    ok, fallos, errores = [], [], []

    def check(n, c):
        (ok if c else fallos).append(n)
        if not c:
            print('  FALLA:', n)

    try:
        db = psycopg2.connect(srv.get_uri())
        preparar(db)
        db.commit()
        Api.db = db
        http.server.ThreadingHTTPServer.allow_reuse_address = True
        for puerto, h in ((API, Api), (WEB, functools.partial(Web, directory=RAIZ))):
            threading.Thread(target=http.server.ThreadingHTTPServer(('127.0.0.1', puerto), h).serve_forever, daemon=True).start()
        with sync_playwright() as pw:
            br = pw.chromium.launch()
            correr(br, check, errores)
            br.close()
        check('sin errores de consola', not errores)
        for e in errores[:8]:
            print('  consola:', e[:200])
        print(f'{len(ok)} comprobaciones correctas, {len(fallos)} fallidas')
        return 1 if fallos else 0
    finally:
        srv.cleanup()
        shutil.rmtree(d, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
