-- My Club · Los descuentos y promociones de un club benefician a todos sus usuarios
-- Antes, el descuento que el panel Master le daba a un club solo rebajaba la mensualidad de la cuenta del club.
-- Ahora rebaja la mensualidad de My Club de todas las cuentas registradas con ese club:
--   · la cuenta del club (con sus directivos, que paga el club),
--   · los deportistas con cuenta que están en el club (hábiles o suspendidos),
--   · los apoderados de esos deportistas (registrados por ellos o con vínculo aceptado),
--   · los entrenadores, proveedores y demás cuentas con vínculo aceptado con el club.
-- Las promociones pueden dirigirse a un club (scope 'club' con club_id): valen para todos los usuarios de ese club.
-- Reglas de cálculo:
--   · Primero la mejor promoción vigente (general, por país o de alguno de sus clubes), después los descuentos de un club.
--   · Si la cuenta está en varios clubes con descuento, se aplica el del club que más le rebaja (no se suman entre clubes).
--   · Un descuento en monto fijo rebaja ese monto a cada cuenta, y solo a las que pagan en la moneda del club
--     (un club de Chile descuenta pesos; no se aplica a una cuenta que paga en dólares).
--   · Como siempre, solo cambia el mes en curso sin pagos; los meses cerrados quedan como se cobraron.
begin;

alter table public.platform_promos add column club_id uuid references public.clubs (id) on delete cascade;
alter table public.platform_promos drop constraint platform_promos_scope_check;
alter table public.platform_promos add constraint platform_promos_scope_check check (scope in ('todos', 'CL', 'intl', 'club'));
alter table public.platform_promos add constraint platform_promos_club_check check ((scope = 'club') = (club_id is not null));
create index platform_promos_club on public.platform_promos (club_id) where club_id is not null;

-- Cuentas registradas con el club c.
create function public._club_users(c uuid) returns table (account_id uuid)
language sql stable security definer set search_path = public, pg_temp as $$
  select k.owner_id from clubs k where k.id = c and k.owner_id is not null
  union select d.account_id from club_directors d where d.club_id = c and d.active and d.account_id is not null
  union select l.account_id from links l where l.club_id = c and l.status = 'aceptada'
  union select x.u from memberships m join players p on p.id = m.player_id
    cross join lateral (values (p.account_id), (p.guardian_id)) x (u)
    where m.club_id = c and m.status in ('habil', 'suspendido') and x.u is not null
  union select g.guardian_id from memberships m join guardian_links g on g.player_id = m.player_id and g.status = 'aceptada'
    where m.club_id = c and m.status in ('habil', 'suspendido')
$$;

-- Clubes con los que está registrada la cuenta a (lo inverso de _club_users).
create function public._user_clubs(a uuid) returns table (club_id uuid)
language sql stable security definer set search_path = public, pg_temp as $$
  select k.id from clubs k where k.owner_id = a
  union select d.club_id from club_directors d where d.account_id = a and d.active
  union select l.club_id from links l where l.account_id = a and l.status = 'aceptada'
  union select m.club_id from memberships m join players p on p.id = m.player_id
    where m.status in ('habil', 'suspendido') and (p.account_id = a or p.guardian_id = a
      or exists (select 1 from guardian_links g where g.player_id = p.id and g.guardian_id = a and g.status = 'aceptada'))
$$;

-- Cobro de la cuenta en un mes y el beneficio aplicado (texto para el usuario).
create function public._user_calc(a public.accounts, per date) returns jsonb
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  st platform_settings; pct numeric; pname text; tot numeric; best numeric; t numeric; bclub uuid; cc text;
  c record; d platform_discounts; n int := public._user_units(a, per); benef text[] := '{}';
  fin date := (per + interval '1 month - 1 day')::date; cur text := case when a.country = 'CL' then 'CLP' else 'USD' end;
  meses int := (extract(year from per)::int - extract(year from a.created_at)::int) * 12 + extract(month from per)::int - extract(month from a.created_at)::int;
begin
  if n = 0 or public._user_exempt(a) then return jsonb_build_object('amount', 0, 'benefit', null); end if;
  select * into st from platform_settings where id = 1;
  select x.v, x.name into pct, pname from (
    select p.name, p.created_at, case
      when p.kind = 'pct' and p.starts <= fin and (p.ends is null or p.ends >= per) then p.value
      when p.kind = 'meses' and a.created_at::date >= p.starts and (p.ends is null or a.created_at::date <= p.ends) and meses between 0 and p.value - 1 then 100
      else 0 end v
    from platform_promos p
    where p.active and (p.scope = 'todos' or (p.scope = 'CL' and a.country = 'CL') or (p.scope = 'intl' and a.country <> 'CL')
                        or (p.scope = 'club' and p.club_id in (select public._user_clubs(a.user_id))))) x
    where x.v > 0 order by x.v desc, x.created_at limit 1;
  pct := coalesce(pct, 0);
  tot := (case when cur = 'CLP' then st.price_clp else st.price_usd end) * n * (1 - pct / 100);
  if pct > 0 then
    benef := benef || (pname || ': ' || case when pct >= 100 then 'mes gratis' else to_char(pct, 'FM990.##') || '% de descuento' end);
  end if;
  -- Descuentos de club: el club que más rebaja a esta cuenta.
  best := tot;
  for c in select distinct x.club_id from platform_discounts x
           where x.club_id in (select public._user_clubs(a.user_id)) and x.active and x.starts <= fin and (x.ends is null or x.ends >= per) loop
    t := tot;
    select case when k.country = 'CL' then 'CLP' else 'USD' end into cc from clubs k where k.id = c.club_id;
    for d in select x.* from platform_discounts x
             where x.club_id = c.club_id and x.active and x.starts <= fin and (x.ends is null or x.ends >= per) order by x.created_at loop
      if d.kind = 'pct' then t := t * (1 - d.value / 100);
      elsif cc = cur then t := t - d.value;
      end if;
    end loop;
    if t < best then best := t; bclub := c.club_id; end if;
  end loop;
  if bclub is not null then
    benef := benef || ('Descuento de ' || (select coalesce(nullif(k.short, ''), k.name) from clubs k where k.id = bclub));
  end if;
  return jsonb_build_object('amount', greatest(0, case when cur = 'CLP' then round(best) else round(best, 2) end),
                            'benefit', nullif(array_to_string(benef, ' · '), ''));
end $$;

create or replace function public._user_amount(a public.accounts, per date) returns numeric
language sql stable security definer set search_path = public, pg_temp as $$
  select (public._user_calc(a, per) ->> 'amount')::numeric
$$;

create or replace function public.my_billing() returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare me uuid := auth.uid(); yo accounts; a accounts; u uuid;
begin
  select * into yo from accounts where user_id = me;
  if not found then return null; end if;
  u := public._payer(me);
  select * into a from accounts where user_id = u;
  perform public._user_bill(u);
  return jsonb_build_object('state', public._user_state(me), 'manual', yo.platform_status, 'owed', public._user_owed(u),
    'covered', u <> me, 'payerName', case when u <> me then (select c.name from clubs c where c.owner_id = u order by c.created_at limit 1) end,
    'type', a.type, 'users', public._user_units(a),
    'price', (select case when a.country = 'CL' then price_clp else price_usd end from platform_settings where id = 1),
    'country', a.country, 'currency', case when a.country = 'CL' then 'CLP' else 'USD' end, 'exempt', public._user_exempt(a),
    'benefit', public._user_calc(a, date_trunc('month', current_date)::date) ->> 'benefit',
    'online', (select online_pay from platform_settings where id = 1),
    'payLink', (select pay_link from platform_settings where id = 1),
    'charges', (select coalesce(jsonb_agg(jsonb_build_object('period', to_char(ch.period, 'YYYY-MM'), 'amount', ch.amount, 'currency', ch.currency,
        'exempt', ch.exempt, 'users', ch.users, 'paid', public._user_paid(ch.account_id, ch.period, ch.currency)) order by ch.period desc), '[]')
      from user_charges ch where ch.account_id = u),
    'methods', (select coalesce(jsonb_agg(jsonb_build_object('id', m.id, 'kind', m.kind, 'name', m.name, 'data', m.data) order by m.created_at), '[]')
      from platform_pay_methods m where m.active),
    'reports', (select coalesce(jsonb_agg(jsonb_build_object('id', r.id, 'periods', r.periods, 'amount', r.amount, 'currency', r.currency, 'method', r.method,
        'reference', r.reference, 'status', r.status, 'note', r.note, 'date', r.created_at::date) order by r.created_at desc), '[]')
      from (select * from platform_reports where account_id = u order by created_at desc limit 24) r));
end $$;

create or replace function public.master_data() returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare r platform_admins; out jsonb; mes date := date_trunc('month', now())::date;
begin
  r := public._master_row();
  if r.email is null then raise exception 'No tienes acceso al panel Master.'; end if;
  perform public._user_bill();
  out := jsonb_build_object('me', public.master_me(), 'settings', (select to_jsonb(s) from platform_settings s where id = 1));

  if public._master_can('cuentas') then
    out := out || jsonb_build_object('counts', jsonb_build_object(
      'types', coalesce((select jsonb_object_agg(t, jsonb_build_object('total', n, 'mes', m)) from (
        select type t, count(*) n, count(*) filter (where created_at >= mes) m from accounts group by type) x), '{}'),
      'players', (select count(*) from players),
      'players_mes', (select count(*) from players where created_at >= mes),
      'active', (select count(distinct player_id) from memberships where status = 'habil'),
      'pending_invites', (select count(*) from club_invites where status in ('pendiente', 'enviada', 'error'))));
  end if;

  if public._master_can('cuentas') or public._master_can('finanzas') or public._master_can('descuentos') or public._master_can('tarifas') then
    out := out || jsonb_build_object('accounts', coalesce((select jsonb_agg(jsonb_build_object(
      'id', a.user_id, 'code', a.public_id, 'name', a.name, 'type', a.type, 'email', a.email, 'country', a.country, 'created', a.created_at::date,
      'state', public._user_state(a.user_id), 'manual', a.platform_status, 'owed', public._user_owed(a.user_id), 'exempt', public._user_exempt(a),
      'users', public._user_units(a), 'payer', nullif(public._payer(a.user_id), a.user_id)
    ) order by a.created_at) from accounts a), '[]'));
    out := out || jsonb_build_object('clubs', coalesce((select jsonb_agg(jsonb_build_object(
      'id', c.id, 'code', c.code, 'name', c.name, 'short', c.short, 'country', c.country, 'region', c.region, 'city', c.city,
      'email', c.email, 'logo', c.logo, 'created', c.created_at::date, 'sports', c.sports, 'owner', c.owner_id,
      'active', (select count(distinct m.player_id) from memberships m where m.club_id = c.id and m.status = 'habil'),
      'players', (select count(distinct m.player_id) from memberships m where m.club_id = c.id and m.status in ('habil', 'suspendido')),
      'fee', exists (select 1 from teams t where t.club_id = c.id and t.mensualidad > 0) or exists (select 1 from records fr where fr.kind = 'feeRules' and fr.id like 'fee\_' || c.id || '\_%'),
      'state', public._club_state(c.id), 'owed', public._club_owed(c.id),
      'members', (select count(*) from public._club_users(c.id))
    ) order by c.created_at) from clubs c), '[]'));
    out := out || jsonb_build_object('charges', coalesce((select jsonb_agg(jsonb_build_object('account_id', ch.account_id, 'period', to_char(ch.period, 'YYYY-MM'),
      'amount', ch.amount, 'currency', ch.currency, 'exempt', ch.exempt, 'users', ch.users, 'paid', public._user_paid(ch.account_id, ch.period, ch.currency)) order by ch.period desc)
      from user_charges ch where ch.period >= (mes - interval '12 months')), '[]'));
  end if;

  if public._master_can('finanzas') then
    out := out || jsonb_build_object('reports', coalesce((select jsonb_agg(jsonb_build_object('id', x.id, 'account_id', x.account_id, 'club_id', x.club_id, 'periods', x.periods,
      'amount', x.amount, 'currency', x.currency, 'method', x.method, 'reference', x.reference, 'status', x.status, 'note', x.note,
      'date', x.created_at::date, 'resolved_by', x.resolved_by) order by x.created_at desc)
      from (select * from platform_reports order by created_at desc limit 200) x), '[]'));
  end if;
  if public._master_can('tarifas') or public._master_can('finanzas') then
    out := out || jsonb_build_object('methods', coalesce((select jsonb_agg(to_jsonb(m) order by m.created_at) from platform_pay_methods m), '[]'));
  end if;

  if public._master_can('finanzas') or public._master_can('descuentos') or public._master_can('promociones') then
    out := out || jsonb_build_object(
      'discounts', coalesce((select jsonb_agg(to_jsonb(d) order by d.created_at desc) from platform_discounts d), '[]'),
      'promos', coalesce((select jsonb_agg(to_jsonb(p) order by p.created_at desc) from platform_promos p), '[]'));
  end if;

  if public._master_can('finanzas') then
    out := out || jsonb_build_object('moves', coalesce((select jsonb_agg(to_jsonb(m) order by m.date desc, m.created_at desc)
      from platform_moves m where m.date >= (mes - interval '23 months')), '[]'));
  end if;

  if public._master_can('usuarios') then
    out := out || jsonb_build_object('admins', coalesce((select jsonb_agg(jsonb_build_object(
      'email', a.email, 'name', a.name, 'owner', a.owner, 'perms', a.perms, 'active', a.active, 'created', a.created_at::date,
      'hasUser', exists (select 1 from auth.users u where lower(u.email) = a.email)) order by a.owner desc, a.created_at) from platform_admins a), '[]'));
  end if;
  return out;
end $$;

create or replace function public.master_save(p_kind text, p jsonb) returns text
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  r platform_admins; v_id uuid := case when public._m_txt(p, 'id') ~ '^[0-9a-f-]{36}$' then (p ->> 'id')::uuid end;
  v_num numeric; v_txt text; v_per text[]; v_old platform_admins; v_mail text;
  v_rep platform_reports; v_owner uuid; v_data jsonb; v_acc uuid; v_club uuid;
begin
  if p_kind = 'tarifas' then
    r := public._master_need('tarifas');
    if public._m_num(p, 'price_clp') is null or public._m_num(p, 'price_usd') is null then raise exception 'Indica ambas tarifas.'; end if;
    update platform_settings set price_clp = round(public._m_num(p, 'price_clp')), price_usd = round(public._m_num(p, 'price_usd'), 2), updated_at = now() where id = 1;
    return '1';

  elsif p_kind = 'link' then
    r := public._master_need('tarifas');
    v_txt := public._m_txt(p, 'url');
    if v_txt is not null and (v_txt !~ '^https://[^[:space:]]+$' or length(v_txt) > 500) then raise exception 'El link debe empezar con https://'; end if;
    update platform_settings set pay_link = v_txt, updated_at = now() where id = 1;
    return '1';

  elsif p_kind = 'pais' then
    -- Con 'account' cambia el país de una cuenta; con 'id' el de un club y su cuenta.
    r := public._master_need('tarifas');
    v_txt := upper(coalesce(public._m_txt(p, 'country'), ''));
    if v_txt !~ '^[A-Z]{2}$' then raise exception 'Elige un país.'; end if;
    if public._m_txt(p, 'account') ~ '^[0-9a-f-]{36}$' then
      update accounts set country = v_txt where user_id = (p ->> 'account')::uuid;
      if not found then raise exception 'No encontramos esa cuenta.'; end if;
      return p ->> 'account';
    end if;
    update clubs set country = v_txt where id = v_id returning owner_id into v_owner;
    if not found then raise exception 'No encontramos ese club.'; end if;
    update accounts set country = v_txt where user_id = v_owner and type = 'club';
    return v_id::text;

  elsif p_kind = 'descuento' then
    r := public._master_need('descuentos');
    if not exists (select 1 from clubs where id = public._m_txt(p, 'club_id')::uuid) then raise exception 'Elige un club.'; end if;
    if v_id is null then
      insert into platform_discounts (club_id, kind, value, starts, ends, note, active, created_by)
      values ((p ->> 'club_id')::uuid, p ->> 'kind', public._m_num(p, 'value'), coalesce(public._m_date(p, 'starts'), current_date),
              public._m_date(p, 'ends'), public._m_txt(p, 'note'), coalesce((p ->> 'active')::boolean, true), r.email) returning id into v_id;
    else
      update platform_discounts set kind = p ->> 'kind', value = public._m_num(p, 'value'), starts = coalesce(public._m_date(p, 'starts'), starts),
        ends = public._m_date(p, 'ends'), note = public._m_txt(p, 'note'), active = coalesce((p ->> 'active')::boolean, active) where id = v_id;
      if not found then raise exception 'No encontramos ese descuento.'; end if;
    end if;
    return v_id::text;

  elsif p_kind = 'promocion' then
    -- Alcance: todos, CL, intl o club. Con 'club' la promoción vale para todos los usuarios de ese club (club_id).
    r := public._master_need('promociones');
    v_txt := coalesce(p ->> 'scope', (select scope from platform_promos where id = v_id), 'todos');
    v_club := case when v_txt = 'club' and public._m_txt(p, 'club_id') ~ '^[0-9a-f-]{36}$' then (p ->> 'club_id')::uuid end;
    if v_txt = 'club' and (v_club is null or not exists (select 1 from clubs where id = v_club)) then raise exception 'Elige el club de la promoción.'; end if;
    if v_id is null then
      insert into platform_promos (name, kind, value, scope, club_id, starts, ends, active, created_by)
      values (public._m_txt(p, 'name'), p ->> 'kind', public._m_num(p, 'value'), v_txt, v_club,
              coalesce(public._m_date(p, 'starts'), current_date), public._m_date(p, 'ends'), coalesce((p ->> 'active')::boolean, true), r.email) returning id into v_id;
    else
      update platform_promos set name = public._m_txt(p, 'name'), kind = p ->> 'kind', value = public._m_num(p, 'value'), scope = v_txt, club_id = v_club,
        starts = coalesce(public._m_date(p, 'starts'), starts), ends = public._m_date(p, 'ends'), active = coalesce((p ->> 'active')::boolean, active) where id = v_id;
      if not found then raise exception 'No encontramos esa promoción.'; end if;
    end if;
    return v_id::text;

  elsif p_kind = 'movimiento' then
    r := public._master_need('finanzas');
    if public._m_txt(p, 'club_id') is not null and not exists (select 1 from clubs where id = (p ->> 'club_id')::uuid) then raise exception 'Ese club no existe.'; end if;
    v_acc := case when public._m_txt(p, 'account_id') ~ '^[0-9a-f-]{36}$' then (p ->> 'account_id')::uuid end;
    if public._m_txt(p, 'account_id') is not null and (v_acc is null or not exists (select 1 from accounts where user_id = v_acc)) then raise exception 'Esa cuenta no existe.'; end if;
    if v_id is null then
      insert into platform_moves (kind, date, amount, currency, category, club_id, account_id, period, description, created_by)
      values (p ->> 'kind', coalesce(public._m_date(p, 'date'), current_date), public._m_num(p, 'amount'), coalesce(p ->> 'currency', 'CLP'),
              coalesce(public._m_txt(p, 'category'), 'Otro'), public._m_txt(p, 'club_id')::uuid, v_acc, public._m_txt(p, 'period'), public._m_txt(p, 'description'), r.email)
      returning id into v_id;
    else
      update platform_moves set kind = p ->> 'kind', date = coalesce(public._m_date(p, 'date'), date), amount = public._m_num(p, 'amount'),
        currency = coalesce(p ->> 'currency', currency), category = coalesce(public._m_txt(p, 'category'), category), club_id = public._m_txt(p, 'club_id')::uuid,
        account_id = coalesce(v_acc, account_id), period = public._m_txt(p, 'period'), description = public._m_txt(p, 'description') where id = v_id;
      if not found then raise exception 'No encontramos ese movimiento.'; end if;
    end if;
    return v_id::text;

  elsif p_kind = 'estado' then
    -- Solo el dueño fija a mano el estado de una cuenta. 'id' es la cuenta; si es un club, la cuenta del club.
    r := public._master_need('cuentas');
    if not r.owner then raise exception 'Solo el dueño de My Club puede cambiar el estado de una cuenta.'; end if;
    v_txt := coalesce(public._m_txt(p, 'status'), '');
    if v_txt not in ('auto', 'habil', 'inhabilitado') then raise exception 'Estado no válido.'; end if;
    v_acc := coalesce((select owner_id from clubs where id = v_id), v_id);
    update accounts set platform_status = v_txt where user_id = v_acc;
    if not found then raise exception 'No encontramos esa cuenta.'; end if;
    perform public._notify(v_acc, null, case public._user_state(v_acc)
      when 'habil' then 'Tu cuenta de My Club está hábil. Ya puedes usar todas las funciones.'
      when 'revision' then 'Tu cuenta de My Club está en revisión por mensualidades impagas.'
      else 'Tu cuenta de My Club quedó inhabilitada: solo puedes pagar la mensualidad.' end, '/mi-mensualidad');
    return v_acc::text;

  elsif p_kind = 'metodo' then
    r := public._master_need('tarifas');
    v_txt := coalesce(p ->> 'kind', '');
    if v_txt not in ('transferencia', 'link', 'otro') then raise exception 'Tipo de forma de pago no válido.'; end if;
    v_data := jsonb_strip_nulls(jsonb_build_object(
      'bank', left(public._m_txt(p, 'bank'), 60), 'accType', left(public._m_txt(p, 'accType'), 40), 'number', left(public._m_txt(p, 'number'), 30),
      'holder', left(public._m_txt(p, 'holder'), 120), 'rut', left(public._m_txt(p, 'rut'), 20), 'email', left(public._m_txt(p, 'email'), 120),
      'url', left(public._m_txt(p, 'url'), 500), 'info', left(public._m_txt(p, 'info'), 500)));
    if v_txt = 'transferencia' and (v_data ->> 'number' is null or v_data ->> 'holder' is null) then raise exception 'Indica número de cuenta y titular.'; end if;
    if v_txt = 'link' and coalesce(v_data ->> 'url', '') !~ '^https://[^[:space:]]+$' then raise exception 'El link debe empezar con https://'; end if;
    if v_txt = 'otro' and v_data ->> 'info' is null then raise exception 'Escribe las instrucciones de pago.'; end if;
    if v_id is null then
      insert into platform_pay_methods (kind, name, data, active) values (v_txt, public._m_txt(p, 'name'), v_data, coalesce((p ->> 'active')::boolean, true)) returning id into v_id;
    else
      update platform_pay_methods set kind = v_txt, name = public._m_txt(p, 'name'), data = v_data, active = coalesce((p ->> 'active')::boolean, active) where id = v_id;
      if not found then raise exception 'No encontramos esa forma de pago.'; end if;
    end if;
    return v_id::text;

  elsif p_kind = 'reporte' then
    -- Confirmar un pago informado lo reparte entre sus meses (del más antiguo al más nuevo) como ingresos de My Club.
    r := public._master_need('finanzas');
    select * into v_rep from platform_reports where id = v_id for update;
    if not found then raise exception 'No encontramos ese pago informado.'; end if;
    if v_rep.status <> 'pendiente' then raise exception 'Ese pago ya fue revisado.'; end if;
    if v_rep.account_id is null then raise exception 'Ese pago es del modelo anterior: regístralo a mano en Ingresos y egresos.'; end if;
    if coalesce((p ->> 'ok')::boolean, false) then
      v_num := coalesce(public._m_num(p, 'amount'), v_rep.amount);
      if v_num <= 0 then raise exception 'El monto no es válido.'; end if;
      perform public._user_apply(v_rep.account_id, v_rep.periods, v_rep.currency, v_num,
        concat_ws(' · ', 'Pago informado', v_rep.method, v_rep.reference), r.email);
      update platform_reports set status = 'confirmado', resolved_by = r.email, resolved_at = now(), note = public._m_txt(p, 'note') where id = v_id;
      perform public._notify(v_rep.account_id, null, 'My Club confirmó el pago de tu mensualidad. ¡Gracias!', '/mi-mensualidad');
    else
      if public._m_txt(p, 'note') is null then raise exception 'Escribe el motivo del rechazo.'; end if;
      update platform_reports set status = 'rechazado', resolved_by = r.email, resolved_at = now(), note = public._m_txt(p, 'note') where id = v_id;
      perform public._notify(v_rep.account_id, null, 'My Club no pudo confirmar el pago informado: ' || left(public._m_txt(p, 'note'), 200), '/mi-mensualidad');
    end if;
    return v_id::text;

  elsif p_kind = 'usuario' then
    r := public._master_need('usuarios');
    v_mail := lower(coalesce(public._m_txt(p, 'email'), ''));
    if v_mail !~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$' then raise exception 'El email no es válido.'; end if;
    if coalesce(length(public._m_txt(p, 'name')), 0) not between 2 and 160 then raise exception 'Escribe el nombre.'; end if;
    select coalesce(array_agg(distinct x), '{}') into v_per from jsonb_array_elements_text(coalesce(p -> 'perms', '[]')) x;
    if not v_per <@ public._master_perms() then raise exception 'Acceso no válido.'; end if;
    if not r.owner and not v_per <@ r.perms then raise exception 'Solo puedes entregar accesos que tú tienes.'; end if;
    if v_mail = r.email then raise exception 'No puedes modificar tu propio usuario.'; end if;
    select * into v_old from platform_admins where email = v_mail;
    if found and v_old.owner then raise exception 'El usuario dueño no se puede modificar.'; end if;
    if not found and coalesce((p ->> 'edit')::boolean, false) then raise exception 'No encontramos ese usuario.'; end if;
    if found and not coalesce((p ->> 'edit')::boolean, false) then raise exception 'Ese email ya es usuario Master.'; end if;
    insert into platform_admins (email, name, perms, active, created_by)
    values (v_mail, public._m_txt(p, 'name'), v_per, coalesce((p ->> 'active')::boolean, true), r.email)
    on conflict (email) do update set name = excluded.name, perms = excluded.perms, active = excluded.active;
    return v_mail;
  end if;
  raise exception 'Operación no válida.';
end $$;

revoke execute on function public._club_users(uuid), public._user_clubs(uuid), public._user_calc(public.accounts, date) from public, anon, authenticated;

commit;
