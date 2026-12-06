#!/usr/bin/env bash
# Gera mosquitto/config/passwd a partir das senhas do .env (o passwd não é versionado).
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; source .env; set +a

ARQ=mosquitto/config/passwd
: > "$ARQ"
for par in "homeassistant:$MQTT_HA_PASS" "esp32:$MQTT_ESP32_PASS" \
           "bridge:$MQTT_BRIDGE_PASS" "agente:$MQTT_AGENTE_PASS"; do
  usuario="${par%%:*}"; senha="${par#*:}"
  docker run --rm -v "$PWD/mosquitto/config:/mosquitto/config" eclipse-mosquitto:2 \
    mosquitto_passwd -b /mosquitto/config/passwd "$usuario" "$senha"
done
echo "OK: $ARQ gerado com 4 usuários."
