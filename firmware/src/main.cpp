/*
 * Casa Acessível — ESP32-S3 + DHT11 + LED RGB da placa (luz da sala)
 *
 * Luz: LED RGB integrado (rgbLedWrite). Liga/desliga e muda de cor.
 * Toda ação é confirmada de volta no tópico de estado: é essa confirmação que o agente
 * espera para avisar no Telegram que o comando realmente aconteceu.
 *
 * Publica:  casa/sala/estado {"temperatura":..,"umidade":..,"cenario":..} (retain)
 *           casa/sala/disponivel online/offline (LWT)
 *           casa/luz/estado ON/OFF · casa/luz/rgb/estado "r,g,b"
 *           casa/cenario/estado
 * Assina:   casa/luz/set (ON/OFF) · casa/luz/rgb/set ("r,g,b") · casa/cenario/set
 *
 * Cenários de simulação (aplicados sobre a leitura real do DHT11):
 *   normal | onda_calor (+0,5 °C por leitura até +12 °C) | queda_umidade (−2 % por leitura até −40 %)
 *   | falha_sensor (para de publicar e marca o sensor como offline)
 *
 * PlatformIO: as bibliotecas estão em platformio.ini (lib_deps).
 */
#include <Arduino.h>
#include <esp_arduino_version.h>
#include <WiFi.h>
#include <PubSubClient.h>
#include <DHT.h>
#include <ArduinoJson.h>
#include "config.h"

#ifndef PINO_RGB
#define PINO_RGB 38
#endif

// O núcleo Arduino-ESP32 3.x chama a função do LED RGB de rgbLedWrite; o 2.x, de neopixelWrite.
#if ESP_ARDUINO_VERSION_MAJOR >= 3
#define ESCREVER_RGB rgbLedWrite
#else
#define ESCREVER_RGB neopixelWrite
#endif

#define PINO_DHT  4
#define TIPO_DHT  DHT11

const unsigned long INTERVALO_LEITURA_MS = 5000;   // DHT11: no máximo 1 leitura/s

WiFiClient wifi;
PubSubClient mqtt(wifi);
DHT dht(PINO_DHT, TIPO_DHT);

bool luz = false;
uint8_t corR = 255, corG = 255, corB = 255;        // cor padrão: branco
unsigned long ultimaLeitura = 0;
String cenario = "normal";
float offsetTemp = 0, offsetUmid = 0;

// ---------------- luz (LED RGB da placa) ----------------
void aplicarLuz() {
  if (luz) ESCREVER_RGB(PINO_RGB, corR, corG, corB);
  else     ESCREVER_RGB(PINO_RGB, 0, 0, 0);
}

void publicarLuz() {                               // confirmação para o agente e o HA
  char rgb[16];
  snprintf(rgb, sizeof(rgb), "%u,%u,%u", corR, corG, corB);
  mqtt.publish("casa/luz/rgb/estado", rgb, true);
  mqtt.publish("casa/luz/estado", luz ? "ON" : "OFF", true);
}

void definirLuz(bool ligado) {
  luz = ligado;
  aplicarLuz();
  publicarLuz();
  Serial.printf("[luz] %s\n", ligado ? "ON" : "OFF");
}

bool definirCor(const String& msg) {               // "r,g,b" com cada valor 0..255
  int r, g, b;
  if (sscanf(msg.c_str(), "%d,%d,%d", &r, &g, &b) != 3) return false;
  if (r < 0 || r > 255 || g < 0 || g > 255 || b < 0 || b > 255) return false;
  corR = r; corG = g; corB = b;
  luz = true;                                      // mudar a cor acende a luz
  aplicarLuz();
  publicarLuz();
  Serial.printf("[luz] cor %d,%d,%d\n", r, g, b);
  return true;
}

// ---------------- cenários ----------------
void definirCenario(const String& novo) {
  if (novo != "normal" && novo != "onda_calor" && novo != "queda_umidade" && novo != "falha_sensor") return;
  cenario = novo;
  if (cenario == "normal") { offsetTemp = 0; offsetUmid = 0; }
  mqtt.publish("casa/sala/disponivel", cenario == "falha_sensor" ? "offline" : "online", true);
  mqtt.publish("casa/cenario/estado", cenario.c_str(), true);
  Serial.printf("[cenario] %s\n", cenario.c_str());
}

// ---------------- MQTT ----------------
void aoReceber(char* topico, byte* payload, unsigned int tamanho) {
  String msg;
  for (unsigned int i = 0; i < tamanho; i++) msg += (char)payload[i];
  msg.trim();
  String t(topico);
  if (t == "casa/cenario/set") { definirCenario(msg); return; }
  if (t == "casa/luz/rgb/set") { definirCor(msg); return; }
  if (t == "casa/luz/set" && (msg == "ON" || msg == "OFF")) definirLuz(msg == "ON");   // allowlist de payloads
}

void conectarWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.printf("[wifi] conectando em %s", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_SENHA);
  while (WiFi.status() != WL_CONNECTED) { delay(500); Serial.print("."); }
  Serial.printf("\n[wifi] IP %s\n", WiFi.localIP().toString().c_str());
}

void conectarMQTT() {
  while (!mqtt.connected()) {
    Serial.print("[mqtt] conectando... ");
    if (mqtt.connect("casa-esp32s3", MQTT_USUARIO, MQTT_SENHA,
                     "casa/sala/disponivel", 1, true, "offline")) {   // LWT
      Serial.println("ok");
      mqtt.subscribe("casa/luz/set", 1);
      mqtt.subscribe("casa/luz/rgb/set", 1);
      mqtt.subscribe("casa/cenario/set", 1);
      mqtt.publish("casa/sala/disponivel", cenario == "falha_sensor" ? "offline" : "online", true);
      mqtt.publish("casa/cenario/estado", cenario.c_str(), true);
      publicarLuz();
    } else {
      Serial.printf("falhou rc=%d; nova tentativa em 5 s\n", mqtt.state());
      delay(5000);
    }
  }
}

// ---------------- sensor ----------------
void lerDHT() {
  if (cenario == "falha_sensor") return;
  float t = dht.readTemperature();
  float u = dht.readHumidity();
  if (isnan(t) || isnan(u)) {
    Serial.println("[dht] falha de leitura (o HA marca indisponível após expire_after)");
    return;
  }
  if (cenario == "onda_calor")    offsetTemp = min(offsetTemp + 0.5f, 12.0f);
  if (cenario == "queda_umidade") offsetUmid = max(offsetUmid - 2.0f, -40.0f);

  JsonDocument doc;
  doc["temperatura"] = t + offsetTemp;
  doc["umidade"] = constrain(u + offsetUmid, 0.0f, 100.0f);
  doc["cenario"] = cenario;
  char buf[128];
  serializeJson(doc, buf, sizeof(buf));
  mqtt.publish("casa/sala/estado", buf, true);
  Serial.printf("[dht] %s\n", buf);
}

void setup() {
  Serial.begin(115200);
  ESCREVER_RGB(PINO_RGB, 0, 0, 0);                  // luz começa apagada
  dht.begin();
  conectarWiFi();
  mqtt.setServer(MQTT_HOST, MQTT_PORTA);
  mqtt.setCallback(aoReceber);
  mqtt.setBufferSize(512);
}

void loop() {
  conectarWiFi();
  conectarMQTT();
  mqtt.loop();
  if (millis() - ultimaLeitura >= INTERVALO_LEITURA_MS) {
    ultimaLeitura = millis();
    lerDHT();
  }
}
