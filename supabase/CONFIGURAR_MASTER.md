# Activar el panel Master (administración de My Club)

El panel Master solo existe con la base de datos conectada: no aparece en el demo ni en el registro.
Se entra por el ingreso normal con el email y la clave de Supabase Auth de una persona que esté en `platform_admins`.

## 1. Base de datos
SQL Editor → New query → pega todo `supabase/migrations/20261128120000_master.sql` → Run.
Supabase advierte de una operación destructiva: es por la línea `revoke`, que solo quita permisos.

## 2. Usuario dueño
El dueño tiene todos los accesos y no se puede quitar ni desactivar desde la app. Se agrega solo aquí, nunca en el repositorio:

```sql
insert into public.platform_admins (email, name, owner) values ('email-del-dueño', 'Nombre', true);
```

El email debe escribirse en minúsculas. Si ya tiene cuenta de My Club, entra con esa misma clave y desde el panel puede ir a su cuenta.
Para cambiar la clave: en el ingreso, RECUPERAR MI CLAVE. Nunca guardes una clave en `config.js` ni en el código.

## 3. Otros usuarios Master
Desde el panel: Más → Usuarios Master → Agregar usuario, con sus accesos. Si la persona no tiene cuenta en My Club,
crea su clave en `https://demo.app-myclub.cl/#/master-clave` con ese mismo email.

## Modelo de cobro (por usuario, desde diciembre de 2026)
- Deportistas, apoderados, entrenadores (profesores y cuerpo técnico) y proveedores pagan su propia cuota cada mes.
- El club y la federación pagan una cuota por cada usuario que entra con su perfil: su propia cuenta y cada directivo activo con cuenta. El directivo no paga aparte: tiene el estado del club y su botón PAGAR paga la mensualidad del club. El club no paga por sus deportistas ni apoderados.
- Un directivo que el club desactiva deja de contar para el club y pasa a pagar su propia cuota.
- Chile: `price_clp` pesos por usuario al mes (parte en $1.000). Fuera de Chile: `price_usd` dólares (parte en US$ 1). Se cambian en Tarifas.
- El país de cada cuenta (parte en Chile) define la moneda. El usuario lo cambia en Mensualidad My Club; tú, en Cuentas → cuenta.
- Exentos: los deportistas cuyos clubes no cobran mensualidad. Un deportista sin club paga.
- A cada usuario se le aplica la mejor promoción vigente; los descuentos de un club se aplican a la cuenta de ese club.
- Se cobra desde el mes en que se aplicó la migración `cobro_por_usuario` (o desde el alta de la cuenta); no se cobran meses anteriores. Cada mes vence el último día.
- Estado de cada usuario: 0 o 1 mes vencido Hábil, 2 En revisión (la app se ve en gris, sigue funcionando y aparece el botón PAGAR amarillo), 3 o más Inhabilitado (todo bloqueado, solo el botón PAGAR rojo). Solo el dueño puede fijarlo a mano (Cuentas → cuenta → Cambiar estado).
- Al pagar con Mercado Pago, o al tocar "Ya pagué", la cuenta queda hábil de inmediato. Confirmas los pagos informados en Ingresos y egresos → Pagos informados por confirmar; si rechazas uno, la deuda vuelve.

## Link de pago de los botones PAGAR
En Más → Formas de pago → Link de pago de los botones PAGAR, pega el link (debe empezar con https://) y toca Vincular link.
Lo abren los botones PAGAR de todos los usuarios en los tres estados. Puede llevar `{monto}`, `{meses}` e `{id}`, que se reemplazan
por el total a pagar, los meses y el ID del usuario, por ejemplo `https://tu-link-de-pago?monto={monto}&ref={id}`.
Si tu link tiene un monto fijo, úsalo sin esas marcas.

## 4. Formas de pago de My Club
Además del link de pago, puedes agregar otras en Más → Formas de pago (cuenta para transferencias, link de pago u otras instrucciones).
