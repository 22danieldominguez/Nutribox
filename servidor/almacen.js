'use strict';
/** Persistencia en SQLite: un único documento de estado + claves de idempotencia + metadatos (tokens). */
const { DatabaseSync } = require('node:sqlite');

class Almacen {
  constructor(ruta) {
    this.db = new DatabaseSync(ruta);
    this.db.exec(`
      PRAGMA journal_mode = WAL;
      CREATE TABLE IF NOT EXISTS estado (id INTEGER PRIMARY KEY CHECK (id = 1), rev INTEGER NOT NULL, json TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS claves (clave TEXT PRIMARY KEY, rev INTEGER NOT NULL, creada INTEGER NOT NULL);
      CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
    `);
  }
  leer() {
    const f = this.db.prepare('SELECT json FROM estado WHERE id = 1').get();
    return f ? JSON.parse(f.json) : null;
  }
  /** Guarda el estado y (si hay) la clave de idempotencia en UNA transacción: o entra todo o nada. */
  guardar(estado, clave = null) {
    this.db.exec('BEGIN');
    try {
      this.db.prepare('INSERT OR REPLACE INTO estado (id, rev, json) VALUES (1, ?, ?)').run(estado.rev, JSON.stringify(estado));
      if (clave) this.db.prepare('INSERT INTO claves (clave, rev, creada) VALUES (?, ?, ?)').run(clave, estado.rev, Date.now());
      this.db.exec('COMMIT');
    } catch (e) { this.db.exec('ROLLBACK'); throw e; }
  }
  claveUsada(clave) { return !!this.db.prepare('SELECT 1 FROM claves WHERE clave = ?').get(clave); }
  /** Las claves antiguas ya no pueden reintentarse: se limpian para que la tabla no crezca sin fin. */
  limpiarClaves(maxEdadMs = 24 * 3600 * 1000) {
    this.db.prepare('DELETE FROM claves WHERE creada < ?').run(Date.now() - maxEdadMs);
  }
  meta(k) { const f = this.db.prepare('SELECT v FROM meta WHERE k = ?').get(k); return f ? f.v : null; }
  fijarMeta(k, v) { this.db.prepare('INSERT OR REPLACE INTO meta (k, v) VALUES (?, ?)').run(k, v); }
  cerrar() { this.db.close(); }
}

module.exports = { Almacen };
