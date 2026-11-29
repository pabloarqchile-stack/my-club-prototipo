-- My Club · Pago en línea de la mensualidad de My Club con Mercado Pago
-- El club elige los meses y paga con tarjeta o saldo de Mercado Pago. El dinero llega a la cuenta de Mercado Pago de My Club:
-- su Access Token es un secreto de las funciones de borde (MP_MYCLUB_TOKEN), nunca está en la base ni en la app.
-- myclub-pagar llama a club_mp_start con la sesión del club (el monto sale de la base) y crea el cobro en Mercado Pago.
-- myclub-webhook consulta el pago a Mercado Pago y llama a platform_mp_confirm con la clave de servicio: compara el monto,
-- reparte el pago entre los meses como ingresos de My Club y el estado del club se recalcula solo.
-- El dueño o un usuario Master con acceso a tarifas muestra u oculta el botón con master_online_pay.
begin;

alter table public.platform_settings add column online_pay boolean not null default false;

create table public.platform_mp_payments (
  id uuid primary key default gen_random_uuid(),
  club_id uuid not null references public.clubs (id) on delete cascade,
  periods date[] not null check (cardinality(periods) between 1 and 36),
  amount bigint not null check (amount > 0),
  status text not null default 'pendiente' check (status in ('pendiente', 'aprobado')),
  provider_ref text unique check (length(provider_ref) <= 60),
  created_by uuid,
  created_at timestamptz not null default now(),
  resolved_at timestamptz
);
create index platform_mp_payments_club on public.platform_mp_payments (club_id, created_at desc);
alter table public.platform_mp_payments enable row level security;
revoke all on public.platform_mp_payments from public, anon, authenticated;

-- El club (o un directivo de finanzas) inicia el pago de uno o más meses en pesos.
create function public.club_mp_start(p_periods text[]) returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare c uuid := public._my_club(); per date[]; n int; tot numeric; curs text[]; v_id uuid; nom text;
begin
  if c is null or not public._club_can(c, 'finanzas') then raise exception 'Solo la cuenta del club o un directivo de finanzas puede pagar la mensualidad.'; end if;
  if not (select online_pay from platform_settings where id = 1) then raise exception 'El pago en línea aún no está disponible. Usa otra forma de pago.'; end if;
  select coalesce(array_agg(distinct (x || '-01')::date), '{}') into per
    from unnest(coalesce(p_periods, '{}')) x where x ~ '^[0-9]{4}-(0[1-9]|1[0-2])$';
  if cardinality(per) = 0 then raise exception 'Elige qué meses pagas.'; end if;
  perform public._platform_bill(c);
  select count(*), sum(ch.amount - public._platform_paid(ch.club_id, ch.period, ch.currency)), array_agg(distinct ch.currency)
    into n, tot, curs
    from platform_charges ch where ch.club_id = c and ch.period = any (per) and public._platform_paid(ch.club_id, ch.period, ch.currency) < ch.amount;
  if n <> cardinality(per) then raise exception 'Alguno de esos meses no tiene saldo por pagar.'; end if;
  if curs <> array['CLP'] then raise exception 'El pago con Mercado Pago es solo en pesos chilenos. Usa otra forma de pago.'; end if;
  if exists (select 1 from platform_reports r where r.club_id = c and r.status = 'pendiente' and r.periods && per) then
    raise exception 'Ya informaste el pago de alguno de esos meses: espera la confirmación de My Club.';
  end if;
  tot := round(tot);
  if tot <= 0 then raise exception 'No hay saldo por pagar.'; end if;
  insert into platform_mp_payments (club_id, periods, amount, created_by) values (c, per, tot::bigint, auth.uid()) returning id into v_id;
  select coalesce(nullif(short, ''), name) into nom from clubs where id = c;
  return jsonb_build_object('id', v_id, 'amount', tot::bigint, 'club', c,
    'title', left('Mensualidad My Club · ' || nom || ' · ' ||
      (select string_agg(to_char(x, 'MM-YYYY'), ', ' order by x) from unnest(per) x), 250));
end $$;

-- Solo la función myclub-webhook (clave de servicio). Repetir la misma confirmación no vuelve a aplicar el pago.
create function public.platform_mp_confirm(p_id uuid, p_amount bigint, p_ref text) returns text
language plpgsql security definer set search_path = public, pg_temp as $$
declare pay platform_mp_payments; v_ch record; v_left numeric; v_pay numeric; v_last date; v_owner uuid;
begin
  if coalesce(p_ref, '') !~ '^[0-9A-Za-z_-]{1,60}$' then raise exception 'Referencia de pago no válida.'; end if;
  select * into pay from platform_mp_payments where id = p_id for update;
  if not found or pay.status <> 'pendiente' then return null; end if;
  if exists (select 1 from platform_mp_payments where provider_ref = p_ref) then return null; end if;
  if pay.amount <> p_amount then raise exception 'El monto confirmado no coincide.'; end if;
  v_left := pay.amount;
  -- Del mes más antiguo al más nuevo; si algún mes se pagó por otra vía mientras tanto, queda como saldo a favor.
  for v_ch in select ch.*, ch.amount - public._platform_paid(ch.club_id, ch.period, ch.currency) as saldo
              from platform_charges ch where ch.club_id = pay.club_id and ch.period = any (pay.periods) and ch.currency = 'CLP' order by ch.period loop
    v_last := v_ch.period;
    v_pay := least(v_left, greatest(v_ch.saldo, 0));
    if v_pay > 0 then
      insert into platform_moves (kind, date, amount, currency, category, club_id, period, description, created_by)
      values ('ingreso', current_date, v_pay, 'CLP', 'Pago de club', pay.club_id, to_char(v_ch.period, 'YYYY-MM'), 'Mercado Pago · ' || p_ref, 'Mercado Pago');
      v_left := v_left - v_pay;
    end if;
  end loop;
  if v_left > 0 then
    insert into platform_moves (kind, date, amount, currency, category, club_id, period, description, created_by)
    values ('ingreso', current_date, v_left, 'CLP', 'Pago de club', pay.club_id, to_char(coalesce(v_last, pay.periods[1]), 'YYYY-MM'),
            'Mercado Pago (saldo a favor) · ' || p_ref, 'Mercado Pago');
  end if;
  update platform_mp_payments set status = 'aprobado', provider_ref = p_ref, resolved_at = now() where id = p_id;
  select owner_id into v_owner from clubs where id = pay.club_id;
  perform public._notify(v_owner, pay.club_id, 'Recibimos el pago de tu mensualidad de My Club con Mercado Pago. ¡Gracias!', '/d/myclub');
  return p_id::text;
end $$;

-- Muestra u oculta el botón de pago en línea a los clubes.
create function public.master_online_pay(p_on boolean) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
declare r platform_admins;
begin
  r := public._master_need('tarifas');
  update platform_settings set online_pay = coalesce(p_on, false), updated_at = now() where id = 1;
  return coalesce(p_on, false);
end $$;

-- Lo mismo de antes, más 'online' (si el botón de pago en línea está activo).
create or replace function public.club_billing() returns jsonb
language plpgsql security definer set search_path = public, pg_temp as $$
declare c uuid := public._my_club(); cl clubs;
begin
  if c is null then return null; end if;
  perform public._platform_bill(c);
  select * into cl from clubs where id = c;
  return jsonb_build_object('club', c, 'state', public._club_state(c), 'manual', cl.platform_status, 'owed', public._club_owed(c),
    'canPay', public._club_can(c, 'finanzas'),
    'online', (select online_pay from platform_settings where id = 1),
    'charges', (select coalesce(jsonb_agg(jsonb_build_object('period', to_char(ch.period, 'YYYY-MM'), 'amount', ch.amount, 'currency', ch.currency,
        'players', ch.active_players, 'paid', public._platform_paid(ch.club_id, ch.period, ch.currency)) order by ch.period desc), '[]')
      from platform_charges ch where ch.club_id = c),
    'methods', (select coalesce(jsonb_agg(jsonb_build_object('id', m.id, 'kind', m.kind, 'name', m.name, 'data', m.data) order by m.created_at), '[]')
      from platform_pay_methods m where m.active),
    'reports', (select coalesce(jsonb_agg(jsonb_build_object('id', r.id, 'periods', r.periods, 'amount', r.amount, 'currency', r.currency, 'method', r.method,
        'reference', r.reference, 'status', r.status, 'note', r.note, 'date', r.created_at::date) order by r.created_at desc), '[]')
      from (select * from platform_reports where club_id = c order by created_at desc limit 24) r));
end $$;

revoke execute on function public.club_mp_start(text[]), public.platform_mp_confirm(uuid, bigint, text), public.master_online_pay(boolean),
  public.club_billing() from public, anon, authenticated;
grant execute on function public.club_mp_start(text[]), public.master_online_pay(boolean), public.club_billing() to authenticated;
grant execute on function public.platform_mp_confirm(uuid, bigint, text) to service_role;

commit;
