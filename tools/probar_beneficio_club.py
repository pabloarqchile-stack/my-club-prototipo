"""Prueba que los descuentos y promociones de un club beneficien a todos sus usuarios
(migración 20261212120000_beneficio_club.sql) y que el club pague la mensualidad de su cuerpo técnico
(migración 20261212130000_cuerpo_tecnico_club.sql).

Usuarios del club: su cuenta (y directivos), deportistas con cuenta hábiles o suspendidos, apoderados de esos deportistas
y cuentas con vínculo aceptado (entrenadores, proveedores). Si una cuenta está en varios clubes con descuento, vale el que
más le rebaja; un descuento en monto fijo solo se aplica a cuentas que pagan en la moneda del club.

Uso:  pip install pgserver psycopg2-binary  &&  python tools/probar_beneficio_club.py
"""
import shutil
import sys
import tempfile

import pgserver

from probar_base import J, Prueba, preparar, rut
from probar_invitaciones import BASE, BOARD, auth_admin


def monto(t, u):
    return float(t.rpc(u, 'my_billing')['charges'][0]['amount'])


def correr(t):
    nombres = ('dueno', 'club', 'club2', 'dir1', 'dep', 'dep2', 'apo', 'apo2', 'apo3', 'ent', 'ent2', 'prov', 'otro')
    us = {n: t.usuario(f'{n}@prueba.cl') for n in nombres}
    t.rpc(us['club'], 'register_account', J({**BASE, 'type': 'club', 'name': 'Club Los Andes', 'rut': rut(76086428), 'constituted': '2001-02-03', 'regNumber': '77', 'board': BOARD}))
    t.rpc(us['club2'], 'register_account', J({**BASE, 'type': 'club', 'name': 'Club Rosario', 'rut': rut(65000001), 'constituted': '2003-02-03', 'regNumber': '78', 'board': BOARD}))
    t.rpc(us['dep'], 'register_account', J({**BASE, 'type': 'jugador', 'name': 'Dep Andes', 'rut': rut(13131313), 'birth': '1990-01-01'}))
    t.rpc(us['dep2'], 'register_account', J({**BASE, 'type': 'jugador', 'name': 'Dep Rosario', 'rut': rut(14141414), 'birth': '1991-01-01'}))
    for i, n in enumerate(('apo', 'apo2', 'apo3', 'otro')):
        t.rpc(us[n], 'register_account', J({**BASE, 'type': 'apoderado', 'name': f'Apoderado {n}', 'rut': rut(16161616 + i * 11)}))
    t.rpc(us['ent'], 'register_account', J({**BASE, 'type': 'entrenador', 'name': 'Ent Uno', 'rut': rut(17171717)}))
    t.rpc(us['ent2'], 'register_account', J({**BASE, 'type': 'entrenador', 'name': 'Ent Sin Club', 'rut': rut(17171728)}))
    t.rpc(us['prov'], 'register_account', J({**BASE, 'type': 'proveedor', 'name': 'Prov Uno', 'rut': rut(18181818), 'cat': 'Alimentación'}))
    t.rpc(us['prov'], 'set_my_country', 'US')
    auth_admin(t, "insert into public.platform_admins (email, name, owner) values ('dueno@prueba.cl', 'Dueño', true)")
    cid = t.rpc(us['club'], 'my_state')['clubs'][0]['id']
    cid2 = t.rpc(us['club2'], 'my_state')['clubs'][0]['id']
    eq = {}
    for quien, c in ((us['club'], cid), (us['club2'], cid2)):
        t.rpc(quien, 'add_sport', 'Fútbol')
        eq[c] = t.rpc(quien, 'add_team', J({'sport': 'Fútbol', 'name': 'Adulto', 'category': 'Adulto', 'sex': 'Mixto'}))
        t.como(quien, 'select public.set_team_fee(%s::uuid[], 20000)', ([eq[c]],))
    r = rut(18000001)
    t.rpc(us['club'], 'save_director', J({'name': 'Ana Directiva', 'rut': r, 'cargo': 'Presidenta', 'email': 'dir1@prueba.cl', 'perms': ['finanzas']}))
    t.rpc(us['dir1'], 'register_account', J({**BASE, 'type': 'dirigente', 'rut': r, 'name': 'Ana Directiva'}))

    def inscribir(pid, c):
        auth_admin(t, "insert into public.memberships (player_id, club_id, team_id, sport, status) values (%s, %s, %s, 'Fútbol', 'habil')", (pid, c, eq[c]))

    def pupilo(guardian, nombre, n):
        auth_admin(t, "insert into public.players (guardian_id, name, rut, birth) values (%s, %s, %s, '2015-01-01')", (guardian, nombre, rut(n)))
        return _id(nombre)

    def _id(nombre):
        with t.c.cursor() as q:
            q.execute('select id from public.players where name = %s', (nombre,))
            return q.fetchone()[0]

    # dep y dep2 deportistas con cuenta; apo con pupilo registrado por él; apo2 apoderado vinculado a dep;
    # apo3 con un pupilo en cada club; ent y prov con vínculo aceptado; otro sin club.
    inscribir(_id('Dep Andes'), cid)
    inscribir(_id('Dep Rosario'), cid2)
    inscribir(pupilo(us['apo'], 'Pupilo Uno', 20000001), cid)
    auth_admin(t, "insert into public.guardian_links (guardian_id, player_id, status) values (%s, %s, 'aceptada')", (us['apo2'], _id('Dep Andes')))
    inscribir(pupilo(us['apo3'], 'Pupilo Andes', 20000002), cid)
    inscribir(pupilo(us['apo3'], 'Pupilo Rosario', 20000003), cid2)
    for n in ('ent', 'prov'):
        auth_admin(t, "insert into public.links (account_id, club_id, status) values (%s, %s, 'aceptada')", (us[n], cid))

    t.check('sin descuentos todos pagan la tarifa', all(monto(t, us[n]) == 1000 for n in ('dep', 'apo', 'apo2', 'ent2', 'otro')))

    # --- Cuerpo técnico: el entrenador vinculado es deuda del club, como el directivo ---
    b = t.rpc(us['club'], 'my_billing')
    t.check('el club paga su cuenta, su directivo y su entrenador', b['users'] == 3 and float(b['charges'][0]['amount']) == 3000)
    b = t.rpc(us['ent'], 'my_billing')
    t.check('el entrenador vinculado no paga aparte', b['covered'] is True and b['payerName'] == 'Club Los Andes')
    t.check('el entrenador sin club paga su cuota', t.rpc(us['ent2'], 'my_billing')['covered'] is False and monto(t, us['ent2']) == 1000)
    t.check('el proveedor vinculado sigue pagando su cuota', t.rpc(us['prov'], 'my_billing')['covered'] is False)
    acc = {a['id']: a for a in t.rpc(us['dueno'], 'master_data')['accounts']}
    t.check('el Master ve que lo paga el club', acc[str(us['ent'])]['payer'] == str(us['club']) and acc[str(us['club'])]['users'] == 3)
    auth_admin(t, "insert into public.links (account_id, club_id, status, created_at) values (%s, %s, 'aceptada', now() + interval '1 minute')", (us['ent'], cid2))
    t.check('vinculado a dos clubes: lo paga el primero, sin cobrar dos veces',
            t.rpc(us['ent'], 'my_billing')['payerName'] == 'Club Los Andes' and t.rpc(us['club2'], 'my_billing')['users'] == 1)
    auth_admin(t, "update public.accounts set platform_status = 'inhabilitado' where user_id = %s", (us['club'],))
    t.check('el entrenador tiene el estado del club', t.rpc(us['ent'], 'my_billing')['state'] == 'inhabilitado')
    auth_admin(t, "update public.accounts set platform_status = 'auto' where user_id = %s", (us['club'],))
    auth_admin(t, "update public.links set status = 'rechazada' where account_id = %s and club_id = %s", (us['ent'], cid))
    t.check('si deja el primer club lo paga el otro', t.rpc(us['ent'], 'my_billing')['payerName'] == 'Club Rosario' and t.rpc(us['club2'], 'my_billing')['users'] == 2)
    auth_admin(t, "update public.links set status = 'rechazada' where account_id = %s", (us['ent'],))
    t.check('sin club vuelve a pagar su cuota', t.rpc(us['ent'], 'my_billing')['covered'] is False and monto(t, us['ent']) == 1000)
    auth_admin(t, "update public.links set status = 'aceptada' where account_id = %s and club_id = %s", (us['ent'], cid))

    d = t.rpc(us['dueno'], 'master_data')
    club_a = next(c for c in d['clubs'] if c['id'] == cid)
    # club, dir1, dep, apo, apo2, apo3, ent, prov
    t.check('el Master ve cuántos usuarios tiene el club', club_a['members'] == 8)

    # --- Descuento de porcentaje al club: llega a todos sus usuarios ---
    t.rpc(us['dueno'], 'master_save', 'descuento', J({'club_id': cid, 'kind': 'pct', 'value': 20, 'starts': '2020-01-01'}))
    t.check('cuenta del club (con directivo y entrenador): 20% menos', monto(t, us['club']) == 2400)
    for n, quien in (('dep', 'deportista del club'), ('apo', 'apoderado con pupilo en el club'), ('apo2', 'apoderado vinculado a un deportista del club'),
                     ('apo3', 'apoderado con pupilos en dos clubes')):
        t.check(f'{quien}: 20% menos', monto(t, us[n]) == 800)
    t.check('proveedor en dólares: 20% menos', monto(t, us['prov']) == 0.8)
    t.check('cuenta sin club no cambia', monto(t, us['otro']) == 1000)
    t.check('deportista de otro club no cambia', monto(t, us['dep2']) == 1000)
    t.check('el directivo sigue sin pagar aparte', t.rpc(us['dir1'], 'my_billing')['covered'] is True)
    b = t.rpc(us['dep'], 'my_billing')
    t.check('el usuario ve el beneficio y de qué club', b['benefit'] and 'Descuento de' in b['benefit'])
    t.check('sin beneficio no hay texto', t.rpc(us['otro'], 'my_billing')['benefit'] is None)

    # --- Monto fijo: a cada cuenta, solo en la moneda del club ---
    t.rpc(us['dueno'], 'master_save', 'descuento', J({'club_id': cid, 'kind': 'monto', 'value': 300, 'starts': '2020-01-01'}))
    t.check('monto fijo se suma al porcentaje', monto(t, us['dep']) == 500)
    t.check('monto en pesos no se aplica a quien paga en dólares', monto(t, us['prov']) == 0.8)

    # --- Varios clubes: vale el que más rebaja, sin sumar ---
    t.rpc(us['dueno'], 'master_save', 'descuento', J({'club_id': cid2, 'kind': 'pct', 'value': 60, 'starts': '2020-01-01'}))
    t.check('apoderado en dos clubes: el mejor descuento (60%)', monto(t, us['apo3']) == 400)
    t.check('deportista del otro club: 60%', monto(t, us['dep2']) == 400)
    t.check('y el del primer club sigue igual', monto(t, us['dep']) == 500)

    # --- Promoción para un club ---
    t.rechaza_rpc('promoción de club sin club', us['dueno'], 'master_save', ('promocion', J({'name': 'Club', 'kind': 'pct', 'value': 50, 'scope': 'club', 'starts': '2020-01-01'})), 'club')
    try:
        auth_admin(t, "insert into public.platform_promos (name, kind, value, scope, starts) values ('x', 'pct', 5, 'club', current_date)")
        t.check('la base exige club en una promoción de club', False)
    except Exception as e:
        t.c.rollback()
        t.check('la base exige club en una promoción de club', 'platform_promos_club_check' in str(e))
    pid = t.rpc(us['dueno'], 'master_save', 'promocion', J({'name': 'Rosario 2027', 'kind': 'pct', 'value': 50, 'scope': 'club', 'club_id': cid2, 'starts': '2020-01-01'}))
    t.check('promoción del club y su descuento', monto(t, us['dep2']) == 200)
    t.check('la promoción del club no llega a otros', monto(t, us['otro']) == 1000 and monto(t, us['dep']) == 500)
    t.check('el beneficio nombra la promoción y el descuento', 'Rosario 2027' in t.rpc(us['dep2'], 'my_billing')['benefit'])
    p = next(x for x in t.rpc(us['dueno'], 'master_data')['promos'] if x['id'] == pid)
    t.check('la promoción guarda su club', p['scope'] == 'club' and p['club_id'] == cid2)
    t.rpc(us['dueno'], 'master_save', 'promocion', J({'id': pid, 'name': 'Rosario 2027', 'kind': 'pct', 'value': 50, 'scope': 'todos', 'starts': '2020-01-01'}))
    p = next(x for x in t.rpc(us['dueno'], 'master_data')['promos'] if x['id'] == pid)
    t.check('al pasarla a todos se suelta el club', p['scope'] == 'todos' and p['club_id'] is None)
    t.check('y llega a todos', monto(t, us['otro']) == 500)
    t.rpc(us['dueno'], 'master_delete', 'promocion', pid)

    # --- Al dejar el club pierde el beneficio ---
    auth_admin(t, "update public.memberships set status = 'desvinculado' where player_id = %s", (_id('Dep Andes'),))
    t.check('deportista desvinculado vuelve a la tarifa', monto(t, us['dep']) == 1000)
    t.check('su apoderado vinculado también', monto(t, us['apo2']) == 1000)
    auth_admin(t, "update public.memberships set status = 'suspendido' where player_id = %s", (_id('Dep Andes'),))
    t.check('suspendido sigue siendo del club', monto(t, us['dep']) == 500)

    # --- Los meses cerrados no cambian ---
    auth_admin(t, "update public.platform_settings set billing_start = date_trunc('month', current_date - interval '2 months')::date")
    auth_admin(t, "update public.accounts set created_at = date_trunc('month', current_date)::date - interval '1 month' where user_id = %s", (us['otro'],))
    t.rpc(us['otro'], 'my_billing')
    auth_admin(t, "insert into public.links (account_id, club_id, status) values (%s, %s, 'aceptada')", (us['otro'], cid))
    ch = t.rpc(us['otro'], 'my_billing')['charges']
    t.check('el mes en curso toma el descuento y el anterior no', float(ch[0]['amount']) == 500 and float(ch[1]['amount']) == 1000)

    # --- Nadie llama las funciones internas ---
    for f, a in (('_club_users', cid), ('_user_clubs', us['dep'])):
        t.rechaza(f'no se llama {f}', us['dep'], f'select * from public.{f}(%s)', (a,), 'permission denied')
    t.rechaza('no se llama _user_calc', us['dep'], 'select public._user_calc(a, current_date) from public.accounts a', (), 'permission denied')


def main():
    d = tempfile.mkdtemp(prefix='myclub-pg-')
    srv = pgserver.get_server(d)
    try:
        import psycopg2
        c = psycopg2.connect(srv.get_uri())
        preparar(c)
        c.commit()
        t = Prueba(c)
        correr(t)
        print(f'{t.ok} comprobaciones correctas, {len(t.fallos)} fallidas')
        return 1 if t.fallos else 0
    finally:
        srv.cleanup()
        shutil.rmtree(d, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
