-- My Club · Apoderado en la carga masiva de deportistas
-- La planilla de deportistas trae Apoderado, Fono apoderado (WhatsApp) y Email apoderado. Al subirla, cada deportista
-- con email y cada apoderado reciben un correo para crear su clave (invitar-socios). El apoderado es obligatorio bajo
-- 14 años y opcional desde los 14. Al activar su cuenta, el apoderado queda vinculado con sus pupilos
-- (guardian_links aceptada); si ya era apoderado en My Club, el vínculo se crea al subir la planilla.
-- Los hermanos con el mismo email de apoderado comparten una sola invitación (club_invites.player_ids).
-- Lo que el club dejó en blanco (RUT del apoderado, teléfonos) lo completa cada persona al entrar.

begin;

alter table public.club_invites add column player_ids uuid[] not null default '{}';

create or replace function public.club_add_members(p_club uuid, p_kind text, p_sport text, p_team uuid, p_rows jsonb) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  c clubs; tm teams; r jsonb; i int := 0; nm text; v_rut text; bd date; mail text; ph text;
  pl uuid; inv uuid; debt bigint; pct numeric; hoy date := public._today(); sig text := to_char(public._today() + interval '1 month', 'YYYY-MM'); ids uuid[] := '{}'; ruts text[] := '{}'; mails text[] := '{}'; added int := 0;
  gname text; gmail text; gph text; ga accounts; gx club_invites; gk int; gms text[] := '{}'; gis uuid[] := '{}'; linked int := 0;
begin
  if auth.uid() is null then raise exception 'Debes iniciar sesión.'; end if;
  select * into c from clubs where id = p_club;
  if not found or not public._can_invite(p_club) then raise exception 'No tienes permiso para inscribir socios en este club.'; end if;
  if p_kind not in ('jugador', 'apoderado', 'entrenador') then raise exception 'Tipo de socio no válido.'; end if;
  if p_kind = 'entrenador' and not public._club_can(p_club, 'deportistas') then raise exception 'Solo el club puede inscribir entrenadores.'; end if;
  if jsonb_typeof(p_rows) <> 'array' or jsonb_array_length(p_rows) = 0 then raise exception 'No hay socios para agregar.'; end if;
  if jsonb_array_length(p_rows) > 1000 then raise exception 'Máximo 1.000 socios por planilla.'; end if;
  if p_kind = 'jugador' then
    if p_team is not null then
      select * into tm from teams where id = p_team and club_id = p_club;
      if not found then raise exception 'No encontramos esa categoría.'; end if;
      p_sport := tm.sport;
    end if;
    if p_sport is null or not p_sport = any (c.sports) then raise exception 'Elige un deporte del club.'; end if;
  end if;

  for r in select * from jsonb_array_elements(p_rows) loop
    i := i + 1;
    nm := public._txt(r, 'name'); v_rut := public._txt(r, 'rut'); mail := lower(coalesce(public._txt(r, 'email'), '')); ph := public._txt(r, 'phone');
    if nm is null or length(nm) not between 2 and 160 then raise exception 'Fila %: falta el nombre.', i; end if;
    if mail <> '' then
      if mail !~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$' then raise exception 'Fila %: el email no es válido.', i; end if;
      if mail = any (mails) then raise exception 'Fila %: email repetido en la planilla.', i; end if;
      if mail = any (gms) then raise exception 'Fila %: ese email es del apoderado de otra fila. Cada cuenta necesita su propio email.', i; end if;
      if exists (select 1 from auth.users u where lower(u.email) = mail) or exists (select 1 from club_invites x where x.email = mail and x.status in ('pendiente', 'enviada', 'error')) then
        raise exception 'Fila %: % ya tiene cuenta o invitación en My Club.', i, mail;
      end if;
      mails := mails || mail;
    end if;
    if ph is not null and regexp_replace(ph, '[[:space:]().-]', '', 'g') !~ '^[+]?[0-9]{8,12}$' then raise exception 'Fila %: el teléfono no es válido.', i; end if;
    if p_kind <> 'jugador' then
      if mail = '' then raise exception 'Fila %: falta el email.', i; end if;
      if ph is null then raise exception 'Fila %: falta el teléfono.', i; end if;
      insert into club_invites (club_id, kind, name, email, phone, created_by) values (p_club, p_kind, nm, mail, ph, auth.uid()) returning id into inv;
      ids := ids || inv;
    else
      if v_rut is null or not public.rut_valido(v_rut) then raise exception 'Fila %: el RUT no es válido.', i; end if;
      if public.clean_rut(v_rut) = any (ruts) then raise exception 'Fila %: RUT repetido en la planilla.', i; end if;
      if exists (select 1 from players where rut_clean = public.clean_rut(v_rut)) then raise exception 'Fila %: ese RUT ya está registrado en My Club.', i; end if;
      ruts := ruts || public.clean_rut(v_rut);
      begin bd := (r ->> 'birth')::date; exception when others then bd := null; end;
      if bd is null or bd > current_date or bd < date '1920-01-01' then raise exception 'Fila %: la fecha de nacimiento no es válida.', i; end if;
      -- Deuda a la fecha de la carga y % de descuento de la mensualidad: solo quien administra las finanzas del club.
      debt := 0; pct := 0;
      if coalesce(r ->> 'debt', '') <> '' then
        if r ->> 'debt' !~ '^[0-9]{1,9}$' then raise exception 'Fila %: la deuda no es válida.', i; end if;
        debt := (r ->> 'debt')::bigint;
      end if;
      if coalesce(r ->> 'pct', '') <> '' then
        begin pct := (r ->> 'pct')::numeric; exception when others then pct := -1; end;
        if pct < 0 or pct > 100 then raise exception 'Fila %: el descuento debe ser de 0 a 100%%.', i; end if;
      end if;
      if (debt > 0 or pct > 0) and not public._club_can(p_club, 'finanzas') then raise exception 'Fila %: solo el club puede cargar deudas y descuentos.', i; end if;
      -- Apoderado: obligatorio bajo 14 años (Ley 21.719), opcional desde los 14. Se identifica por su email.
      gname := public._txt(r, 'gname'); gmail := lower(coalesce(public._txt(r, 'gemail'), '')); gph := public._txt(r, 'gphone');
      if gmail = '' then
        if gname is not null or gph is not null then raise exception 'Fila %: falta el email del apoderado.', i; end if;
        if age(hoy, bd) < interval '14 years' then raise exception 'Fila %: los menores de 14 años necesitan un apoderado con nombre y email.', i; end if;
      else
        if gname is null or length(gname) not between 2 and 160 then raise exception 'Fila %: falta el nombre del apoderado.', i; end if;
        if gmail !~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$' then raise exception 'Fila %: el email del apoderado no es válido.', i; end if;
        if gmail = mail then raise exception 'Fila %: el deportista y su apoderado necesitan emails distintos.', i; end if;
        if gmail = any (mails) then raise exception 'Fila %: el email del apoderado es el de un deportista de la planilla.', i; end if;
        if gph is not null and regexp_replace(gph, '[[:space:]().-]', '', 'g') !~ '^[+]?[0-9]{8,15}$' then raise exception 'Fila %: el teléfono del apoderado no es válido.', i; end if;
      end if;
      insert into players (invited_by, name, rut, birth, email, phone) values (p_club, nm, v_rut, bd, nullif(mail, ''), ph) returning id into pl;
      insert into memberships (player_id, club_id, team_id, sport, status, note, resolved_at)
      values (pl, p_club, p_team, p_sport, 'habil', 'Inscrito por el club', now());
      if debt > 0 then
        insert into records (kind, id, club_ids, player_id, data) values ('charges', 'deuda_' || pl, array[p_club], pl, jsonb_build_object(
          'id', 'deuda_' || pl, 'playerId', pl, 'clubId', p_club, 'teamId', p_team, 'concept', 'Deuda al ' || to_char(hoy, 'DD-MM-YYYY'),
          'kind', 'extraordinaria', 'cat', 'Deuda anterior', 'amount', debt, 'due', hoy, 'status', 'pendiente', 'paidAt', null, 'partial', true, 'by', 'Carga masiva'));
      end if;
      -- Carga masiva: la deuda cubre hasta este mes, así que la mensualidad parte el mes siguiente.
      if pct > 0 or r ->> 'fromNext' = 'true' then
        insert into records (kind, id, club_ids, player_id, data) values ('feeRules', 'fee_' || p_club || '_' || pl, array[p_club], pl, jsonb_build_object(
          'id', 'fee_' || p_club || '_' || pl, 'clubId', p_club, 'playerId', pl, 'amount', null, 'benefit', case when pct > 0 then 'Descuento' else '' end,
          'mode', 'pct', 'value', pct, 'from', case when r ->> 'fromNext' = 'true' then sig end));
      end if;
      if mail <> '' then
        insert into club_invites (club_id, kind, player_id, name, email, phone, sport, created_by) values (p_club, 'jugador', pl, nm, mail, ph, p_sport, auth.uid()) returning id into inv;
        ids := ids || inv;
      end if;
      if gmail <> '' then
        select * into ga from accounts where lower(email) = gmail;
        if found then
          -- Ya es apoderado en My Club: queda vinculado de inmediato y se le avisa (puede quitar el vínculo).
          if ga.type <> 'apoderado' then raise exception 'Fila %: % ya tiene otro tipo de cuenta en My Club. El apoderado necesita un email propio.', i, gmail; end if;
          insert into guardian_links (guardian_id, player_id, rel, status, resolved_at) values (ga.user_id, pl, 'Apoderado', 'aceptada', now())
            on conflict (guardian_id, player_id) do update set status = 'aceptada', resolved_at = now();
          perform public._notify(ga.user_id, p_club, c.short || ' te registró como apoderado de ' || nm || '. Si no corresponde, quita el vínculo en Mis pupilos.', '/a/pupilos');
          linked := linked + 1;
        else
          gk := array_position(gms, gmail);
          if gk is not null then
            -- Hermanos: una sola invitación para el mismo apoderado.
            update club_invites set player_ids = player_ids || pl where id = gis[gk];
          else
            select * into gx from club_invites where email = gmail and status in ('pendiente', 'enviada', 'error');
            if found then
              if gx.kind <> 'apoderado' or gx.club_id <> p_club then raise exception 'Fila %: % ya tiene una invitación pendiente en My Club.', i, gmail; end if;
              update club_invites set player_ids = player_ids || pl where id = gx.id;
            else
              if exists (select 1 from auth.users u where lower(u.email) = gmail) then raise exception 'Fila %: % ya está registrado en My Club.', i, gmail; end if;
              insert into club_invites (club_id, kind, name, email, phone, player_ids, created_by) values (p_club, 'apoderado', gname, gmail, gph, array[pl], auth.uid()) returning id into inv;
              ids := ids || inv; gms := gms || gmail; gis := gis || inv;
            end if;
          end if;
        end if;
      end if;
    end if;
    added := added + 1;
  end loop;
  perform public._audit('members.add', p_club);
  return jsonb_build_object('added', added, 'invites', to_jsonb(ids), 'guardians', cardinality(gms), 'linked', linked);
end $$;

create or replace function public.accept_invite(p jsonb) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare uid uuid := auth.uid(); x club_invites; pl players; c clubs; pid text; mail text; v_rut text := public._txt(p, 'rut');
begin
  if uid is null then raise exception 'Debes iniciar sesión.'; end if;
  select * into x from club_invites where user_id = uid and status = 'enviada' order by sent_at desc nulls last limit 1 for update;
  if not found then raise exception 'Esta invitación ya no está disponible.'; end if;
  if exists (select 1 from accounts where user_id = uid) then raise exception 'Esta cuenta ya está registrada.'; end if;
  if coalesce((p ->> 'confirm')::boolean, false) is not true then raise exception 'Confirma tu vinculación con el club.'; end if;
  if coalesce((p ->> 'consent')::boolean, false) is not true then raise exception 'Debes aceptar los Términos de uso y la Política de privacidad.'; end if;
  select * into c from clubs where id = x.club_id;
  select lower(email) into mail from auth.users where id = uid;
  if x.kind = 'jugador' then
    select * into pl from players where id = x.player_id for update;
    if not found then raise exception 'El club ya no tiene esta inscripción.'; end if;
    if exists (select 1 from accounts where type = 'jugador' and rut_clean = pl.rut_clean) then raise exception 'Ya existe una cuenta de deportista con ese RUT.'; end if;
    pid := public._next_public_id('D');
    insert into accounts (user_id, public_id, type, name, rut, email, phone, consent_at)
    values (uid, pid, 'jugador', pl.name, pl.rut, mail, coalesce(pl.phone, ''), now());
    update players set account_id = uid, email = mail where id = pl.id;
  else
    if v_rut is null or not public.rut_valido(v_rut) then raise exception 'El RUT no es válido.'; end if;
    if exists (select 1 from accounts where type = x.kind and rut_clean = public.clean_rut(v_rut)) then raise exception 'Ya existe una cuenta de % con ese RUT.', x.kind; end if;
    pid := public._next_public_id(case x.kind when 'entrenador' then 'E' else 'A' end);
    insert into accounts (user_id, public_id, type, name, rut, email, phone, consent_at)
    values (uid, pid, x.kind, x.name, v_rut, mail, coalesce(x.phone, ''), now());
    insert into links (account_id, club_id, status, resolved_at) values (uid, x.club_id, 'aceptada', now());
    -- Apoderado inscrito en la planilla de deportistas: queda vinculado con sus pupilos.
    if x.kind = 'apoderado' and cardinality(x.player_ids) > 0 then
      insert into guardian_links (guardian_id, player_id, rel, status, resolved_at)
      select uid, p.id, 'Apoderado', 'aceptada', now() from players p where p.id = any (x.player_ids)
      on conflict (guardian_id, player_id) do update set status = 'aceptada', resolved_at = now();
      perform public._notify(p.account_id, x.club_id, x.name || ' activó su cuenta y quedó vinculado como tu apoderado.', '/apoderados')
        from players p where p.id = any (x.player_ids) and p.account_id is not null;
    end if;
  end if;
  update club_invites set status = 'aceptada', resolved_at = now() where id = x.id;
  perform public._notify(c.owner_id, c.id, x.name || ' activó su cuenta y confirmó su vinculación como ' || case x.kind when 'jugador' then 'deportista' else x.kind end || '.',
    case x.kind when 'jugador' then '/d/jugadores' when 'entrenador' then '/d/entrenadores' else '/d/apoderados' end);
  perform public._audit('invite.accept', x.id);
  return jsonb_build_object('publicId', pid);
end $$;

create or replace function public.reject_invite() returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare uid uuid := auth.uid(); x club_invites; c clubs;
begin
  select * into x from club_invites where user_id = uid and status = 'enviada' order by sent_at desc nulls last limit 1 for update;
  if not found or exists (select 1 from accounts where user_id = uid) then raise exception 'Esta invitación ya no está disponible.'; end if;
  update club_invites set status = 'rechazada', resolved_at = now(), user_id = null where id = x.id;
  if x.kind = 'jugador' then
    delete from memberships where player_id = x.player_id and club_id = x.club_id;
    delete from players p where p.id = x.player_id and p.account_id is null and p.guardian_id is null
      and not exists (select 1 from memberships m where m.player_id = p.id)
      and not exists (select 1 from guardian_links g where g.player_id = p.id);
  end if;
  select * into c from clubs where id = x.club_id;
  perform public._notify(c.owner_id, c.id, x.name || ' indicó que no pertenece al club. Se quitó su inscripción.'
      || coalesce(' Revisa el apoderado de ' || (select string_agg(p.name, ', ' order by p.name) from players p where p.id = any (x.player_ids)) || '.', ''),
    case x.kind when 'jugador' then '/d/jugadores' when 'entrenador' then '/d/entrenadores' else '/d/apoderados' end);
  perform public._audit('invite.reject', x.id);
  delete from auth.users where id = uid;
end $$;

create or replace function public.invite_info() returns jsonb
language sql stable security definer set search_path = public, pg_temp as $$
  select jsonb_build_object('id', x.id, 'kind', x.kind, 'name', x.name, 'email', x.email, 'sport', x.sport,
    'club', jsonb_build_object('id', c.id, 'name', c.name, 'short', c.short, 'logo', c.logo, 'color', c.color),
    'rut', p.rut, 'birth', p.birth,
    'kids', (select coalesce(jsonb_agg(k.name order by k.name), '[]') from players k where k.id = any (x.player_ids)))
  from club_invites x join clubs c on c.id = x.club_id left join players p on p.id = x.player_id
  where x.user_id = auth.uid() and x.status = 'enviada'
    and not exists (select 1 from accounts a where a.user_id = auth.uid())
  order by x.sent_at desc nulls last limit 1
$$;

create or replace function public.my_guardian_links() returns jsonb
language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce(jsonb_agg(jsonb_build_object(
    'id', g.id, 'status', g.status, 'rel', g.rel, 'date', g.created_at, 'code', a.public_id,
    'guardianCode', ga.public_id,
    'guardianName', case when p.account_id = auth.uid() then ga.name end,
    'playerId', case when g.status = 'aceptada' or p.account_id = auth.uid() then g.player_id end,
    'playerName', case when g.status = 'aceptada' or p.account_id = auth.uid() then p.name end
  ) order by g.created_at desc), '[]')
  from guardian_links g
  join players p on p.id = g.player_id
  left join accounts a on a.user_id = p.account_id
  join accounts ga on ga.user_id = g.guardian_id
  where g.status in ('pendiente', 'aceptada') and (g.guardian_id = auth.uid() or p.account_id = auth.uid())
$$;

create or replace function public.my_state() returns jsonb
language sql stable security invoker set search_path = public, pg_temp as $$
  select jsonb_build_object(
    'account', (select to_jsonb(a) from accounts a where a.user_id = auth.uid()),
    'accounts', coalesce((select jsonb_agg(to_jsonb(a) - 'rut_clean') from accounts a), '[]'),
    'clubs', coalesce((select jsonb_agg(to_jsonb(c) - 'rut_clean') from clubs c), '[]'),
    'teams', coalesce((select jsonb_agg(to_jsonb(t)) from teams t), '[]'),
    'players', coalesce((select jsonb_agg(to_jsonb(p) - 'rut_clean') from players p), '[]'),
    'memberships', coalesce((select jsonb_agg(to_jsonb(m)) from memberships m), '[]'),
    'links', coalesce((select jsonb_agg(to_jsonb(l)) from links l), '[]'),
    'guardian_links', public.my_guardian_links(),
    'directors', coalesce((select jsonb_agg(to_jsonb(d) - 'rut_clean') from club_directors d), '[]'),
    'notifications', coalesce((select jsonb_agg(to_jsonb(n) order by n.created_at desc) from (select * from notifications order by created_at desc limit 100) n), '[]'),
    'records', public.my_records(),
    'directory', public.directory(),
    'names', public.my_directory_players(),
    'fee_months', public.my_fee_months(),
    'surveys', public.my_surveys(),
    'invites', coalesce((select jsonb_agg(jsonb_build_object('id', i.id, 'club_id', i.club_id, 'kind', i.kind, 'player_id', i.player_id, 'name', i.name,
      'email', i.email, 'phone', i.phone, 'sport', i.sport, 'status', i.status, 'error', i.error, 'sent_count', i.sent_count,
      'sent_at', i.sent_at, 'created_at', i.created_at, 'resolved_at', i.resolved_at, 'player_ids', i.player_ids) order by i.created_at desc)
      from club_invites i), '[]')
  )
$$;

commit;
