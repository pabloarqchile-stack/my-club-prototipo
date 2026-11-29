// Crea en Mercado Pago el cobro de la mensualidad de My Club que el club eligió pagar.
// El monto sale de la base (club_mp_start, con la sesión del club), nunca del navegador.
// El dinero va a la cuenta de Mercado Pago de My Club: su Access Token es el secreto MP_MYCLUB_TOKEN.
// Se despliega con "Verify JWT" apagado: la sesión la valida la base al llamar a club_mp_start.

const SUPABASE_URL = Deno.env.get('SUPABASE_URL') ?? '';
const ANON_KEY = Deno.env.get('SUPABASE_ANON_KEY') ?? '';
const MP_TOKEN = Deno.env.get('MP_MYCLUB_TOKEN') ?? '';
const APP_URL = Deno.env.get('APP_URL') ?? 'https://demo.app-myclub.cl/';
// Solo se vuelve a una de estas direcciones después de pagar.
const ORIGENES = ['https://demo.app-myclub.cl', 'https://app-myclub.cl', 'https://www.app-myclub.cl', 'https://pabloarqchile-stack.github.io'];
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

const cors = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Headers': 'authorization, apikey, content-type',
  'Access-Control-Allow-Methods': 'POST, OPTIONS',
};
const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { ...cors, 'Content-Type': 'application/json' } });

const volver = (back: unknown) => {
  try {
    const u = new URL(String(back));
    if (ORIGENES.includes(u.origin)) return u.origin + u.pathname;
  } catch { /* dirección inválida: se usa la de siempre */ }
  return APP_URL;
};

Deno.serve(async (req) => {
  if (req.method === 'OPTIONS') return new Response(null, { headers: cors });
  if (req.method !== 'POST') return json(405, { message: 'Método no permitido.' });
  if (!MP_TOKEN) return json(503, { message: 'El pago en línea aún no está activado. Usa otra forma de pago.' });

  const auth = req.headers.get('Authorization') ?? '';
  if (!auth.startsWith('Bearer ')) return json(401, { message: 'Debes iniciar sesión.' });

  const { periods, back } = await req.json().catch(() => ({ periods: null, back: null }));
  if (!Array.isArray(periods) || !periods.length || periods.length > 36) return json(400, { message: 'Elige qué meses pagas.' });

  const start = await fetch(`${SUPABASE_URL}/rest/v1/rpc/club_mp_start`, {
    method: 'POST',
    headers: { apikey: ANON_KEY, Authorization: auth, 'Content-Type': 'application/json' },
    body: JSON.stringify({ p_periods: periods.map(String) }),
  });
  const pago = await start.json().catch(() => ({}));
  if (!start.ok) return json(400, { message: pago.message ?? 'No pudimos preparar el pago.' });
  if (!UUID.test(String(pago.id)) || !Number.isInteger(pago.amount) || pago.amount <= 0) return json(400, { message: 'No pudimos preparar el pago.' });

  const url = volver(back) + '?pago=myclub#/d/myclub';
  const pref = await fetch('https://api.mercadopago.com/checkout/preferences', {
    method: 'POST',
    headers: { Authorization: `Bearer ${MP_TOKEN}`, 'Content-Type': 'application/json', 'X-Idempotency-Key': pago.id },
    body: JSON.stringify({
      items: [{ id: 'mensualidad-myclub', title: pago.title, quantity: 1, unit_price: pago.amount, currency_id: 'CLP' }],
      external_reference: pago.id,
      notification_url: `${SUPABASE_URL}/functions/v1/myclub-webhook`,
      back_urls: { success: url, failure: url, pending: url },
      auto_return: 'approved',
      statement_descriptor: 'MY CLUB',
      metadata: { club: pago.club },
    }),
  });
  const data = await pref.json().catch(() => ({}));
  if (pref.status === 401) return json(502, { message: 'La cuenta de Mercado Pago de My Club no está bien conectada. Usa otra forma de pago.' });
  if (!pref.ok || !data.init_point) return json(502, { message: 'Mercado Pago no pudo iniciar el pago. Intenta de nuevo en unos minutos.' });
  return json(200, { url: data.init_point });
});
