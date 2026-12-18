'use strict';
/**
 * Pasarela NutriBox (un solo puerto para todo):
 *   GET  /                      -> NutriBox.html
 *   GET/POST /api               -> contrato de Dani: estado con revisión, clave de idempotencia, 409 si hay conflicto
 *   POST /interno/evento        -> el servicio de análisis (Python) deja un aviso en el chat/avisos de una persona
 *   /api/cgm/*, /api/whatsapp/* -> proxy al servicio de análisis (FastAPI), que sigue siendo interno
 * Sin dependencias externas. HTTP sin cifrar: solo para red de confianza (igual que el prototipo de Dani).
 */
const http = require('http');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const { Readable } = require('stream');
const { cargarLogica } = require('./estado');
const { Almacen } = require('./almacen');

const MAX_BODY = 20 * 1024;                                   // un cambio de estado cabe de sobra
const PUBLICAS = new Set(['/api/whatsapp/webhook']);          // Meta no puede enviar nuestro token (se firma con HMAC en Python)

function iguales(a, b) {                                      // comparación en tiempo constante
  const x = Buffer.from(String(a)), y = Buffer.from(String(b));
  return x.length === y.length && crypto.timingSafeEqual(x, y);
}

function leerCuerpo(req, max = MAX_BODY) {
  return new Promise((ok, ko) => {
    let n = 0, excedido = false; const trozos = [];
    req.on('data', c => {
      n += c.length;
      if (n > max) { if (!excedido) { excedido = true; ko(Object.assign(new Error('Cuerpo demasiado grande'), { http: 413 })); } }   // se descarta el resto, sin cortar el socket
      else if (!excedido) trozos.push(c);
    });
    req.on('end', () => { if (!excedido) ok(Buffer.concat(trozos).toString('utf8')); });
    req.on('error', ko);
  });
}

function crearServidor({ rutaHtml, rutaDb, pyUrl = '', claveInterna = '', tokens = {} }) {
  const logica = cargarLogica(rutaHtml);
  if (tokens.staff && tokens.staff === tokens.phone) throw Error('Se requieren enlaces distintos');
  if (rutaDb !== ':memory:') fs.mkdirSync(path.dirname(rutaDb), {recursive:true, mode:0o700});
  const db = new Almacen(rutaDb);
  db.limpiarClaves();                                          // las claves de más de 24 h ya no pueden reintentarse
  let estado = db.leer() || logica.seed();
  if (!db.leer()) db.guardar(estado);

  // Los enlaces aleatorios caducan al reiniciar. La app los envía en X-Demo.
  const tok = {
    staff: tokens.staff || crypto.randomBytes(24).toString('hex'),
    phone: tokens.phone || crypto.randomBytes(24).toString('hex'),
  };
  function vista(rol) {
    return {rev:estado.rev, role:rol, people:rol==='phone' ? [estado.people[0]] : estado.people};
  }
  const rolDe = t => (t && iguales(t, tok.staff) ? 'staff' : t && iguales(t, tok.phone) ? 'phone' : null);
  const html = fs.readFileSync(rutaHtml);

  function responder(res, codigo, obj, extra = {}) {
    const cuerpo = typeof obj === 'string' || Buffer.isBuffer(obj) ? obj : JSON.stringify(obj);
    res.writeHead(codigo, { 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
      'Content-Type': typeof obj === 'object' && !Buffer.isBuffer(obj) ? 'application/json; charset=utf-8' : 'text/html; charset=utf-8', ...extra });
    res.end(cuerpo);
  }

  // ---- /api : contrato de sincronización
  async function api(req, res, rol) {
    if (req.method === 'GET') return responder(res, 200, vista(rol));
    if (req.method !== 'POST') return responder(res, 405, { error: 'Método no permitido' });
    let paquete;
    try { paquete = JSON.parse(await leerCuerpo(req)); } catch (e) {
      return responder(res, e.http || 400, { error: e.http ? e.message : 'JSON no válido' });
    }
    const { rev, key, action } = paquete || {};
    if (typeof key !== 'string' || !key || key.length > 80 || !Number.isInteger(rev) || !action) return responder(res, 400, { error: 'Petición incompleta' });
    if (db.claveUsada(rol + ':' + key)) return responder(res, 200, vista(rol));   // reintento: no se repite el cambio
    if (rev !== estado.rev) return responder(res, 409, { error: 'Los datos han cambiado' });
    try {
      const nuevo = logica.apply(estado, action, rol, Date.now());                  // apply valida y lanza Error si algo no vale
      db.guardar(nuevo, rol + ':' + key); estado = nuevo;
      return responder(res, 200, vista(rol));
    } catch (e) { return responder(res, 400, { error: e.message }); }
  }

  // ---- /interno/evento : lo llama el servicio de análisis tras decidir un pico
  async function evento(req, res) {
    if (!claveInterna || !iguales(req.headers['x-interno'] || '', claveInterna)) return responder(res, 403, { error: 'No autorizado' });
    let d; try { d = JSON.parse(await leerCuerpo(req)); } catch { return responder(res, 400, { error: 'JSON no válido' }); }
    if (!Number.isInteger(d?.persona)) return responder(res, 400, {error:'Persona no válida'});
    const persona = estado.people[d.persona];
    const texto = typeof d.texto === 'string' ? d.texto.trim().slice(0, 300) : '';
    if (!Number.isInteger(d.persona) || !persona || !texto) return responder(res, 400, { error: 'Evento no válido' });
    const nuevo = JSON.parse(JSON.stringify(estado)), p = nuevo.people[d.persona];
    p.messages.push({ who: 'Sistema', text: texto, at: Date.now() }); p.messages = p.messages.slice(-100);
    const aviso = typeof d.aviso === 'string' ? d.aviso.slice(0, 40) : 'Pico de glucosa';
    if (!p.flags.includes(aviso)) p.flags.push(aviso);
    nuevo.rev += 1; db.guardar(nuevo); estado = nuevo;
    return responder(res, 200, { ok: true, rev: estado.rev });
  }

  // ---- proxy hacia el servicio de análisis
  async function proxy(req, res, url) {
    if (!pyUrl) return responder(res, 503, { error: 'Servicio de análisis no configurado' });
    url.searchParams.delete('token');                                               // el token no sale de la pasarela
    const cab = {};
    for (const h of ['content-type', 'content-length', 'x-hub-signature-256', 'accept']) if (req.headers[h]) cab[h] = req.headers[h];
    const cuerpo = req.method === 'GET' || req.method === 'HEAD' ? undefined : Readable.toWeb(req);
    try {
      const r = await fetch(pyUrl + url.pathname + url.search, { method: req.method, headers: cab, body: cuerpo, duplex: 'half', redirect: 'error', signal: AbortSignal.timeout(30000) });
      const salida = Buffer.from(await r.arrayBuffer());
      const extra = {}; for (const h of ['content-type', 'content-disposition']) if (r.headers.get(h)) extra[h] = r.headers.get(h);
      res.writeHead(r.status, { 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', ...extra }); res.end(salida);
    } catch { responder(res, 502, { error: 'El servicio de análisis no responde' }); }
  }

  const servidor = http.createServer(async (req, res) => {
    try {
      const url = new URL(req.url, 'http://x');
      const ruta = url.pathname;
      if (req.method === 'GET' && (ruta === '/' || ruta === '/index.html')) return responder(res, 200, html);
      if (ruta === '/api/salud') return responder(res, 200, { ok: true, rev: estado.rev });
      if (ruta === '/interno/evento' && req.method === 'POST') return await evento(req, res);
      const token = req.headers['x-demo'];
      const rol = rolDe(token);
      if (ruta === '/api') return rol ? await api(req, res, rol) : responder(res, 403, { error: 'Enlace de sesión no válido' });
      if (['/api/cgm','/api/whatsapp'].some(base => ruta === base || ruta.startsWith(base + '/'))) {
        if (!PUBLICAS.has(ruta) && rol !== 'staff') return responder(res, 403, { error: 'Solo coordinación' });
        return await proxy(req, res, url);
      }
      return responder(res, 404, { error: 'No encontrado' });
    } catch (e) { responder(res, e.http || 500, { error: e.http ? e.message : 'Error interno' }); }
  });
  servidor.on('close', () => db.cerrar());
  return { servidor, tokens: tok, estado: () => estado };
}

module.exports = { crearServidor };

if (require.main === module) {
  const e = process.env, raiz = path.resolve(__dirname, '..');
  const { servidor, tokens } = crearServidor({
    rutaHtml: e.NUTRIBOX_HTML || path.join(raiz, 'NutriBox.html'),
    rutaDb: e.NUTRIBOX_DB || path.join(__dirname, 'datos', 'nutribox.db'),
    pyUrl: e.ANALISIS_URL || '', claveInterna: e.CLAVE_INTERNA || '',
    tokens: { staff: e.TOKEN_STAFF, phone: e.TOKEN_PHONE },
  });
  const puerto = Number(e.PORT || 3000);
  servidor.listen(puerto, e.HOST || '127.0.0.1', () => {
    console.log('NutriBox en http://127.0.0.1:%d', puerto);
    console.log('  coordinación: http://127.0.0.1:%d/#%s', puerto, tokens.staff);
    console.log('  móvil:        http://127.0.0.1:%d/#%s', puerto, tokens.phone);
  });
}
