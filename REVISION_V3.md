# NutriBox · Integración de la propuesta de Abel

La demo de la UMA utiliza datos ficticios. El prototipo autónomo es NutriBox.html y la referencia de la defensa es Memoria_NutriBox.pdf. La propuesta técnica parte de los commits 21d928d y 7df819b de jotaa7776. Se conserva la web de la entrega. Los archivos NutriBox-Web.html, NutriBox-Presupuesto.xlsx y NutriBox-Defensa.pptx describen tarifas anteriores.

## Ejecutar la demo

Para la exposición sin conexión, abre NutriBox.html y selecciona En directo. Para probar sincronización en el ordenador, ejecuta desde la raíz con Node 22.13 o superior

    node servidor/servidor.js

Abre en dos ventanas los enlaces de coordinación y paciente que imprime el proceso. Prueba a registrar una comida en el paciente y revisa el resultado en Consulta. Los enlaces son privados y se renuevan al reiniciar. El perfil móvil es Carmen. El estado local se guarda en servidor/datos. Evita compartir capturas con los enlaces.

La configuración Docker se inicia con docker compose up --build y publica la pasarela solo en el equipo local. La pasarela no carga credenciales de mensajería desde el archivo de entorno del backend. Los avisos internos requieren CLAVE_INTERNA en ambos servicios y los identificadores exactos persona-0 a persona-4. El análisis es un experimento separado. La pantalla Mi semana no permite subir ficheros de sensores. Las etiquetas del simulador solo sirven para ordenar ejemplos sujetos a revisión humana. No introducir datos reales ni exponer la demo a Internet.

## Pruebas y límites

    node --test servidor/test/local.test.js
    node --test servidor/test/*.test.js
    python3 -m unittest discover -s analisis/tests -p test_triaje.py
    docker compose config --quiet

Se verificaron tres pruebas en memoria con SQLite, diez del simulador con pandas y numpy, la correspondencia de identificadores y la configuración de Compose. Faltan la ejecución con puertos locales de las once pruebas HTTP y el arranque de los dos contenedores. Antes de usar la integración completa, comprobar la comunicación entre servicios, los avisos con clave y la persistencia tras reiniciar.

## Cómo interpretar las cifras

La memoria conserva Connect por 9,90 €, Care por 39,90 € y Care + Food por 338,90 €. Los 299 € de comida se abonan al proveedor por separado. Su precio, cobertura y número de platos son hipótesis pendientes de oferta comercial.

NutriBox-Modelo-v3.xlsx compara el reparto del 50 % del excedente previo al pago del profesional. No garantiza una tarifa mínima. Con los supuestos iniciales arroja 7,64 €/h con 50 personas y 24,05 €/h con 200. Las 73,1 horas de revisión del segundo escenario superan las 60 horas mensuales previstas en la memoria. Antes de ampliar el piloto habría que acordar más horas o incorporar otro profesional.

Para presupuestar mantendría el coste de 30 €/h de la memoria. Si se aplica al tiempo y mensajería supuestos en v3, con 50 usuarios el saldo estimado es de −269,23 €/mes. La memoria estima −222,43 € con sus propios tiempos y costes. No mezclar ambos escenarios al exponer el punto de equilibrio.
