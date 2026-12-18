'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('http');
const os = require('os');
const fs = require('fs');
const path = require('path');
const { crearServidor } = require('../servidor');

const HTML = path.resolve(__dirname, '..', '..', 'NutriBox.html');
const TOK = { staff: 'tok-staff-123', phone: 'tok-phone-456' };
const ESCUCHAR = s => new Promise(ok => s.listen(0, '127.0.0.1', () => ok(s.address().port)));
const tmp = () => path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'nb-')), 'x.db');

// Servicio de análisis falso: guarda lo último que recibe
function falsoPython() {
  const visto = { llamadas: [] };
  const s = http.createServer((req, res) => {
    const t = []; req.on('data', c => t.push(c)); req.on('end', () => {
      visto.llamadas.push({ metodo: req.method, url: req.url, cuerpo: Buffer.concat(t).toString(), firma: req.headers['x-hub-signature-256'] });
      res.writeHead(200, { 'content-type': 'application/json' }); res.end(JSON.stringify({ desde: 'python', url: req.url }));
    });
  });
  return { s, visto };
}

async function arrancar(extra = {}) {
  const py = falsoPython(); const pyPort = await ESCUCHAR(py.s);
  const ruta = tmp();
  const g = crearServidor({ rutaHtml: HTML, rutaDb: ruta, pyUrl: 'http://127.0.0.1:' + pyPort, claveInterna: 'clave-int', tokens: TOK, ...extra });
  const puerto = await ESCUCHAR(g.servidor);
  const base = 'http://127.0.0.1:' + puerto;
  const llamar = (p, o = {}, tok = TOK.staff) => fetch(base + p, { ...o, headers: { 'X-Demo': tok, 'Content-Type': 'application/json', ...(o.headers || {}) } });
  const cerrar = () => { g.servidor.close(); py.s.close(); };
  return { g, py, base, llamar, cerrar, ruta };
}
const log = (rev, key, extra = {}) => ({ rev, key, action: { type: 'log', id: 0, slot: 0, choice: 1, detail: 'Pizza', ...extra } });

test('GET /api exige enlace de sesión y devuelve estado con rol', async () => {
  const a = await arrancar();
  assert.equal((await a.llamar('/api', {}, 'mal')).status, 403);
  const r = await a.llamar('/api'); const s = await r.json();
  assert.equal(r.status, 200); assert.equal(s.rev, 0); assert.equal(s.people.length, 5); assert.equal(s.role, 'staff');
  assert.equal((await (await a.llamar('/api', {}, TOK.phone)).json()).role, 'phone');
  a.cerrar();
});

test('POST aplica el cambio y sube la revisión', async () => {
  const a = await arrancar();
  const r = await a.llamar('/api', { method: 'POST', body: JSON.stringify(log(0, 'k1')) });
  const s = await r.json();
  assert.equal(r.status, 200); assert.equal(s.rev, 1); assert.equal(s.people[0].logs[0].detail, 'Pizza');
  a.cerrar();
});

test('reintento con la misma clave no duplica el cambio', async () => {
  const a = await arrancar();
  const p = { method: 'POST', body: JSON.stringify(log(0, 'k-dup')) };
  await a.llamar('/api', p);
  const n1 = (await (await a.llamar('/api')).json()).people[0].messages.length;
  const r2 = await a.llamar('/api', p);                       // el cliente no vio la respuesta y reintenta
  const s2 = await r2.json();
  assert.equal(r2.status, 200); assert.equal(s2.rev, 1); assert.equal(s2.people[0].messages.length, n1);
  a.cerrar();
});

test('revisión antigua con clave nueva -> 409', async () => {
  const a = await arrancar();
  await a.llamar('/api', { method: 'POST', body: JSON.stringify(log(0, 'a1')) });
  const r = await a.llamar('/api', { method: 'POST', body: JSON.stringify(log(0, 'a2', { slot: 1 })) });
  assert.equal(r.status, 409);
  a.cerrar();
});

test('el móvil solo puede actuar sobre su perfil', async () => {
  const a = await arrancar();
  const otro = await a.llamar('/api', { method: 'POST', body: JSON.stringify(log(0, 'm1', { id: 1 })) }, TOK.phone);
  assert.equal(otro.status, 400); assert.match((await otro.json()).error, /Acceso restringido/);
  const propio = await a.llamar('/api', { method: 'POST', body: JSON.stringify(log(0, 'm2')) }, TOK.phone);
  assert.equal(propio.status, 200);
  a.cerrar();
});

test('validación de la lógica compartida devuelve 400 y no cambia el estado', async () => {
  const a = await arrancar();
  const r = await a.llamar('/api', { method: 'POST', body: JSON.stringify(log(0, 'v1', { detail: '' })) });
  assert.equal(r.status, 400);
  assert.equal((await (await a.llamar('/api')).json()).rev, 0);
  a.cerrar();
});

test('cuerpos enormes o malformados se rechazan', async () => {
  const a = await arrancar();
  assert.equal((await a.llamar('/api', { method: 'POST', body: 'no json' })).status, 400);
  const r = await a.llamar('/api', { method: 'POST', body: JSON.stringify({ rev: 0, key: 'x', action: { type: 'log', basura: 'a'.repeat(30000) } }) });
  assert.equal(r.status, 413);
  a.cerrar();
});

test('el estado y las claves sobreviven a un reinicio', async () => {
  const a = await arrancar();
  await a.llamar('/api', { method: 'POST', body: JSON.stringify(log(0, 'persist')) });
  a.g.servidor.close();
  const b = crearServidor({ rutaHtml: HTML, rutaDb: a.ruta, tokens: TOK });
  assert.equal(b.estado().rev, 1);
  const puerto = await ESCUCHAR(b.servidor);
  const r = await fetch('http://127.0.0.1:' + puerto + '/api', { method: 'POST', headers: { 'X-Demo': TOK.staff }, body: JSON.stringify(log(0, 'persist')) });
  assert.equal((await r.json()).rev, 1);                       // clave ya usada: no se repite
  b.servidor.close(); a.py.s.close();
});

test('/interno/evento: exige clave, valida y deja mensaje y aviso', async () => {
  const a = await arrancar();
  const cuerpo = JSON.stringify({ persona: 1, texto: 'Pico de 210 mg/dL tras la pasta', aviso: 'Pico de glucosa' });
  assert.equal((await fetch(a.base + '/interno/evento', { method: 'POST', body: cuerpo })).status, 403);
  assert.equal((await fetch(a.base + '/interno/evento', { method: 'POST', headers: { 'X-Interno': 'clave-int' }, body: JSON.stringify({ persona: 9, texto: 'x' }) })).status, 400);
  const ok = await fetch(a.base + '/interno/evento', { method: 'POST', headers: { 'X-Interno': 'clave-int' }, body: cuerpo });
  assert.equal(ok.status, 200);
  const s = await (await a.llamar('/api')).json();
  assert.equal(s.rev, 1); assert.ok(s.people[1].flags.includes('Pico de glucosa'));
  assert.equal(s.people[1].messages.at(-1).text, 'Pico de 210 mg/dL tras la pasta');
  a.cerrar();
});

test('proxy: solo coordinación; el webhook de Meta es público y conserva cuerpo y firma', async () => {
  const a = await arrancar();
  assert.equal((await a.llamar('/api/cgm/demo', { method: 'POST', body: '{}' }, TOK.phone)).status, 403);
  assert.equal((await fetch(a.base + '/api/cgm/demo', { method: 'POST', body: '{}' })).status, 403);
  const r = await a.llamar('/api/cgm/demo?token=' + TOK.staff, { method: 'POST', body: '{"a":1}' });
  assert.equal(r.status, 200); assert.equal((await r.json()).desde, 'python');
  assert.ok(!a.py.visto.llamadas.at(-1).url.includes('token'));          // el token no sale de la pasarela
  const cuerpo = '{"entry":[{"x":"ñ"}]}';
  const w = await fetch(a.base + '/api/whatsapp/webhook', { method: 'POST', headers: { 'content-type': 'application/json', 'x-hub-signature-256': 'sha256=abc' }, body: cuerpo });
  assert.equal(w.status, 200);
  const v = a.py.visto.llamadas.at(-1); assert.equal(v.cuerpo, cuerpo); assert.equal(v.firma, 'sha256=abc');
  a.cerrar();
});

test('sin servicio de análisis: 503; con servicio caído: 502', async () => {
  const a = await arrancar({ pyUrl: '' });
  assert.equal((await a.llamar('/api/cgm/demo', { method: 'POST', body: '{}' })).status, 503);
  a.cerrar();
  const b = await arrancar({ pyUrl: 'http://127.0.0.1:1' });
  assert.equal((await b.llamar('/api/cgm/demo', { method: 'POST', body: '{}' })).status, 502);
  b.cerrar();
});
