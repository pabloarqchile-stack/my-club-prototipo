// Recibe los avisos de Mercado Pago por los pagos de la mensualidad de My Club.
// No confía en el contenido del aviso: si trae firma la valida (MP_MYCLUB_WEBHOOK_SECRET) y siempre consulta el pago
// a Mercado Pago con el token de My Club. La base compara el monto antes de dar los meses por pagados.
// Se despliega con "Verify JWT" apagado, porque quien llama es Mercado Pago.

const SUPABASE_URL = Deno.env.get('SUPABASE_URL') ?? '';
const SERVICE_KEY = Deno.env.get('SUPABASE_SERVICE_ROLE_KEY') ?? '';
const MP_TOKEN = Deno.env.get('MP_MYCLUB_TOKEN') ?? '';
const SECRET = Deno.env.get('MP_MYCLUB_WEBHOOK_SECRET') ?? '';
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

const ok = () => new Response('ok', { status: 200 });
const reintentar = () => new Response('reintentar', { status: 500 });

const hex = (b: ArrayBuffer) => [...new Uint8Array(b)].map((x) => x.toString(16).padStart(2, '0')).join('');
const igual = (a: string, b: string) => {
  if (a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
};

// Firma de Mercado Pago: x-signature = "ts=...,v1=..." sobre "id:<data.id>;request-id:<x-request-id>;ts:<ts>;".
async function firmaValida(req: Request, dataId: string): Promise<boolean> {
  const sig = req.headers.get('x-signature') ?? '';
  const partes = Object.fromEntries(sig.split(',').map((p) => p.trim().split('=', 2) as [string, string]));
  if (!partes.ts || !partes.v1) return false;
  const rid = req.headers.get('x-request-id');
  const manifest = (dataId ? `id:${/^[0-9a-z]+$/i.test(dataId) ? dataId.toLowerCase() : dataId};` : '') +
    (rid ? `request-id:${rid};` : '') + `ts:${partes.ts};`;
  const key = await crypto.subtle.importKey('raw', new TextEncoder().encode(SECRET), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  return igual(hex(await crypto.subtle.sign('HMAC', key, new TextEncoder().encode(manifest))), partes.v1.toLowerCase());
}

Deno.serve(async (req) => {
  if (req.method !== 'POST' || !SERVICE_KEY || !MP_TOKEN) return ok();

  const url = new URL(req.url);
  const body = await req.json().catch(() => ({}));
  const tipo = body.type ?? body.topic ?? url.searchParams.get('type') ?? url.searchParams.get('topic');
  const id = String(url.searchParams.get('data.id') ?? body?.data?.id ?? url.searchParams.get('id') ?? '');
  if (tipo !== 'payment' || !/^\d{1,30}$/.test(id)) return ok();
  if (SECRET && req.headers.get('x-signature') && !(await firmaValida(req, url.searchParams.get('data.id') ?? id))) {
    return new Response('firma no válida', { status: 401 });
  }

  const res = await fetch(`https://api.mercadopago.com/v1/payments/${id}`, { headers: { Authorization: `Bearer ${MP_TOKEN}` } });
  if (res.status === 404) return ok();
  if (!res.ok) return reintentar();
  const pago = await res.json();
  if (pago.status !== 'approved' || pago.currency_id !== 'CLP' || !UUID.test(String(pago.external_reference ?? ''))) return ok();

  const conf = await fetch(`${SUPABASE_URL}/rest/v1/rpc/platform_mp_confirm`, {
    method: 'POST',
    headers: { apikey: SERVICE_KEY, Authorization: `Bearer ${SERVICE_KEY}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({ p_id: pago.external_reference, p_amount: Math.round(pago.transaction_amount), p_ref: String(pago.id) }),
  });
  // Un error de la base (por ejemplo, un monto que no coincide) no se arregla reintentando: queda en el registro de la función.
  if (conf.status >= 500) return reintentar();
  if (!conf.ok) console.error('platform_mp_confirm', pago.id, await conf.text());
  return ok();
});
