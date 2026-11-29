"""Prueba el pago en línea de la mensualidad de My Club (migración 20261130120000_pago_myclub_mp.sql).

Usa el mismo arnés que probar_base.py. platform_mp_confirm se llama como lo hace la función myclub-webhook (clave de servicio).

Uso:  pip install pgserver psycopg2-binary  &&  python tools/probar_pago_myclub.py
"""
import shutil
import sys
import tempfile

import pgserver
import psycopg2

from probar_base import J, Prueba, preparar, rut
from probar_invitaciones import BASE, BOARD, auth_admin


def servicio(t, sql, args=()):
    """Como la clave de servicio de las funciones de borde."""
    with t.c.cursor() as q:
        try:
            q.execute("select set_config('role', 'service_role', true)")
            q.execute(sql, args)
            filas = q.fetchall() if q.description else []
            t.c.commit()
            return filas
        except Exception:
            t.c.rollback()
            raise


def servicio_rechaza(t, nombre, sql, args, texto):
    try:
        servicio(t, sql, args)
    except psycopg2.Error as e:
        msg = e.diag.message_primary or str(e)
        t.check(f'{nombre} [{msg}]', texto in msg)
        return
    t.check(nombre + ' (debió rechazarse)', False)


def correr(t):
    dueno, sub, club, club2, dep = [t.usuario(f'{n}@prueba.cl') for n in ('dueno', 'sub', 'club', 'club2', 'dep')]
    t.rpc(club, 'register_account', J({**BASE, 'type': 'club', 'name': 'Club Prueba', 'rut': rut(76086428), 'constituted': '2001-02-03', 'regNumber': '77', 'board': BOARD}))
    t.rpc(club2, 'register_account', J({**BASE, 'type': 'club', 'name': 'Club Extranjero', 'rut': rut(65000001), 'constituted': '2001-02-03', 'regNumber': '78', 'board': BOARD}))
    t.rpc(dep, 'register_account', J({**BASE, 'type': 'jugador', 'name': 'Dep Uno', 'rut': rut(13131313), 'birth': '1990-01-01'}))
    cid = t.rpc(club, 'my_state')['clubs'][0]['id']
    cid2 = [c for c in t.rpc(club2, 'my_state')['clubs'] if c['name'] == 'Club Extranjero'][0]['id']
    for quien, c in ((club, cid), (club2, cid2)):
        t.rpc(quien, 'add_sport', 'Fútbol')
        t.rpc(quien, 'club_add_members', c, 'jugador', 'Fútbol', None, J([
            {'name': f'Dep {i}', 'rut': rut((30000000 if c == cid else 31000000) + i * 7), 'birth': '2005-01-01', 'email': '', 'phone': ''} for i in range(1, 4)]))
    auth_admin(t, "insert into public.platform_admins (email, name, owner) values ('dueno@prueba.cl', 'Dueño', true)")
    auth_admin(t, "insert into public.platform_admins (email, name, perms) values ('sub@prueba.cl', 'Sub', '{cuentas}')")
    # Seis meses de cobro: el club queda inactivo (5 o más meses vencidos).
    auth_admin(t, "update public.platform_settings set billing_start = date_trunc('month', current_date - interval '6 months')::date")
    auth_admin(t, "update public.clubs set created_at = now() - interval '7 months'")
    t.rpc(dueno, 'master_save', 'pais', J({'id': cid2, 'country': 'AR'}))

    b = t.rpc(club, 'club_billing')
    per = sorted(x['period'] for x in b['charges'] if float(x['amount']) > float(x['paid']))
    t.check('siete meses por pagar de $3.000', len(per) == 7 and all(float(x['amount']) == 3000 for x in b['charges']))
    t.check('el club está inactivo', b['state'] == 'inactivo')
    t.check('el pago en línea parte apagado', b['online'] is False)
    t.rechaza_rpc('apagado no deja pagar en línea', club, 'club_mp_start', (per[:1],), 'aún no está disponible')

    # --- Solo Master con tarifas lo activa ---
    t.rechaza_rpc('un club no activa el pago en línea', club, 'master_online_pay', (True,), 'No tienes acceso')
    t.rechaza_rpc('Master sin tarifas no lo activa', sub, 'master_online_pay', (True,), 'No tienes acceso')
    t.check('el dueño lo activa', t.rpc(dueno, 'master_online_pay', True) is True)
    t.check('master_data lo muestra', t.rpc(dueno, 'master_data')['settings']['online_pay'] is True)
    t.check('el club ve el botón', t.rpc(club, 'club_billing')['online'] is True)

    # --- Validaciones al iniciar ---
    t.rechaza_rpc('un deportista no paga la mensualidad del club', dep, 'club_mp_start', (per[:1],), 'Solo la cuenta del club')
    t.rechaza_rpc('sin meses', club, 'club_mp_start', ([],), 'Elige qué meses')
    t.rechaza_rpc('mes sin saldo', club, 'club_mp_start', (['2001-01'],), 'no tiene saldo')
    t.rechaza_rpc('club en dólares no paga con Mercado Pago', club2, 'club_mp_start', ([t.rpc(club2, 'club_billing')['charges'][0]['period']],), 'solo en pesos')
    t.rechaza('anónimo no inicia pagos', None, 'select public.club_mp_start(%s)', (per[:1],), 'permission denied')
    rid = t.rpc(club, 'club_report_payment', J({'periods': per[-1:], 'method': 'Transferencia'}))
    t.rechaza_rpc('un mes con pago informado no se paga en línea', club, 'club_mp_start', (per[-1:],), 'Ya informaste')

    # --- Un club inactivo inicia el pago de cinco meses ---
    p = t.rpc(club, 'club_mp_start', per[:5])
    t.check('el monto sale de la base', p['amount'] == 15000 and p['club'] == cid)
    t.check('el título nombra los meses', p['title'].startswith('Mensualidad My Club · Club Prueba · ') and p['title'].count(',') == 4)
    t.rechaza('el club no lee los pagos en línea', club, 'select * from public.platform_mp_payments', (), 'permission denied')
    t.rechaza('el club no confirma su pago', club, 'select public.platform_mp_confirm(%s, 15000, %s)', (p['id'], '123'), 'permission denied')
    t.rechaza('anónimo no confirma pagos', None, 'select public.platform_mp_confirm(%s, 15000, %s)', (p['id'], '123'), 'permission denied')

    # --- Confirmación del aviso de Mercado Pago ---
    servicio_rechaza(t, 'monto distinto no se confirma', 'select public.platform_mp_confirm(%s, 14999, %s)', (p['id'], '111'), 'no coincide')
    servicio_rechaza(t, 'referencia rara no se confirma', 'select public.platform_mp_confirm(%s, 15000, %s)', (p['id'], "1'; drop"), 'no válida')
    t.check('confirma el pago', servicio(t, 'select public.platform_mp_confirm(%s, 15000, %s)', (p['id'], '111'))[0][0] == p['id'])
    b = t.rpc(club, 'club_billing')
    pagados = {x['period'] for x in b['charges'] if float(x['paid']) >= float(x['amount'])}
    t.check('los cinco meses quedan pagados', set(per[:5]) <= pagados and per[5] not in pagados)
    t.check('el club vuelve a estar activo', b['state'] == 'activo' and b['owed'] == 1)
    movs = [m for m in t.rpc(dueno, 'master_data')['moves'] if (m['description'] or '').startswith('Mercado Pago')]
    t.check('Ingresos y egresos muestra cinco ingresos de Mercado Pago', len(movs) == 5 and sum(float(m['amount']) for m in movs) == 15000)
    t.check('los ingresos quedan a nombre de Mercado Pago', all(m['created_by'] == 'Mercado Pago' and m['category'] == 'Pago de club' for m in movs))
    t.check('el club recibe un aviso', t.como(club, "select count(*) from public.notifications where text like 'Recibimos el pago%%'")[0][0] == 1)

    # --- Avisos repetidos no duplican ---
    t.check('el mismo aviso otra vez no hace nada', servicio(t, 'select public.platform_mp_confirm(%s, 15000, %s)', (p['id'], '111'))[0][0] is None)
    p2 = t.rpc(club, 'club_mp_start', per[5:6])
    t.check('un pago de Mercado Pago no sirve para otro cobro', servicio(t, 'select public.platform_mp_confirm(%s, 3000, %s)', (p2['id'], '111'))[0][0] is None)
    t.check('sin ingresos duplicados', len([m for m in t.rpc(dueno, 'master_data')['moves'] if (m['description'] or '').startswith('Mercado Pago')]) == 5)

    # --- Si el mes se pagó por otra vía mientras tanto, queda como saldo a favor ---
    t.rpc(dueno, 'master_save', 'movimiento', J({'kind': 'ingreso', 'amount': 3000, 'currency': 'CLP', 'category': 'Pago de club', 'club_id': cid, 'period': per[5]}))
    servicio(t, 'select public.platform_mp_confirm(%s, 3000, %s)', (p2['id'], '222'))
    t.check('queda como saldo a favor', any('saldo a favor' in (m['description'] or '') and float(m['amount']) == 3000 for m in t.rpc(dueno, 'master_data')['moves']))

    # --- Apagado otra vez, ya no se inicia ---
    t.rpc(dueno, 'master_online_pay', False)
    t.rechaza_rpc('apagado otra vez no deja pagar', club, 'club_mp_start', (per[-1:],), 'aún no está disponible')
    t.rpc(dueno, 'master_save', 'reporte', J({'id': rid, 'ok': True}))
    t.check('la transferencia informada sigue funcionando', t.rpc(club, 'club_billing')['owed'] == 0)


def main():
    d = tempfile.mkdtemp(prefix='myclub-pg-')
    srv = pgserver.get_server(d)
    try:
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
