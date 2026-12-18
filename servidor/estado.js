'use strict';
/**
 * Carga la lógica compartida (catálogo, validación, apply, seed...) DIRECTAMENTE de NutriBox.html.
 * Así navegador y servidor ejecutan el mismo código y no hay una segunda copia que se desincronice.
 * Si Dani cambia la lógica en el HTML, el servidor la recoge al reiniciar.
 */
const fs = require('fs');
const vm = require('vm');

const MARCA_FIN = '\nconst photos=';          // a partir de aquí el HTML ya usa el DOM

function cargarLogica(rutaHtml) {
  const html = fs.readFileSync(rutaHtml, 'utf8');
  const ini = html.indexOf('<script>') + '<script>'.length;
  const fin = html.indexOf(MARCA_FIN, ini);
  if (ini < 8 || fin < 0) throw new Error('No se encuentra la lógica compartida en ' + rutaHtml);
  const codigo = html.slice(ini, fin) + '\n;({apply,seed,reminder,stat,plans,catalog})';
  const logica = vm.runInNewContext(codigo, {}, { filename: 'NutriBox.html(logica)', timeout: 2000 });
  for (const f of ['apply', 'seed', 'reminder']) {
    if (typeof logica[f] !== 'function') throw new Error('Falta la función ' + f + ' en la lógica compartida');
  }
  return logica;
}

module.exports = { cargarLogica };
