// Copie para config.h (que está no .gitignore) e preencha.
#pragma once
#define WIFI_SSID    "sua-rede"
#define WIFI_SENHA   "sua-senha"
#define MQTT_HOST    "192.168.0.10"   // IP do PC que roda o docker compose
#define MQTT_PORTA   1883
#define MQTT_USUARIO "esp32"
#define MQTT_SENHA   "mesma-senha-de-MQTT_ESP32_PASS"

// LED RGB da placa (ESP32-S3-DevKitC-1): GPIO48 na v1.0; GPIO38 na v1.1.
#define PINO_RGB     48
