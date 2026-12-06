FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY casa ./casa
RUN useradd -m -u 1000 agente && mkdir -p /data && chown agente /data
USER agente
CMD ["python", "-m", "casa.main"]
