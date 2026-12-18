# NutriBox backend + dashboard. Construir desde esta carpeta (C:\Nutribox).
FROM python:3.12-slim
WORKDIR /app

# Dependencias primero (capa cacheable)
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

# app.py busca el dashboard en ../"web html" junto a backend/
COPY backend/ backend/
COPY analisis/ analisis/
COPY ["web html/", "web html/"]

ENV PORT=3000 PYTHONUNBUFFERED=1
EXPOSE 3000
WORKDIR /app/backend
CMD ["python", "app.py"]
