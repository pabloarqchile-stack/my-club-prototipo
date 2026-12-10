-- My Club · Nuevo modelo de cobro: cada cuenta paga su mensualidad a My Club
-- La tarifa mensual por usuario es platform_settings.price_clp en Chile ($1.000) y price_usd fuera de Chile (US$ 1).
-- El país de la cuenta que paga (accounts.country) define la moneda.
-- · Deportistas, apoderados, entrenadores (profesores y cuerpo técnico) y proveedores pagan su propia cuota.
-- · El club (y la federación) paga una cuota por cada usuario que entra con el perfil del club: su propia cuenta más
--   cada directivo con cuenta activo. El directivo no paga aparte: su cuota y su estado son los del club.
--   El club no paga por sus deportistas ni apoderados: ellos pagan la suya.
-- Exento: el deportista que está en uno o más clubes y ninguno de ellos cobra mensualidad (ninguna categoría con mensualidad).
-- Estado de cada usuario según sus meses vencidos sin pagar (cada mes vence el último día):
--   0 o 1 → Hábil · 2 → En revisión (la app se ve en gris y sigue operativa) · 3 o más → Inhabilitado (todo bloqueado salvo pagar).
-- Un pago informado cuenta como pagado mientras My Club lo revisa, así el usuario queda hábil de inmediato; si se rechaza, vuelve la deuda.
-- El pago con Mercado Pago (myclub-pagar / myclub-webhook) sigue igual por fuera: club_mp_start ahora cobra a la cuenta de quien paga.
-- Los cobros por club (platform_charges) quedan sin uso; no se borran.
begin;

alter table public.accounts add column country text not null default 'CL' check (country ~ '^[A-Z]{2}$');
alter table public.accounts add column platform_status text not null default 'auto' check (platform_status in ('auto', 'habil', 'inhabilitado'));
update public.accounts a set country = c.country from public.clubs c where c.owner_id = a.user_id and a.type = 'club';
update public.accounts a set platform_status = case c.platform_status when 'activo' then 'habil' else 'inhabilitado' end
  from public.clubs c where c.owner_id = a.user_id and a.type = 'club' and c.platform_status <> 'auto';

-- Link de pago de los botones PAGAR (por ejemplo, un link de Mercado Pago). Lo fija el panel Master.
alter table public.platform_settings add column pay_link text check (pay_link is null or (pay_link ~ '^https://[^[:space:]]+$' and length(pay_link) <= 500));
-- El nuevo modelo cobra desde el mes en que se aplica: no se cobran meses anteriores.
update public.platform_settings set billing_start = greatest(billing_start, date_trunc('month', current_date)::date);

create table public.user_charges (
  account_id uuid not null references public.accounts (user_id) on delete cascade,
  period date not null check (extract(day from period) = 1),
  amount numeric(14, 2) not null check (amount >= 0),
  currency text not null check (currency in ('CLP', 'USD')),
  exempt boolean not null default false,
  users int not null default 1 check (users >= 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (account_id, period)
);
alter table public.user_charges enable row level security;
revoke all on public.user_charges from public, anon, authenticated;

alter table public.platform_moves add column account_id uuid references public.accounts (user_id) on delete set null;
create index platform_moves_account on public.platform_moves (account_id, period);
alter table public.platform_reports alter column club_id drop not null;
alter table public.platform_reports add column account_id uuid references public.accounts (user_id) on delete cascade;
create index platform_reports_account on public.platform_reports (account_id, status);
alter table public.platform_mp_payments alter column club_id drop not null;
alter table public.platform_mp_payments add column account_id uuid references public.accounts (user_id) on delete cascade;

-- ---------------------------------------------------------------------------
-- Cobro mensual y estado de cada usuario
-- ---------------------------------------------------------------------------
create function public._user_paid(a uuid, per date, cur text) returns numeric
language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce(sum(amount), 0) from platform_moves
  where kind = 'ingreso' and account_id = a and period = to_char(per, 'YYYY-MM') and currency = cur
$$;

-- Deportista exento: está en algún club y ninguno de sus clubes cobra mensualidad (categoría con mensualidad o cuota fijada por deportista).
create function public._user_exempt(a public.accounts) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select a.type = 'jugador'
    and exists (select 1 from players p join memberships m on m.player_id = p.id where p.account_id = a.user_id and m.status in ('habil', 'suspendido'))
    and not exists (select 1 from players p join memberships m on m.player_id = p.id
                    where p.account_id = a.user_id and m.status in ('habil', 'suspendido')
                      and (exists (select 1 from teams t where t.club_id = m.club_id and t.mensualidad > 0)
                           or exists (select 1 from records r where r.kind = 'feeRules' and r.id like 'fee\_' || m.club_id || '\_%')))
$$;

-- Quién paga por la cuenta u: el directivo activo de un club lo paga la cuenta del club; el resto se paga a sí mismo.
create function public._payer(u uuid) returns uuid
language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce((select c.owner_id from club_directors d join clubs c on c.id = d.club_id
                   where d.account_id = u and d.active and c.owner_id is not null and c.owner_id <> u limit 1), u)
$$;

-- Usuarios que paga la cuenta en un mes: 0 si la paga otra cuenta; el club (o federación), su cuenta más cada directivo activo
-- con cuenta creada a más tardar ese mes; el resto, 1. Sin mes, el mes en curso.
create function public._user_units(a public.accounts, per date default null) returns int
language sql stable security definer set search_path = public, pg_temp as $$
  select case
    when public._payer(a.user_id) <> a.user_id then 0
    when a.type in ('club', 'federacion') then 1 + (
      select count(distinct d.account_id)::int from club_directors d join clubs c on c.id = d.club_id join accounts x on x.user_id = d.account_id
      where c.owner_id = a.user_id and d.active and d.account_id <> a.user_id
        and x.created_at < (coalesce(per, date_trunc('month', current_date)::date) + interval '1 month'))
    else 1 end
$$;

-- Tarifa por país por cada usuario que paga la cuenta, menos la mejor promoción vigente y, si la cuenta es de un club, los descuentos de ese club.
create function public._user_amount(a public.accounts, per date) returns numeric
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  st platform_settings; pct numeric; tot numeric; d platform_discounts; n int := public._user_units(a, per);
  fin date := (per + interval '1 month - 1 day')::date; cur text := case when a.country = 'CL' then 'CLP' else 'USD' end;
  meses int := (extract(year from per)::int - extract(year from a.created_at)::int) * 12 + extract(month from per)::int - extract(month from a.created_at)::int;
begin
  if n = 0 or public._user_exempt(a) then return 0; end if;
  select * into st from platform_settings where id = 1;
  select coalesce(max(case
      when p.kind = 'pct' and p.starts <= fin and (p.ends is null or p.ends >= per) then p.value
      when p.kind = 'meses' and a.created_at::date >= p.starts and (p.ends is null or a.created_at::date <= p.ends) and meses between 0 and p.value - 1 then 100
      else 0 end), 0) into pct
    from platform_promos p
    where p.active and (p.scope = 'todos' or (p.scope = 'CL' and a.country = 'CL') or (p.scope = 'intl' and a.country <> 'CL'));
  tot := (case when cur = 'CLP' then st.price_clp else st.price_usd end) * n * (1 - pct / 100);
  for d in select x.* from platform_discounts x join clubs c on c.id = x.club_id
           where c.owner_id = a.user_id and x.active and x.starts <= fin and (x.ends is null or x.ends >= per) order by x.created_at loop
    tot := case when d.kind = 'pct' then tot * (1 - d.value / 100) else tot - d.value end;
  end loop;
  return greatest(0, case when cur = 'CLP' then round(tot) else round(tot, 2) end);
end $$;

-- Crea los cobros que faltan desde el inicio del cobro (o el alta de la cuenta) hasta este mes.
-- El mes en curso se recalcula mientras no tenga pagos; los meses cerrados quedan como se cobraron.
create function public._user_bill(p_acct uuid default null) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare a accounts; st platform_settings; per date; mes date := date_trunc('month', current_date)::date; cur text; ex boolean;
begin
  select * into st from platform_settings where id = 1;
  for a in select * from accounts where p_acct is null or user_id = p_acct loop
    per := greatest(st.billing_start, date_trunc('month', a.created_at)::date);
    cur := case when a.country = 'CL' then 'CLP' else 'USD' end;
    ex := public._user_exempt(a);
    while per <= mes loop
      insert into user_charges (account_id, period, amount, currency, exempt, users)
      values (a.user_id, per, public._user_amount(a, per), cur, ex, public._user_units(a, per))
      on conflict (account_id, period) do update set amount = excluded.amount, currency = excluded.currency, exempt = excluded.exempt,
        users = excluded.users, updated_at = now()
        where user_charges.period = mes and public._user_paid(user_charges.account_id, user_charges.period, user_charges.currency) = 0;
      per := (per + interval '1 month')::date;
    end loop;
  end loop;
end $$;

-- Meses vencidos sin pagar completos. Un mes con pago informado pendiente no cuenta mientras My Club lo revisa.
create function public._user_owed(a uuid) returns int
language sql stable security definer set search_path = public, pg_temp as $$
  select count(*)::int from user_charges ch
  where ch.account_id = a and ch.amount > 0 and (ch.period + interval '1 month')::date <= current_date
    and public._user_paid(ch.account_id, ch.period, ch.currency) < ch.amount
    and not exists (select 1 from platform_reports r where r.account_id = a and r.status = 'pendiente' and ch.period = any (r.periods))
$$;

create function public._user_state_own(a uuid) returns text
language sql stable security definer set search_path = public, pg_temp as $$
  select case ac.platform_status when 'habil' then 'habil' when 'inhabilitado' then 'inhabilitado'
    else (select case when n >= 3 then 'inhabilitado' when n = 2 then 'revision' else 'habil' end from (select public._user_owed(a) n) x) end
  from accounts ac where ac.user_id = a
$$;

-- El estado de una cuenta es el de quien la paga (un directivo tiene el estado de su club), salvo que My Club lo fije a mano.
create function public._user_state(a uuid) returns text
language sql stable security definer set search_path = public, pg_temp as $$
  select case when ac.platform_status <> 'auto' or public._payer(a) = a then public._user_state_own(a)
    else public._user_state_own(public._payer(a)) end
  from accounts ac where ac.user_id = a
$$;

-- El estado de un club es el de su cuenta.
create or replace function public._club_owed(c uuid) returns int
language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce((select public._user_owed(owner_id) from clubs where id = c), 0)
$$;
create or replace function public._club_state(c uuid) returns text
language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce((select public._user_state(owner_id) from clubs where id = c), 'habil')
$$;

-- Una cuenta inhabilitada no cambia datos: solo ve y paga. Eliminar la cuenta sigue permitido (exigencia de las tiendas).
create or replace function public._club_inactive_guard() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if auth.uid() is null or coalesce(current_setting('myclub.borrando', true), '') = '1' then return coalesce(new, old); end if;
  if public._user_state(auth.uid()) = 'inhabilitado' then
    raise exception 'Tu cuenta está inhabilitada por mensualidades de My Club impagas: paga para volver a usarla.';
  end if;
  return coalesce(new, old);
end $$;
create trigger club_inactive_guard before insert or update or delete on public.players for each row execute function public._club_inactive_guard();
create trigger club_inactive_guard before insert or update or delete on public.survey_responses for each row execute function public._club_inactive_guard();

create or replace function public.delete_my_account() returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare uid uuid := auth.uid();
begin
  if uid is null then raise exception 'Debes iniciar sesión.'; end if;
  perform set_config('myclub.borrando', '1', true);
  delete from clubs c where c.owner_id = uid and not exists (
    select 1 from memberships m where m.club_id = c.id and m.status in ('habil', 'suspendido')
  );
  perform public._audit('account.delete', uid);
  delete from auth.users where id = uid;
end $$;

-- ---------------------------------------------------------------------------
-- Lo que ve y hace cada usuario
-- ---------------------------------------------------------------------------
create function public.my_billing() returns jsonb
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

-- Los meses que el usuario elige pagar: con saldo, de una sola moneda y sin un pago informado pendiente.
create function public._my_periods(u uuid, p_periods text[]) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare per date[]; n int; tot numeric; curs text[];
begin
  select coalesce(array_agg(distinct (x || '-01')::date), '{}') into per
    from unnest(coalesce(p_periods, '{}')) x where x ~ '^[0-9]{4}-(0[1-9]|1[0-2])$';
  if cardinality(per) = 0 then raise exception 'Elige qué meses pagas.'; end if;
  perform public._user_bill(u);
  select count(*), sum(ch.amount - public._user_paid(ch.account_id, ch.period, ch.currency)), array_agg(distinct ch.currency)
    into n, tot, curs
    from user_charges ch where ch.account_id = u and ch.period = any (per) and public._user_paid(ch.account_id, ch.period, ch.currency) < ch.amount;
  if n <> cardinality(per) then raise exception 'Alguno de esos meses no tiene saldo por pagar.'; end if;
  if cardinality(curs) > 1 then raise exception 'Paga por separado los meses en pesos y en dólares.'; end if;
  if exists (select 1 from platform_reports r where r.account_id = u and r.status = 'pendiente' and r.periods && per) then
    raise exception 'Ya informaste el pago de alguno de esos meses: espera la confirmación de My Club.';
  end if;
  return jsonb_build_object('periods', to_jsonb(per), 'total', tot, 'currency', curs[1]);
end $$;

-- El usuario indica su país: Chile paga en pesos y el resto en dólares. Los meses ya cerrados no cambian de moneda.
create function public.set_my_country(p_country text) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare u uuid := public._payer(auth.uid()); v text := upper(coalesce(p_country, ''));
begin
  if v !~ '^[A-Z]{2}$' then raise exception 'Elige un país.'; end if;
  if u <> auth.uid() then raise exception 'El país lo define la cuenta del club, que paga tu mensualidad.'; end if;
  update accounts set country = v where user_id = u;
  if not found then raise exception 'Debes iniciar sesión con tu cuenta.'; end if;
  update clubs set country = v where owner_id = u and exists (select 1 from accounts where user_id = u and type = 'club');
  return public.my_billing();
end $$;

-- El usuario informa que pagó (link de pago, transferencia u otra forma). Queda hábil de inmediato; My Club confirma o rechaza.
create function public.my_report_payment(p jsonb) returns uuid
language plpgsql security definer set search_path = public, pg_temp as $$
declare me uuid := auth.uid(); u uuid := public._payer(auth.uid()); x jsonb; v_id uuid;
begin
  if me is null or not exists (select 1 from accounts where user_id = me) then raise exception 'Debes iniciar sesión con tu cuenta.'; end if;
  x := public._my_periods(u, array(select jsonb_array_elements_text(coalesce(p -> 'periods', '[]'))));
  insert into platform_reports (account_id, periods, amount, currency, method, reference, created_by)
  values (u, array(select (jsonb_array_elements_text(x -> 'periods'))::date), (x ->> 'total')::numeric, x ->> 'currency',
          left(public._m_txt(p, 'method'), 80), left(public._m_txt(p, 'reference'), 120), me)
  returning id into v_id;
  return v_id;
end $$;

-- Pago con Mercado Pago (solo en pesos y cuando My Club lo activa). Lo llama la función myclub-pagar.
create function public.my_mp_start(p_periods text[]) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare me uuid := auth.uid(); u uuid := public._payer(auth.uid()); x jsonb; v_id uuid; nom text; per date[]; tot numeric;
begin
  if me is null or not exists (select 1 from accounts where user_id = me) then raise exception 'Debes iniciar sesión con tu cuenta.'; end if;
  if not (select online_pay from platform_settings where id = 1) then raise exception 'El pago en línea aún no está disponible. Usa otra forma de pago.'; end if;
  x := public._my_periods(u, p_periods);
  if x ->> 'currency' <> 'CLP' then raise exception 'El pago con Mercado Pago es solo en pesos chilenos. Usa otra forma de pago.'; end if;
  per := array(select (jsonb_array_elements_text(x -> 'periods'))::date);
  tot := round((x ->> 'total')::numeric);
  if tot <= 0 then raise exception 'No hay saldo por pagar.'; end if;
  insert into platform_mp_payments (account_id, periods, amount, created_by) values (u, per, tot::bigint, me) returning id into v_id;
  select name into nom from accounts where user_id = u;
  return jsonb_build_object('id', v_id, 'amount', tot::bigint, 'club', u,
    'title', left('Mensualidad My Club · ' || nom || ' · ' || (select string_agg(to_char(y, 'MM-YYYY'), ', ' order by y) from unnest(per) y), 250));
end $$;

-- Compatibilidad: la función myclub-pagar ya desplegada y las versiones anteriores de la app usan estos nombres.
create or replace function public.club_mp_start(p_periods text[]) returns jsonb
language sql security definer set search_path = public, pg_temp as $$ select public.my_mp_start(p_periods) $$;
create or replace function public.club_billing() returns jsonb
language sql security definer set search_path = public, pg_temp as $$ select public.my_billing() $$;
create or replace function public.club_report_payment(p jsonb) returns uuid
language sql security definer set search_path = public, pg_temp as $$ select public.my_report_payment(p) $$;

-- Reparte un pago entre los meses de la cuenta, del más antiguo al más nuevo; lo que sobra queda como saldo a favor.
create function public._user_apply(u uuid, per date[], cur text, monto numeric, descr text, quien text) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_ch record; v_left numeric := monto; v_pay numeric; v_last date;
begin
  for v_ch in select ch.*, ch.amount - public._user_paid(ch.account_id, ch.period, ch.currency) as saldo
              from user_charges ch where ch.account_id = u and ch.period = any (per) and ch.currency = cur order by ch.period loop
    v_last := v_ch.period;
    v_pay := least(v_left, greatest(v_ch.saldo, 0));
    if v_pay > 0 then
      insert into platform_moves (kind, date, amount, currency, category, account_id, period, description, created_by)
      values ('ingreso', current_date, v_pay, cur, 'Mensualidad de usuario', u, to_char(v_ch.period, 'YYYY-MM'), left(descr, 300), quien);
      v_left := v_left - v_pay;
    end if;
  end loop;
  if v_left > 0 then
    insert into platform_moves (kind, date, amount, currency, category, account_id, period, description, created_by)
    values ('ingreso', current_date, v_left, cur, 'Mensualidad de usuario', u, to_char(coalesce(v_last, per[1]), 'YYYY-MM'),
            left(descr || ' (saldo a favor)', 300), quien);
  end if;
end $$;

-- Solo la función myclub-webhook (clave de servicio). Repetir la misma confirmación no vuelve a aplicar el pago.
create or replace function public.platform_mp_confirm(p_id uuid, p_amount bigint, p_ref text) returns text
language plpgsql security definer set search_path = public, pg_temp as $$
declare pay platform_mp_payments;
begin
  if coalesce(p_ref, '') !~ '^[0-9A-Za-z_-]{1,60}$' then raise exception 'Referencia de pago no válida.'; end if;
  select * into pay from platform_mp_payments where id = p_id for update;
  if not found or pay.status <> 'pendiente' or pay.account_id is null then return null; end if;
  if exists (select 1 from platform_mp_payments where provider_ref = p_ref) then return null; end if;
  if pay.amount <> p_amount then raise exception 'El monto confirmado no coincide.'; end if;
  perform public._user_apply(pay.account_id, pay.periods, 'CLP', pay.amount, 'Mercado Pago · ' || p_ref, 'Mercado Pago');
  update platform_mp_payments set status = 'aprobado', provider_ref = p_ref, resolved_at = now() where id = p_id;
  perform public._notify(pay.account_id, null, 'Recibimos el pago de tu mensualidad de My Club con Mercado Pago. ¡Gracias!', '/mi-mensualidad');
  return p_id::text;
end $$;

-- ---------------------------------------------------------------------------
-- Panel Master
-- ---------------------------------------------------------------------------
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
      'state', public._club_state(c.id), 'owed', public._club_owed(c.id)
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

-- p_kind: tarifas, link, pais, descuento, promocion, movimiento, estado, metodo, reporte, usuario. Devuelve el id guardado.
create or replace function public.master_save(p_kind text, p jsonb) returns text
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  r platform_admins; v_id uuid := case when public._m_txt(p, 'id') ~ '^[0-9a-f-]{36}$' then (p ->> 'id')::uuid end;
  v_num numeric; v_txt text; v_per text[]; v_old platform_admins; v_mail text;
  v_rep platform_reports; v_owner uuid; v_data jsonb; v_acc uuid;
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
    r := public._master_need('promociones');
    if v_id is null then
      insert into platform_promos (name, kind, value, scope, starts, ends, active, created_by)
      values (public._m_txt(p, 'name'), p ->> 'kind', public._m_num(p, 'value'), coalesce(p ->> 'scope', 'todos'),
              coalesce(public._m_date(p, 'starts'), current_date), public._m_date(p, 'ends'), coalesce((p ->> 'active')::boolean, true), r.email) returning id into v_id;
    else
      update platform_promos set name = public._m_txt(p, 'name'), kind = p ->> 'kind', value = public._m_num(p, 'value'), scope = coalesce(p ->> 'scope', scope),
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

revoke execute on function public._user_paid(uuid, date, text), public._user_exempt(public.accounts), public._user_amount(public.accounts, date),
  public._user_bill(uuid), public._user_owed(uuid), public._user_state(uuid), public._user_state_own(uuid), public._payer(uuid), public._user_units(public.accounts, date), public._my_periods(uuid, text[]),
  public._user_apply(uuid, date[], text, numeric, text, text), public.set_my_country(text), public.my_billing(), public.my_report_payment(jsonb), public.my_mp_start(text[]),
  public.club_mp_start(text[]), public.club_billing(), public.club_report_payment(jsonb), public.platform_mp_confirm(uuid, bigint, text),
  public._club_owed(uuid), public._club_state(uuid), public._club_inactive_guard(), public.delete_my_account(),
  public.master_data(), public.master_save(text, jsonb) from public, anon, authenticated;
grant execute on function public.set_my_country(text), public.my_billing(), public.my_report_payment(jsonb), public.my_mp_start(text[]), public.club_mp_start(text[]),
  public.club_billing(), public.club_report_payment(jsonb), public.delete_my_account(), public.master_data(), public.master_save(text, jsonb) to authenticated;
grant execute on function public.platform_mp_confirm(uuid, bigint, text) to service_role;

commit;
