FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bridge.py .
RUN useradd -m -u 1000 bridge && mkdir -p /home/bridge/.cache && chown -R bridge /home/bridge
USER bridge
CMD ["python", "bridge.py"]
