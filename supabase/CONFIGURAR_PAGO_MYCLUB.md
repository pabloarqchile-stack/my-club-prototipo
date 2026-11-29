# Activar el pago en línea de la mensualidad de My Club (Mercado Pago)

Los clubes de Chile pagan su mensualidad a My Club con tarjeta de crédito, débito o saldo de Mercado Pago.
El dinero llega a la cuenta de Mercado Pago de My Club y el pago queda registrado solo en Ingresos y egresos: no hay que confirmarlo.
Los clubes en dólares siguen pagando con las otras formas de pago y "Avisar que pagué".

Ninguna clave se pega en la app, en el código ni en el chat: solo en los paneles indicados.

## 1. Cuenta de Mercado Pago de My Club (la haces tú)
1. Crea una cuenta de Mercado Pago **de empresa** con el RUT de la sociedad dueña de My Club. Verifica la identidad y agrega la cuenta bancaria de la empresa para retirar.
2. En la configuración de costos y plazos de cobro elige recibir el dinero **en 10 días** (2,89% + IVA) en vez de al instante (3,19% + IVA).
3. Entra a https://www.mercadopago.cl/developers → **Tus integraciones** → **Crear aplicación**.
   - Nombre: `My Club mensualidades`
   - Tipo de pago: pagos en línea, producto **Checkout Pro**.
4. En la aplicación, **Credenciales de producción** → actívalas (pide datos del negocio; sitio web `https://app-myclub.cl`).
5. Copia el **Access Token de producción** (empieza con `APP_USR-`). Solo para el paso 3.

## 2. Base de datos
Supabase → SQL Editor → New query → pega todo `supabase/migrations/20261130120000_pago_myclub_mp.sql` → Run.

## 3. Secretos de las funciones
Supabase → Edge Functions → **Secrets** → Add new secret:
- `MP_MYCLUB_TOKEN` = el Access Token de producción del paso 1.5
- `APP_URL` = `https://demo.app-myclub.cl/` (o la dirección donde esté la app)

## 4. Funciones
Edge Functions → Deploy a new function → Via Editor, dos veces:
- `myclub-pagar` con el código de `supabase/functions/myclub-pagar/index.ts`
- `myclub-webhook` con el código de `supabase/functions/myclub-webhook/index.ts`

En la pestaña Settings de **cada una**, apaga **"Verify JWT with legacy secret"** y guarda.
`myclub-pagar` valida la sesión del club en la base; a `myclub-webhook` la llama Mercado Pago, que no tiene sesión.

## 5. Avisos de Mercado Pago
En la aplicación de Mercado Pago → **Webhooks** → Configurar notificaciones (modo productivo):
- URL: `https://plehacherjnbhnodykmy.supabase.co/functions/v1/myclub-webhook`
- Evento: **Pagos**
- Guarda y copia la **clave secreta** que muestra. En Supabase → Edge Functions → Secrets agrega `MP_MYCLUB_WEBHOOK_SECRET` con esa clave.

Cada cobro también le indica a Mercado Pago esta misma dirección, así que los avisos llegan aunque este paso falte;
la clave secreta agrega la revisión de la firma. En cualquier caso la función consulta el pago a Mercado Pago antes de registrarlo.

## 6. Mostrar el botón a los clubes
Panel Master → Más → Formas de pago → **Activar pago en línea**. Se puede apagar ahí mismo en cualquier momento.

## 7. Probar
Haz un pago real pequeño: en un club de prueba con un deportista hábil, entra a Mensualidad My Club, elige un mes y paga.
Al volver a la app, en unos segundos el mes queda pagado, el club recibe un aviso y en el panel Master aparece el ingreso
"Mercado Pago · <número de operación>". Si no aparece: Edge Functions → `myclub-webhook` → Logs.
