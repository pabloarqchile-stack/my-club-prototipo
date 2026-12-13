"""Prueba el apoderado en la carga masiva de deportistas (migración 20261213120000_apoderado_en_carga.sql).

Usa el mismo arnés que probar_base.py y simula el envío de invitar-socios como probar_invitaciones.py.

Uso:  pip install pgserver psycopg2-binary  &&  python tools/probar_apoderado_carga.py
"""
import shutil
import sys
import tempfile

import pgserver
import psycopg2

from probar_base import J, Prueba, preparar, rut
from probar_invitaciones import BASE, BOARD, auth_admin, enviar


def correr(t):
    auth_admin(t, "create or replace function public._today() returns date language sql stable as $$ select date '2026-12-13' $$")
    club, club2, apo_viejo, dep = [t.usuario(f'{n}@prueba.cl') for n in ('club', 'club2', 'apo.viejo', 'dep')]
    t.rpc(club, 'register_account', J({**BASE, 'type': 'club', 'name': 'Club Prueba', 'rut': rut(76086428), 'constituted': '2001-02-03', 'regNumber': '77', 'board': BOARD}))
    t.rpc(club2, 'register_account', J({**BASE, 'type': 'club', 'name': 'Club Dos', 'rut': rut(65000001), 'constituted': '2001-02-03', 'regNumber': '78', 'board': BOARD}))
    t.rpc(apo_viejo, 'register_account', J({**BASE, 'type': 'apoderado', 'name': 'Rosa Antigua', 'rut': rut(9876543)}))
    t.rpc(dep, 'register_account', J({**BASE, 'type': 'jugador', 'name': 'Dep Adulto', 'rut': rut(13131313), 'birth': '1990-01-01'}))
    cid = t.rpc(club, 'my_state')['clubs'][0]['id']
    cid2 = [c for c in t.rpc(club2, 'my_state')['clubs'] if c['name'] == 'Club Dos'][0]['id']
    for u in (club, club2):
        t.rpc(u, 'add_sport', 'Fútbol')
    add = lambda rows, quien=club, c=cid: t.rpc(quien, 'club_add_members', c, 'jugador', 'Fútbol', None, J(rows))
    no = lambda nombre, rows, texto, quien=club, c=cid: t.rechaza_rpc(nombre, quien, 'club_add_members', (c, 'jugador', 'Fútbol', None, J(rows)), texto)
    fila = lambda n, r, birth, **x: {'name': n, 'rut': rut(r), 'birth': birth, 'email': '', 'phone': '', **x}
    G = lambda n, e, ph='': {'gname': n, 'gemail': e, 'gphone': ph}

    # --- Menores de 14: apoderado obligatorio ---
    no('menor de 14 sin apoderado', [fila('Nico Chico', 30000001, '2015-01-01')], 'menores de 14')
    no('menor de 14 con solo nombre de apoderado', [fila('Nico Chico', 30000001, '2015-01-01', gname='Papá')], 'email del apoderado')
    no('apoderado sin nombre', [fila('Nico Chico', 30000001, '2015-01-01', gemail='papa@prueba.cl')], 'nombre del apoderado')
    no('email de apoderado inválido', [fila('Nico Chico', 30000001, '2015-01-01', **G('Papá Chico', 'papa@'))], 'no es válido')
    no('teléfono de apoderado inválido', [fila('Nico Chico', 30000001, '2015-01-01', **G('Papá Chico', 'papa@prueba.cl', '123'))], 'teléfono del apoderado')
    no('mismo email que el deportista', [fila('Nico Chico', 30000001, '2015-01-01', email='papa@prueba.cl', **G('Papá Chico', 'papa@prueba.cl'))], 'distintos')
    no('apoderado con email de otro deportista de la planilla', [fila('Ana Mayor', 30000002, '2008-01-01', email='ana@prueba.cl'), fila('Nico Chico', 30000001, '2015-01-01', **G('Papá', 'ana@prueba.cl'))], 'deportista de la planilla')
    no('deportista con email del apoderado de otra fila', [fila('Nico Chico', 30000001, '2015-01-01', **G('Papá', 'ana@prueba.cl')), fila('Ana Mayor', 30000002, '2008-01-01', email='ana@prueba.cl')], 'apoderado de otra fila')
    no('apoderado con cuenta de otro tipo', [fila('Nico Chico', 30000001, '2015-01-01', **G('Papá', 'dep@prueba.cl'))], 'otro tipo de cuenta')
    t.check('nada quedó a medias', not any(p['name'] == 'Nico Chico' for p in t.rpc(club, 'my_state')['players']))
    t.check('justo 14 años no exige apoderado', add([fila('Cumple Hoy', 30000003, '2012-12-13')])['added'] == 1)

    # --- Carga con apoderados: hermanos, apoderado opcional y apoderado que ya tiene cuenta ---
    r = add([
        fila('Nico Chico', 30000001, '2015-01-01', **G('Pablo Chico', 'Papa@Prueba.cl', '+56 9 8765 4321')),
        fila('Sofi Chico', 30000004, '2017-06-01', **G('Pablo Chico', 'papa@prueba.cl')),
        fila('Ana Mayor', 30000002, '2008-01-01', email='ana@prueba.cl', phone='+56911112222', **G('Marta Mayor', 'marta@prueba.cl')),
        fila('Leo Solo', 30000005, '2009-01-01', email='leo@prueba.cl'),
        fila('Tito Rosa', 30000006, '2016-01-01', **G('Rosa Antigua', 'apo.viejo@prueba.cl')),
    ])
    t.check('cinco deportistas', r['added'] == 5)
    t.check('dos apoderados nuevos (hermanos comparten)', r['guardians'] == 2)
    t.check('un apoderado existente vinculado al tiro', r['linked'] == 1)
    t.check('cuatro invitaciones: 2 deportistas con email y 2 apoderados', len(r['invites']) == 4)
    st = t.rpc(club, 'my_state')
    ivs = {i['email']: i for i in st['invites']}
    names = {p['id']: p['name'] for p in st['players']}
    t.check('invitación de apoderado con sus dos hijos', sorted(names[x] for x in ivs['papa@prueba.cl']['player_ids']) == ['Nico Chico', 'Sofi Chico'])
    t.check('email del apoderado en minúsculas', ivs['papa@prueba.cl']['kind'] == 'apoderado' and ivs['papa@prueba.cl']['phone'] == '+56 9 8765 4321')
    t.check('apoderado sin teléfono se invita igual', ivs['marta@prueba.cl']['phone'] is None)
    t.check('deportista sin apoderado (mayor de 14) se invita', 'leo@prueba.cl' in ivs)
    vie = t.rpc(apo_viejo, 'my_state')
    t.check('apoderado existente ve a su pupilo', any(l['playerName'] == 'Tito Rosa' and l['status'] == 'aceptada' for l in vie['guardian_links']))
    t.check('apoderado existente ve sus datos', any(p['name'] == 'Tito Rosa' for p in vie['players']))
    t.check('apoderado existente recibe aviso', any('te registró como apoderado de Tito Rosa' in n['text'] for n in vie['notifications']))
    t.check('el club lista al apoderado existente', any(g['name'] == 'Rosa Antigua' and 'Tito Rosa' in g['kids'] for g in t.rpc(club, 'club_guardians')))

    # --- Otra planilla con el mismo apoderado: se suma a su invitación abierta ---
    r2 = add([fila('Mili Chico', 30000007, '2018-01-01', **G('Pablo Chico', 'papa@prueba.cl'))])
    t.check('no crea otra invitación', r2['invites'] == [] and r2['guardians'] == 0)
    ivs = {i['email']: i for i in t.rpc(club, 'my_state')['invites']}
    t.check('se suma a la invitación abierta', len(ivs['papa@prueba.cl']['player_ids']) == 3)
    no('otro club no usa la invitación de este apoderado', [fila('Otro Niño', 30000008, '2016-01-01', **G('Pablo Chico', 'papa@prueba.cl'))], 'invitación pendiente', quien=club2, c=cid2)
    no('apoderado con invitación abierta de otro tipo', [fila('Otro Niño', 30000008, '2016-01-01', **G('Leo', 'leo@prueba.cl'))], 'invitación pendiente')

    # --- Envío y activación ---
    users = enviar(t, club, r['invites'])
    t.check('correos enviados a deportistas y apoderados', set(users) == {'papa@prueba.cl', 'marta@prueba.cl', 'ana@prueba.cl', 'leo@prueba.cl'})
    a_uid = users['ana@prueba.cl']
    t.rpc(a_uid, 'accept_invite', J({'confirm': True, 'consent': True}))
    info = t.rpc(users['papa@prueba.cl'], 'invite_info')
    t.check('el apoderado ve a quiénes representa', info['kind'] == 'apoderado' and info['kids'] == ['Mili Chico', 'Nico Chico', 'Sofi Chico'])
    p_uid = users['papa@prueba.cl']
    t.check('apoderado activa su cuenta', t.rpc(p_uid, 'accept_invite', J({'confirm': True, 'consent': True, 'rut': rut(11111112)}))['publicId'].startswith('A'))
    st = t.rpc(p_uid, 'my_state')
    t.check('queda vinculado con sus tres pupilos', sorted(l['playerName'] for l in st['guardian_links'] if l['status'] == 'aceptada') == ['Mili Chico', 'Nico Chico', 'Sofi Chico'])
    t.check('ve las fichas de sus pupilos sin cuenta propia', {'Nico Chico', 'Sofi Chico', 'Mili Chico'} <= {p['name'] for p in st['players']})
    t.check('ve sus membresías en el club', sum(1 for m in st['memberships'] if m['club_id'] == cid) == 3)
    t.check('queda vinculado al club', any(l['club_id'] == cid and l['status'] == 'aceptada' for l in st['links']))
    m_uid = users['marta@prueba.cl']
    t.rpc(m_uid, 'accept_invite', J({'confirm': True, 'consent': True, 'rut': rut(11111113)}))
    t.check('la deportista con cuenta ve a su apoderada', any(l['guardianName'] == 'Marta Mayor' and l['status'] == 'aceptada' for l in t.rpc(a_uid, 'my_state')['guardian_links']))
    t.check('la deportista recibe aviso', any('quedó vinculado como tu apoderado' in n['text'] for n in t.rpc(a_uid, 'my_state')['notifications']))
    t.check('la apoderada ve a su pupila', any(l['playerName'] == 'Ana Mayor' for l in t.rpc(m_uid, 'my_state')['guardian_links']))
    kids = {g['name']: g['kids'] for g in t.rpc(club, 'club_guardians')}
    t.check('el club ve apoderados con sus pupilos', sorted(kids.get('Pablo Chico', [])) == ['Mili Chico', 'Nico Chico', 'Sofi Chico'])
    t.rpc(p_uid, 'remove_guardian', [l for l in st['guardian_links'] if l['playerName'] == 'Mili Chico'][0]['id'])
    t.check('el apoderado puede quitar un vínculo', not any(l['playerName'] == 'Mili Chico' for l in t.rpc(p_uid, 'my_state')['guardian_links']))

    # --- Rechazo del apoderado: avisa al club qué pupilos revisar ---
    r3 = add([fila('Juan Nuevo', 30000009, '2016-01-01', **G('Falso Apo', 'falso@prueba.cl'))])
    f_uid = enviar(t, club, r3['invites'])['falso@prueba.cl']
    t.rpc(f_uid, 'reject_invite')
    st = t.rpc(club, 'my_state')
    t.check('el pupilo sigue en el club', any(p['name'] == 'Juan Nuevo' for p in st['players']))
    t.check('aviso pide revisar su apoderado', any('Revisa el apoderado de Juan Nuevo' in n['text'] for n in st['notifications']))

    # --- Planillas sin columnas de apoderado (mayores de 14) siguen funcionando ---
    t.check('planilla antigua de adultos', add([fila('Adulto Viejo', 30000010, '1999-01-01')])['added'] == 1)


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
