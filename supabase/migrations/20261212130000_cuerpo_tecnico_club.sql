-- My Club · La mensualidad del cuerpo técnico la paga el club, igual que la de sus directivos
-- Antes el entrenador (profesor o integrante del cuerpo técnico) pagaba su propia cuota. Ahora, si tiene vínculo aceptado
-- con un club, su cuota es deuda del club: el club paga una cuota más por él, y el entrenador no paga aparte y tiene el
-- estado de la cuenta del club (como el directivo). El entrenador sin club sigue pagando su propia cuota.
-- Si está vinculado a varios clubes, lo paga el club con el que se vinculó primero (no se cobra dos veces).
-- Solo cuenta el vínculo aceptado por ambas partes (links): una ficha de cuerpo técnico cargada por el club sin vínculo
-- no cambia quién paga, para que un club no pueda bloquear la cuenta de alguien que no se vinculó con él.
-- El cambio rige desde el mes en curso (si no tiene pagos); los meses cerrados quedan como se cobraron.
begin;

-- Quién paga por la cuenta u: el directivo activo lo paga su club; el entrenador vinculado, el club con el que se vinculó
-- primero; el resto se paga a sí mismo.
create or replace function public._payer(u uuid) returns uuid
language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce(
    (select c.owner_id from club_directors d join clubs c on c.id = d.club_id
      where d.account_id = u and d.active and c.owner_id is not null and c.owner_id <> u order by d.created_at, c.created_at limit 1),
    (select c.owner_id from links l join accounts a on a.user_id = l.account_id join clubs c on c.id = l.club_id
      where l.account_id = u and l.status = 'aceptada' and a.type = 'entrenador' and c.owner_id is not null and c.owner_id <> u
      order by l.created_at, c.created_at limit 1),
    u)
$$;

-- Usuarios que paga la cuenta en un mes: 0 si la paga otra cuenta; el club (o federación), su cuenta más cada directivo
-- activo y cada entrenador vinculado que paga este club, con cuenta creada a más tardar ese mes; el resto, 1.
create or replace function public._user_units(a public.accounts, per date default null) returns int
language sql stable security definer set search_path = public, pg_temp as $$
  select case
    when public._payer(a.user_id) <> a.user_id then 0
    when a.type in ('club', 'federacion') then 1 + (
      select count(distinct x.user_id)::int from (
        select d.account_id u from club_directors d join clubs c on c.id = d.club_id
          where c.owner_id = a.user_id and d.active and d.account_id is not null
        union select l.account_id from links l join clubs c on c.id = l.club_id
          where c.owner_id = a.user_id and l.status = 'aceptada') y
      join accounts x on x.user_id = y.u
      where x.user_id <> a.user_id and public._payer(x.user_id) = a.user_id
        and x.created_at < (coalesce(per, date_trunc('month', current_date)::date) + interval '1 month'))
    else 1 end
$$;

commit;
