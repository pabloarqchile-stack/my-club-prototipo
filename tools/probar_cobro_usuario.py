"""Prueba el cobro de My Club por usuario (migración 20261211120000_cobro_por_usuario.sql).

Cada cuenta paga $1.000 al mes en Chile o US$ 1 fuera de Chile. El club paga por su cuenta y por cada directivo activo;
el directivo no paga aparte y tiene el estado del club. El deportista cuyos clubes no cobran mensualidad queda exento.
Estados: 0-1 meses vencidos hábil, 2 en revisión, 3 o más inhabilitado.

Uso:  pip install pgserver psycopg2-binary  &&  python tools/probar_cobro_usuario.py
"""
import shutil
import sys
import tempfile

import pgserver

from probar_base import J, Prueba, preparar, rut
from probar_invitaciones import BASE, BOARD, auth_admin


def meses_atras(t, uid, n):
    """La cuenta existe desde hace n meses y el cobro también."""
    auth_admin(t, "update public.accounts set created_at = date_trunc('month', current_date)::date - make_interval(months => %s) where user_id = %s", (n, uid))


def correr(t):
    dueno, club, dep, dep2, dep3, apo, ent, prov, fed = [t.usuario(f'{n}@prueba.cl') for n in ('dueno', 'club', 'dep', 'dep2', 'dep3', 'apo', 'ent', 'prov', 'fed')]
    t.rpc(club, 'register_account', J({**BASE, 'type': 'club', 'name': 'Club Prueba', 'rut': rut(76086428), 'constituted': '2001-02-03', 'regNumber': '77', 'board': BOARD}))
    t.rpc(dep, 'register_account', J({**BASE, 'type': 'jugador', 'name': 'Dep Club Gratis', 'rut': rut(13131313), 'birth': '1990-01-01'}))
    t.rpc(dep2, 'register_account', J({**BASE, 'type': 'jugador', 'name': 'Dep Sin Club', 'rut': rut(14141414), 'birth': '1991-01-01'}))
    t.rpc(dep3, 'register_account', J({**BASE, 'type': 'jugador', 'name': 'Dep Extranjero', 'rut': rut(15151515), 'birth': '1992-01-01'}))
    t.rpc(apo, 'register_account', J({**BASE, 'type': 'apoderado', 'name': 'Apo Uno', 'rut': rut(16161616)}))
    t.rpc(ent, 'register_account', J({**BASE, 'type': 'entrenador', 'name': 'Ent Uno', 'rut': rut(17171717)}))
    t.rpc(prov, 'register_account', J({**BASE, 'type': 'proveedor', 'name': 'Prov Uno', 'rut': rut(18181818), 'cat': 'Alimentación'}))
    t.rpc(fed, 'register_account', J({**BASE, 'type': 'federacion', 'name': 'Fed Fútbol', 'rut': rut(19191919), 'sport': 'Fútbol'}))
    auth_admin(t, "insert into public.platform_admins (email, name, owner) values ('dueno@prueba.cl', 'Dueño', true)")
    cid = t.rpc(club, 'my_state')['clubs'][0]['id']
    t.rpc(club, 'add_sport', 'Fútbol')
    team = t.rpc(club, 'add_team', J({'sport': 'Fútbol', 'name': 'Adulto', 'category': 'Adulto', 'sex': 'Mixto'}))
    auth_admin(t, """insert into public.memberships (player_id, club_id, team_id, sport, status)
                     select p.id, %s, %s, 'Fútbol', 'habil' from public.players p where p.account_id = %s""", (cid, team, dep))

    # --- Al aplicar la migración nadie debe meses anteriores ---
    for u in (club, dep2, apo, ent, prov, fed):
        b = t.rpc(u, 'my_billing')
        t.check(f'{u}: parte hábil y sin deuda', b['state'] == 'habil' and b['owed'] == 0)
    t.rechaza('anónimo no llama my_billing', None, 'select public.my_billing()', (), 'permission denied')

    # --- Todos pagan $1.000; el deportista de un club sin mensualidad queda exento ---
    auth_admin(t, "update public.platform_settings set billing_start = date_trunc('month', current_date - interval '12 months')::date")
    for u in (club, dep, dep2, dep3, apo, ent, prov, fed):
        meses_atras(t, u, 1)
    for nom, u in (('club', club), ('apoderado', apo), ('entrenador', ent), ('proveedor', prov), ('federación', fed), ('deportista sin club', dep2)):
        b = t.rpc(u, 'my_billing')
        t.check(f'{nom} paga $1.000 al mes', len(b['charges']) == 2 and all(float(c['amount']) == 1000 and c['currency'] == 'CLP' for c in b['charges']))
        t.check(f'{nom} con 1 mes vencido sigue hábil', b['owed'] == 1 and b['state'] == 'habil')
    b = t.rpc(dep, 'my_billing')
    t.check('deportista de club sin mensualidad: exento', b['exempt'] is True and all(float(c['amount']) == 0 for c in b['charges']) and b['state'] == 'habil')

    # --- Si el club empieza a cobrar mensualidad, el deportista paga desde el mes en curso ---
    t.como(club, 'select public.set_team_fee(%s::uuid[], 20000)', ([team],))
    b = t.rpc(dep, 'my_billing')
    t.check('club que cobra: el deportista ya no está exento', b['exempt'] is False and float(b['charges'][0]['amount']) == 1000)
    t.check('los meses cerrados no cambian', float(b['charges'][1]['amount']) == 0 and b['owed'] == 0)
    t.check('master ve que el club cobra mensualidad', next(c for c in t.rpc(dueno, 'master_data')['clubs'] if c['id'] == cid)['fee'] is True)
    t.como(club, 'select public.set_team_fee(%s::uuid[], 0)', ([team],))
    t.check('vuelve a quedar exento', t.rpc(dep, 'my_billing')['exempt'] is True)

    # --- El club paga $1.000 por cada usuario con su perfil (su cuenta y cada directivo); el directivo no paga aparte ---
    dir1, dir2 = t.usuario('dir1@prueba.cl'), t.usuario('dir2@prueba.cl')
    for i, d in ((1, dir1), (2, dir2)):
        r = rut(18000000 + i)
        t.rpc(club, 'save_director', J({'name': f'Directivo {i}', 'rut': r, 'cargo': 'Tesorero', 'email': f'dir{i}@prueba.cl', 'perms': ['finanzas']}))
        t.rpc(d, 'register_account', J({**BASE, 'type': 'dirigente', 'rut': r, 'name': f'Directivo {i}'}))
    b = t.rpc(club, 'my_billing')
    t.check('club con 2 directivos paga 3 usuarios: $3.000 este mes', b['users'] == 3 and float(b['charges'][0]['amount']) == 3000 and b['charges'][0]['users'] == 3)
    t.check('el mes cerrado queda como se cobró', float(b['charges'][1]['amount']) == 1000)
    b = t.rpc(dir1, 'my_billing')
    t.check('el directivo no paga aparte: lo paga el club', b['covered'] is True and b['payerName'] == 'Club Prueba' and float(b['charges'][0]['amount']) == 3000)
    t.check('master ve quién paga al directivo', next(a for a in t.rpc(dueno, 'master_data')['accounts'] if a['id'] == str(dir1))['payer'] == str(club))
    t.rechaza_rpc('el directivo no cambia el país del club', dir1, 'set_my_country', ('AR',), 'cuenta del club')

    # --- Fuera de Chile se paga en dólares ---
    t.rechaza_rpc('país inválido', dep3, 'set_my_country', ('Chile',), 'país')
    b = t.rpc(dep3, 'set_my_country', 'ar')
    t.check('el mes en curso pasa a US$ 1', b['country'] == 'AR' and b['currency'] == 'USD' and b['charges'][0]['currency'] == 'USD' and float(b['charges'][0]['amount']) == 1)
    t.check('el mes cerrado queda en pesos', b['charges'][1]['currency'] == 'CLP')
    t.rpc(dueno, 'master_save', 'pais', J({'account': str(prov), 'country': 'US'}))
    t.check('Master cambia el país de una cuenta', t.rpc(prov, 'my_billing')['currency'] == 'USD')
    t.rpc(dueno, 'master_save', 'tarifas', J({'price_clp': 1000, 'price_usd': 1.25}))
    t.check('la tarifa en dólares se aplica al mes en curso', float(t.rpc(dep3, 'my_billing')['charges'][0]['amount']) == 1.25)
    t.rpc(dueno, 'master_save', 'tarifas', J({'price_clp': 1000, 'price_usd': 1}))

    # --- Promociones y descuentos ---
    pr = t.rpc(dueno, 'master_save', 'promocion', J({'name': 'Mitad', 'kind': 'pct', 'value': 50, 'scope': 'CL', 'starts': '2020-01-01'}))
    t.check('promoción para Chile: $500', float(t.rpc(apo, 'my_billing')['charges'][0]['amount']) == 500)
    t.check('la promoción de Chile no toca dólares', float(t.rpc(dep3, 'my_billing')['charges'][0]['amount']) == 1)
    t.rpc(dueno, 'master_delete', 'promocion', pr)
    t.rpc(dueno, 'master_save', 'descuento', J({'club_id': cid, 'kind': 'pct', 'value': 100, 'starts': '2020-01-01'}))
    t.check('descuento del club se aplica a la cuenta del club', float(t.rpc(club, 'my_billing')['charges'][0]['amount']) == 0)
    t.check('y no a otras cuentas', float(t.rpc(apo, 'my_billing')['charges'][0]['amount']) == 1000)
    auth_admin(t, 'delete from public.platform_discounts')

    # --- El directivo tiene el estado del club; un pago del directivo abona a la cuenta del club ---
    meses_atras(t, club, 3)
    t.check('club con 3 meses vencidos: inhabilitado', t.rpc(club, 'my_billing')['state'] == 'inhabilitado')
    t.check('su directivo también queda inhabilitado', t.rpc(dir1, 'my_billing')['state'] == 'inhabilitado')
    mov = {'up': [{'kind': 'movements', 'id': 'mvx', 'data': {'id': 'mvx', 'clubId': cid, 'type': 'ingreso', 'amount': 1}}]}
    t.rechaza_rpc('el directivo inhabilitado no cambia datos', dir1, 'save_records', (J(mov),), 'inhabilitad')
    per = [c['period'] for c in t.rpc(dir1, 'my_billing')['charges'] if float(c['amount']) > float(c['paid'])]
    t.rpc(dir1, 'my_report_payment', J({'periods': per, 'method': 'Transferencia'}))
    t.check('al informar el directivo, el club queda hábil', t.rpc(club, 'my_billing')['state'] == 'habil' and t.rpc(dir1, 'my_billing')['state'] == 'habil')
    rep = next(r for r in t.rpc(dueno, 'master_data')['reports'] if r['status'] == 'pendiente' and r['account_id'] == str(club))
    t.check('el pago queda a nombre del club', float(rep['amount']) == 6000)
    t.rpc(club, 'save_director', J({'id': t.rpc(club, 'my_state')['directors'][1]['id'], 'name': 'Directivo 2', 'rut': rut(18000002), 'cargo': 'Tesorero',
                                    'email': 'dir2@prueba.cl', 'perms': ['finanzas'], 'active': False}))
    b = t.rpc(dir2, 'my_billing')
    t.check('directivo desactivado paga su propia cuota', b['covered'] is False and b['users'] == 1)
    t.check('y el club deja de pagarlo', t.rpc(club, 'my_billing')['users'] == 2)

    # --- Estados: 2 meses en revisión, 3 inhabilitado ---
    meses_atras(t, apo, 2)
    b = t.rpc(apo, 'my_billing')
    t.check('2 meses vencidos: en revisión', b['owed'] == 2 and b['state'] == 'revision')
    t.check('en revisión sigue operativo', t.rpc(apo, 'register_kid', J({'name': 'Hijo Uno', 'rut': rut(25252525), 'birth': '2015-01-01', 'sex': 'M'})) is not None)
    meses_atras(t, apo, 3)
    b = t.rpc(apo, 'my_billing')
    t.check('3 meses vencidos: inhabilitado', b['owed'] == 3 and b['state'] == 'inhabilitado')
    t.rechaza_rpc('inhabilitado no registra hijos', apo, 'register_kid', (J({'name': 'Hijo Dos', 'rut': rut(26262626), 'birth': '2016-01-01', 'sex': 'F'}),), 'inhabilitada')
    t.check('inhabilitado sigue viendo su cuenta', t.rpc(apo, 'my_state')['account']['type'] == 'apoderado')
    per = [c['period'] for c in b['charges'] if float(c['amount']) > float(c['paid'])]
    t.rechaza_rpc('no mezcla meses en pesos y dólares', dep3, 'my_report_payment', (J({'periods': [c['period'] for c in t.rpc(dep3, 'my_billing')['charges']]}),), 'por separado')
    t.rpc(apo, 'my_report_payment', J({'periods': per, 'method': 'Link de pago'}))
    b = t.rpc(apo, 'my_billing')
    t.check('al informar el pago queda hábil de inmediato', b['state'] == 'habil' and b['owed'] == 0)
    t.check('y puede volver a usar todo', t.rpc(apo, 'register_kid', J({'name': 'Hijo Dos', 'rut': rut(26262626), 'birth': '2016-01-01', 'sex': 'F'})) is not None)

    # --- Una cuenta inhabilitada puede eliminarse (exigencia de las tiendas) ---
    meses_atras(t, ent, 5)
    t.check('entrenador inhabilitado', t.rpc(ent, 'my_billing')['state'] == 'inhabilitado')
    t.rpc(ent, 'delete_my_account')
    t.check('se elimina su cuenta', not any(a['id'] == str(ent) for a in t.rpc(dueno, 'master_data')['accounts']))

    # --- Nadie lee ni escribe cobros ajenos ---
    t.rechaza('no se leen cobros directo', apo, 'select * from public.user_charges', (), 'permission denied')
    t.rechaza('no se cambia el país directo', apo, "update public.accounts set country = 'AR'", (), 'permission denied')
    t.rechaza('no se llama _user_bill', apo, 'select public._user_bill(null)', (), 'permission denied')
    t.rechaza('no se llama _user_apply', apo, "select public._user_apply(%s, array[current_date], 'CLP', 1, 'x', 'x')", (apo,), 'permission denied')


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
