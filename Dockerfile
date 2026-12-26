FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY db db
COPY turno turno
RUN useradd --system --no-create-home turno
USER turno
EXPOSE 8000
CMD ["sh", "-c", "python -m turno.migrar $MIGRAR_OPCIONES && exec uvicorn --factory turno.api:crear --host 0.0.0.0 --port 8000 --no-server-header --no-access-log --http httptools --workers ${PROCESOS:-1}"]
