# Pasarela de NutriBox

La pasarela sirve [NutriBox.html](../NutriBox.html) y sincroniza los cambios de la consulta y el paciente mediante SQLite. Utiliza el catálogo y las validaciones del propio HTML. Para conocer el alcance del prototipo y el presupuesto, consulta [REVISION_V3.md](../REVISION_V3.md).

## Probar la demo local

Usa datos ficticios. Desde la raíz del proyecto, con Node.js 22.13 o superior, ejecuta el siguiente comando.

    node servidor/servidor.js

Abre los dos enlaces que aparecen en la terminal en ventanas distintas del mismo ordenador. Registra una comida en la vista móvil de Carmen y comprueba el cambio desde la consulta. El móvil solo recibe su perfil. Coordinación puede consultar los cinco perfiles de prueba.

Por defecto, el servidor escucha en 127.0.0.1, puerto 3000. Los enlaces se renuevan al reiniciar, salvo que se configuren TOKEN_STAFF y TOKEN_PHONE con valores distintos. Mantén los enlaces en privado. La base local se guarda en servidor/datos/nutribox.db. Para la demo sin sincronización, abre el HTML directamente.

## Servicios y avisos

| Ruta | Función |
| --- | --- |
| GET / | Abre la aplicación. |
| GET y POST /api | La cabecera X-Demo identifica la sesión. Cada cambio lleva una revisión y una clave de reintento. Un conflicto de revisión devuelve 409. |
| POST /interno/evento | Recibe avisos con la clave compartida en X-Interno. Solo se admiten los índices de perfil 0 a 4. |
| /api/cgm y /api/whatsapp | Reenvían peticiones al servicio de análisis. El webhook de WhatsApp se gestiona por separado en Python. |

Para iniciar los dos servicios desde la raíz, ejecuta `docker compose up --build`. El puerto publicado se limita al equipo local. Los avisos requieren configurar CLAVE_INTERNA antes del arranque. El backend reconoce únicamente persona-0 a persona-4 como destinos de la demo. Sin Docker, configura ANALISIS_URL en la pasarela y NOTIFICAR_URL en el backend. NOTIFICAR_CLAVE debe coincidir con CLAVE_INTERNA. No publiques credenciales ni expongas esta demo a Internet.

## Pruebas desde la raíz

Las tres pruebas en memoria se pueden ejecutar sin abrir puertos.

    node --test servidor/test/local.test.js

Para incluir las once pruebas HTTP con un servicio de análisis simulado, ejecuta el conjunto completo en un equipo que permita escuchar en localhost.

    node --test servidor/test/*.test.js

La configuración de Docker se comprueba con `docker compose config --quiet`. La prueba de arranque de los contenedores requiere Docker en ejecución.
