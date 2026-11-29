"""Prueba la deuda y el % de descuento de la carga masiva (migración 20261129120000_carga_deudas.sql).

Usa el mismo arnés que probar_base.py. Para simular el mes siguiente reemplaza public._today().

Uso:  pip install pgserver psycopg2-binary  &&  python tools/probar_carga.py
"""
import datetime
import shutil
import sys
import tempfile

import pgserver
import psycopg2

from probar_base import J, Prueba, preparar, rut
from probar_invitaciones import BASE, BOARD, auth_admin


def fijar_hoy(t, d):
    auth_admin(t, f"create or replace function public._today() returns date language sql stable as $$ select date '{d}' $$")


def correr(t):
    club, ent = [t.usuario(f'{n}@prueba.cl') for n in ('club', 'ent')]
    t.rpc(club, 'register_account', J({**BASE, 'type': 'club', 'name': 'Club Prueba', 'rut': rut(76086428), 'constituted': '2001-02-03', 'regNumber': '77', 'board': BOARD}))
    t.rpc(ent, 'register_account', J({**BASE, 'type': 'entrenador', 'name': 'Ent Uno', 'rut': rut(22222223)}))
    cid = t.rpc(club, 'my_state')['clubs'][0]['id']
    t.rpc(club, 'add_sport', 'Fútbol')
    tm = t.rpc(club, 'add_team', J({'sport': 'Fútbol', 'name': 'Adulto', 'category': 'Adulto', 'sex': 'Mixto'}))
    t.como(club, 'select public.set_team_fee(%s::uuid[], 20000)', ([tm],))

    hoy = datetime.date(2026, 11, 28)
    fijar_hoy(t, hoy)
    fila = lambda n, r, **x: {'name': n, 'rut': rut(r), 'birth': '2000-01-01', 'email': '', 'phone': '', **x}
    add = lambda quien, rows, team=tm: t.rpc(quien, 'club_add_members', cid, 'jugador', 'Fútbol', team, J(rows))

    # --- Validaciones ---
    t.rechaza_rpc('deuda con letras', club, 'club_add_members', (cid, 'jugador', 'Fútbol', tm, J([fila('Malo Uno', 30000001, debt='mucho', fromNext=True)])), 'deuda')
    t.rechaza_rpc('deuda negativa', club, 'club_add_members', (cid, 'jugador', 'Fútbol', tm, J([fila('Malo Dos', 30000002, debt='-5', fromNext=True)])), 'deuda')
    t.rechaza_rpc('descuento sobre 100', club, 'club_add_members', (cid, 'jugador', 'Fútbol', tm, J([fila('Malo Tres', 30000003, pct=120, fromNext=True)])), '0 a 100%')
    t.rechaza_rpc('descuento con texto', club, 'club_add_members', (cid, 'jugador', 'Fútbol', tm, J([fila('Malo Cuatro', 30000004, pct='x', fromNext=True)])), '0 a 100%')
    t.check('una fila mala no deja nada a medias', not any(p['name'].startswith('Malo') for p in t.rpc(club, 'my_state')['players']))

    # --- Carga con deuda y descuento ---
    r = add(club, [fila('Ana Deuda', 30000010, debt=45000, pct=0, fromNext=True),
                   fila('Beto Beca', 30000011, debt=0, pct=50, fromNext=True),
                   fila('Caro Ambas', 30000012, debt=12000, pct=12.5, fromNext=True),
                   fila('Dani Nada', 30000013, fromNext=True)])
    t.check('agrega los cuatro', r['added'] == 4)
    st = t.rpc(club, 'my_state')
    pid = {p['name']: p['id'] for p in st['players']}
    def dato(kind, rid):
        f = t.como(club, 'select data from public.records where kind = %s and id = %s', (kind, rid))
        return f[0][0] if f else None
    d = dato('charges', 'deuda_' + pid['Ana Deuda'])
    t.check('la deuda queda como cobro pendiente', d and d['amount'] == 45000 and d['status'] == 'pendiente' and d['kind'] == 'extraordinaria')
    t.check('la deuda vence el día de la carga', d['due'] == hoy.isoformat() and d['concept'] == 'Deuda al 28-11-2026')
    t.check('la deuda admite pago parcial', d['partial'] is True and d['teamId'] == tm)
    t.check('sin deuda no hay cobro', dato('charges', 'deuda_' + pid['Beto Beca']) is None)
    fr = dato('feeRules', f"fee_{cid}_{pid['Beto Beca']}")
    t.check('el descuento queda en su regla de mensualidad', fr['benefit'] == 'Descuento' and fr['mode'] == 'pct' and float(fr['value']) == 50)
    t.check('la mensualidad parte el mes siguiente', fr['from'] == '2026-12')
    t.check('sin descuento también parte el mes siguiente', dato('feeRules', f"fee_{cid}_{pid['Dani Nada']}")['from'] == '2026-12')
    t.check('el deportista ve su deuda', t.como(club, "select count(*) from public.records where kind = 'charges' and player_id = %s", (pid['Caro Ambas'],))[0][0] == 1)

    # --- Mes de la carga: no se cobra mensualidad a los cargados ---
    t.rpc(club, 'run_monthly')
    men = lambda p, per: dato('charges', f'men_{tm}_{p}_{per}')
    t.check('noviembre: sin mensualidad para Ana', men(pid['Ana Deuda'], '2026-11') is None)
    t.check('noviembre: sin mensualidad para Dani', men(pid['Dani Nada'], '2026-11') is None)
    estado = t.rpc(club, 'my_fee_months')
    t.check('la deuda no cambia el estado del deportista', all(v == 0 for v in estado.values()) or estado == {})

    # --- Mes siguiente: mensualidad con descuento ---
    fijar_hoy(t, datetime.date(2026, 12, 3))
    t.rpc(club, 'run_monthly')
    t.check('diciembre: Ana paga la mensualidad completa', men(pid['Ana Deuda'], '2026-12')['amount'] == 20000)
    t.check('diciembre: Beto paga con 50% de descuento', men(pid['Beto Beca'], '2026-12')['amount'] == 10000)
    t.check('diciembre: Caro paga con 12,5% de descuento', men(pid['Caro Ambas'], '2026-12')['amount'] == 17500)
    t.check('diciembre: Dani paga la mensualidad completa', men(pid['Dani Nada'], '2026-12')['amount'] == 20000)
    t.check('la deuda sigue pendiente', dato('charges', 'deuda_' + pid['Ana Deuda'])['status'] == 'pendiente')

    # --- Sin categoría: no hay mensualidad hasta que se asigne una ---
    add(club, [fila('Eli Sin Cat', 30000014, debt=5000, fromNext=True)], team=None)
    eli = next(p['id'] for p in t.rpc(club, 'my_state')['players'] if p['name'] == 'Eli Sin Cat')
    t.check('sin categoría también guarda la deuda', dato('charges', 'deuda_' + eli)['amount'] == 5000)
    t.check('sin categoría la regla parte en enero', dato('feeRules', f'fee_{cid}_{eli}')['from'] == '2027-01')

    # --- De a uno (sin carga masiva): sin regla ni deuda, se cobra el mes en curso ---
    add(club, [fila('Fede Uno', 30000015)])
    fede = next(p['id'] for p in t.rpc(club, 'my_state')['players'] if p['name'] == 'Fede Uno')
    t.check('de a uno no crea regla', dato('feeRules', f'fee_{cid}_{fede}') is None)
    t.rpc(club, 'run_monthly')
    t.check('de a uno paga el mes en curso', men(fede, '2026-12')['amount'] == 20000)

    # --- Solo quien maneja las finanzas carga deudas y descuentos ---
    t.rpc(club, 'resolve_link', t.rpc(ent, 'request_link', cid), True)
    t.rechaza_rpc('un entrenador no carga deudas', ent, 'club_add_members', (cid, 'jugador', None, tm, J([fila('Gabi Ent', 30000016, debt=1000, fromNext=True)])), 'solo el club')
    t.rechaza_rpc('un entrenador no carga descuentos', ent, 'club_add_members', (cid, 'jugador', None, tm, J([fila('Gabi Ent', 30000016, pct=10, fromNext=True)])), 'solo el club')
    t.check('un entrenador inscribe sin deuda ni descuento', t.rpc(ent, 'club_add_members', cid, 'jugador', None, tm, J([fila('Gabi Ent', 30000016)]))['added'] == 1)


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
