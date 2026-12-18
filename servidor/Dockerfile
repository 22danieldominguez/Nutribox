# Pasarela NutriBox (Node 22, sin dependencias). Construir desde la raíz del repo: docker compose up --build
FROM node:22-alpine
WORKDIR /app
COPY servidor/ servidor/
COPY NutriBox.html NutriBox.html
ENV NUTRIBOX_HTML=/app/NutriBox.html NUTRIBOX_DB=/app/servidor/datos/nutribox.db PORT=3000 NODE_NO_WARNINGS=1
EXPOSE 3000
WORKDIR /app/servidor
CMD ["node", "servidor.js"]
