-- My Club · Deuda y % de descuento en la carga masiva de deportistas
-- Cada fila de la planilla puede traer la deuda del deportista con el club a la fecha de la carga y un % de
-- descuento para su mensualidad. La deuda queda como un cobro pendiente ("Deuda al dd-mm-aaaa", admite pago
-- parcial y no cambia el estado del deportista). Los deportistas de la carga masiva pagan mensualidad desde el
-- mes siguiente (regla feeRules con "from"), con su descuento, cuando están en una categoría con mensualidad.

begin;

create or replace function public.club_add_members(p_club uuid, p_kind text, p_sport text, p_team uuid, p_rows jsonb) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  c clubs; tm teams; r jsonb; i int := 0; nm text; v_rut text; bd date; mail text; ph text;
  pl uuid; inv uuid; debt bigint; pct numeric; hoy date := public._today(); sig text := to_char(public._today() + interval '1 month', 'YYYY-MM'); ids uuid[] := '{}'; ruts text[] := '{}'; mails text[] := '{}'; added int := 0;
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
    end if;
    added := added + 1;
  end loop;
  perform public._audit('members.add', p_club);
  return jsonb_build_object('added', added, 'invites', to_jsonb(ids));
end $$;

create or replace function public._gen_monthly(c uuid) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  m record; hoy date := public._today(); per text := to_char(hoy, 'YYYY-MM'); rid text; amt bigint;
  fin_mes date := (date_trunc('month', public._today()::timestamp) + interval '1 month' - interval '1 day')::date;
  mes text := (array['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'])[extract(month from hoy)::int];
begin
  for m in select ms.player_id, t as tm from memberships ms join teams t on t.id = ms.team_id where ms.club_id = c and ms.status in ('habil', 'suspendido') and (t.mensualidad > 0 or exists (select 1 from records r where r.kind = 'feeRules' and r.id = 'fee_' || c || '_' || ms.player_id))
      -- Una regla con "from" (carga masiva) no cobra meses anteriores a ese.
      and coalesce((select r.data ->> 'from' from records r where r.kind = 'feeRules' and r.id = 'fee_' || c || '_' || ms.player_id), '') <= per loop
    rid := 'men_' || (m.tm).id || '_' || m.player_id || '_' || per;
    amt := public._month_fee(m.tm, m.player_id);
    if amt > 0 then
      insert into records (kind, id, club_ids, player_id, data) values ('charges', rid, array[c], m.player_id, jsonb_build_object(
        'id', rid, 'playerId', m.player_id, 'clubId', c, 'teamId', (m.tm).id, 'concept', 'Mensualidad ' || mes || ' ' || left(per, 4) || ' · ' || (m.tm).name, 'kind', 'mensual', 'cat', 'Mensualidad', 'amount', amt, 'due', fin_mes, 'status', 'pendiente', 'paidAt', null, 'period', per))
      on conflict (kind, id) do update set data = records.data || jsonb_build_object('amount', amt), updated_at = now() where records.data ->> 'status' = 'pendiente';
    else
      delete from records where kind = 'charges' and id = rid and data ->> 'status' = 'pendiente';
    end if;
  end loop;
end $$;

commit;
