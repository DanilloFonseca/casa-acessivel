# 🏠 Casa Acessível

**Casa inteligente pensada para pessoas idosas ou com deficiência**, controlada por **mensagens de texto e de voz no Telegram**, com sensor de temperatura e umidade, luz colorida, interruptores inteligentes reais (Sonoff), ar-condicionado (LG ThinQ), alertas automáticos e um assistente de IA que roda **no próprio PC**, sem pagar API de IA por uso.

---

## Sumário

1. [Objetivo](#1-objetivo)
2. [O que o sistema faz](#2-o-que-o-sistema-faz)
3. [Arquitetura, decisões de projeto, containers e portas](#3-arquitetura)
4. [Componentes: o que cada parte faz e por quê](#4-componentes-o-que-cada-parte-faz-e-por-quê)
5. [Modelos de IA: qual usamos para quê e por quê](#5-modelos-de-ia-qual-usamos-para-quê-e-por-quê)
6. [Caminho de uma mensagem, passo a passo](#6-caminho-de-uma-mensagem-passo-a-passo)
7. [Tópicos MQTT](#7-tópicos-mqtt)
8. [Ferramentas do agente](#8-ferramentas-do-agente)
9. [Comandos do Telegram](#9-comandos-do-telegram)
10. [Segurança](#10-segurança)
11. [Estrutura de pastas](#11-estrutura-de-pastas)
12. [Como reproduzir em outro PC (tutorial passo a passo)](#12-como-reproduzir-em-outro-pc)
13. [Variáveis do `.env`](#13-variáveis-do-env)
14. [Roteiro de testes](#14-roteiro-de-testes)
15. [Solução de problemas](#15-solução-de-problemas)
16. [Limitações conhecidas](#16-limitações-conhecidas)
17. [Uso de IA no desenvolvimento](#17-uso-de-ia-no-desenvolvimento)

---

## 1. Objetivo

Para muita gente, **apertar botões pequenos, andar até um interruptor ou navegar em aplicativos complicados é uma barreira real**: idosos, pessoas com mobilidade reduzida, baixa visão ou tremores. O objetivo do projeto é mostrar uma casa inteligente em que a pessoa:

- **fala** ("acende a luz", "liga a árvore", "liga o ar", "como está a temperatura?") num aplicativo que ela provavelmente já usa, o **Telegram**;
- recebe **confirmação de verdade** de que o pedido aconteceu, porque a resposta vem do próprio aparelho e não de um "ok" genérico;
- é **avisada automaticamente** quando a sala fica quente demais (≥ 30 °C), um risco importante para idosos;
- pode pedir **estatísticas simples** (média do dia, horário mais quente, consumo estimado) em linguagem fácil.

Princípios que guiaram o projeto:

- **A IA não decide sozinha.** Ela nunca liga ou desliga nada por conta própria (por exemplo, "esquentou, então vou ligar algo"). Só executa pedidos diretos da pessoa e funciona como **facilitadora de estatísticas e métricas**.
- **IA no próprio PC, comunicação pela internet.** A transcrição de voz, os modelos de IA, o MQTT, as automações e o painel rodam no PC, sem custo por uso de API de IA. O projeto, porém, **depende de serviços externos**: o **Telegram** (o canal com a pessoa), a nuvem **eWeLink** (Sonoffs) e a nuvem **LG ThinQ** (ar-condicionado). Se um deles cair, a parte correspondente para. A [seção 16](#16-limitações-conhecidas) mostra o que é afetado em cada caso.
- **Segurança em camadas:** usuários autorizados, allowlist, confirmação de ações sensíveis, limites, auditoria e fallback.

## 2. O que o sistema faz

| Situação | Exemplo |
|---|---|
| Ligar e desligar aparelhos por texto ou voz | 🎤 "liga a árvore" → `✅ Confirmado pelo dispositivo: árvore de Natal ligada.` |
| Ar-condicionado | 🎤 "liga o ar" → `✅ Confirmado pelo dispositivo: ar-condicionado ligado.` |
| Trocar a cor da luz | "deixa a luz azul" → `✅ Confirmado pelo dispositivo: luz na cor azul.` |
| Pedido sensível por áudio pede confirmação | 🎤 "desliga a lâmpada" → `Entendi pelo áudio que você quer DESLIGAR a lâmpada. Confirma? Responda SIM ou NÃO.` |
| Consultar o ambiente | "qual a temperatura?" → valor real lido do sensor |
| Estatísticas | "como foi a temperatura nas últimas 3 horas?" → média, mínimo e máximo com horário, tendência |
| Consumo estimado | "quanto a luz gastou hoje?" → tempo ligado × potência |
| Relatório do dia (Hermes Agent) | "me manda o relatório do dia" → resumo de 24 h em linguagem simples |
| Alerta automático | sala ≥ 30 °C → `🌡️ ALERTA: a sala está com 31.2 °C… Ventile o ambiente e beba água.` |
| Aviso pedido pela pessoa | "me avisa se a umidade cair abaixo de 40%" (só avisa, nunca aciona) |
| Pedido condicional é recusado | "acende a luz se passar de 28 graus" → explica que só executa pedidos diretos e oferece criar um aviso |
| Tempo máximo de acionamento | a luz desliga sozinha após 60 min (configurável) e avisa no chat |
| Funciona sem IA | `/luz on`, `/lampada off`, `/ar on`, `/cor verde`, `/status`, `/relatorio`… |

**Na prática, no Telegram:**

<table>
  <tr>
    <td align="center" width="50%"><img src="docs/img/telegram_alertas_voz.jpg" alt="Alertas de temperatura e comando de voz no Telegram"></td>
    <td align="center" width="50%"><img src="docs/img/telegram_relatorio.jpg" alt="Relatório do dia e comando sem confirmação no Telegram"></td>
  </tr>
  <tr>
    <td><em>Alertas automáticos de temperatura ≥ 30 °C e um áudio ("liga o ar-condicionado") transcrito pelo Whisper, com a confirmação ✅ vinda do próprio aparelho.</em></td>
    <td><em>Quando o aparelho não responde, o sistema avisa (⚠️) em vez de fingir que executou. Abaixo, o relatório das últimas 24 h pedido por voz.</em></td>
  </tr>
</table>

## 3. Arquitetura

```mermaid
flowchart LR
    U["👵 Pessoa<br/>(Telegram: texto/áudio)"] <-->|Bot API<br/>internet| B
    subgraph PC["PC (Docker Compose)"]
        B["telegram-bridge<br/>• long polling<br/>• Whisper (áudio→texto)"]
        M[("Mosquitto<br/>MQTT + ACL")]
        A["agente<br/>• segurança<br/>• ferramentas<br/>• LLM direto / Hermes<br/>• servidor MCP"]
        HA["Home Assistant<br/>• painel<br/>• automações fixas<br/>• ponte Sonoff e LG"]
        H["Hermes Agent<br/>(só relatório,<br/>só leitura)"]
    end
    O["Ollama (no PC)<br/>casa-direto · casa-hermes"]
    E["ESP32-S3<br/>DHT11 + LED RGB"]
    S["Sonoff BASICR4 ×2<br/>(lâmpada, árvore)"]
    C(("nuvem<br/>eWeLink"))
    L["Ar-condicionado LG"]
    CL(("nuvem<br/>LG ThinQ"))

    B <-->|bot/entrada · bot/saida| M
    A <-->|comandos e estados| M
    HA <-->|sensores, luz, alertas| M
    E <-->|Wi-Fi, MQTT| M
    A -->|REST: estados e histórico| HA
    A -->|function calling| O
    A -->|"/v1/responses"| H
    H -->|MCP| A
    H --> O
    HA <-->|SonoffLAN| C <--> S
    HA <-->|LG ThinQ| CL <--> L
```

Resumo em uma frase: **o MQTT é o "barramento" da casa**. O ESP32, o Home Assistant, o bridge do Telegram e o agente trocam comandos, estados e mensagens por tópicos MQTT, cada um com usuário e permissões próprios. Fora do MQTT, o agente consulta o histórico do Home Assistant pela API REST, usa modelos de IA locais (Ollama) para entender linguagem natural e fala com o Hermes por HTTP e MCP.

### Decisões de projeto: por que escolhemos assim

| Decisão | Alternativa que existia | Por que escolhemos assim |
|---|---|---|
| **Um único broker MQTT, próprio (Mosquitto em container separado)** | broker "dentro" do Home Assistant (o add-on Mosquitto, que só existe no Home Assistant OS) | Existe **um só** Mosquitto no projeto: o HA não tem broker próprio aqui, ele só **se conecta** ao nosso como cliente, pela integração MQTT, igual ao ESP32, ao bridge e ao agente. Na versão Container do HA não existe broker embutido nem loja de add-ons. Mas, mesmo que existisse, separar é melhor: o ESP32, o bridge e o agente **não dependem do HA estar no ar** para trocar mensagens (o HA pode reiniciar sem derrubar a casa); cada componente tem **usuário e ACL próprios**; e o broker é um "barramento" neutro, que qualquer outro sistema pode usar. |
| **Telegram** | WhatsApp | O Telegram tem uma **API oficial e gratuita para bots** (Bot API), feita para isso: basta um token do @BotFather. No WhatsApp, as bibliotecas não oficiais (que simulam o WhatsApp Web) podem fazer o **número ser banido**, e a API oficial exige conta empresarial na Meta, com aprovação de modelos de mensagem e possível custo. Além disso, baixar e transcrever áudios pela Bot API é simples. |
| **Integração própria com o Telegram** (serviço `telegram-bridge`) | integração pronta do HA ou o gateway de Telegram do Hermes | Com o nosso bridge, **toda mensagem passa pelas mesmas regras de segurança** (usuários autorizados, limite por minuto, auditoria) e pela transcrição local do Whisper antes de chegar ao agente. O canal também fica desacoplado: trocar o Telegram por outro app no futuro mexe só no bridge. |
| **IA rodando no PC (Ollama)** | API paga de IA na nuvem (OpenAI, Gemini…) | **Sem custo por token nem assinatura**; áudios e perguntas não vão para um serviço de IA de terceiros; e as tarefas (entender "liga a árvore", escrever um resumo) são simples o bastante para modelos pequenos. |
| **Modelos diferentes para cada tarefa** (Whisper, Qwen3 1.7B, Qwen3 4B) | um modelo grande para tudo | Cada tarefa no tamanho certo: menos VRAM, respostas mais rápidas e menos energia (detalhes na [seção 5](#5-modelos-de-ia-qual-usamos-para-quê-e-por-quê)). |
| **A IA só age por ferramentas, e o ✅ vem do aparelho** | deixar a IA responder livremente "pronto, liguei" | Modelos erram e às vezes "inventam" que executaram algo. Com ferramentas fixas, confirmação vinda do aparelho e a trava anti-alucinação, **a pessoa só recebe ✅ quando a ação aconteceu de verdade**. |
| **Sonoff e ar LG ligados ao MQTT por automações do HA** | o agente falar direto com as APIs do eWeLink e da LG | O agente continua falando só MQTT. O HA, que já tem integrações prontas e mantidas para esses fabricantes, faz a "tradução". Adicionar outro aparelho do HA vira só uma automação nova. |
| **Hermes só para o relatório, com ferramentas de leitura** | Hermes controlando a casa inteira | O Hermes exige contexto grande (64k), mais VRAM e um prompt maior, e os modelos pequenos se confundiram ao acionar aparelhos por ele. Como "especialista em relatórios", ele agrega valor (texto bem escrito) **sem poder ligar nada** (menor privilégio). |
| **LED RGB da própria placa como "luz da sala"** | LED externo, relé ou servo | Zero circuito extra e zero risco elétrico, e ainda permite troca de cor. As cargas reais de 220 V ficam com os Sonoffs, que já são certificados para isso. |
| **Tudo em Docker, menos o Ollama** | instalar cada programa direto no sistema | Os serviços ficam isolados e o projeto sobe com um comando em qualquer PC. O Ollama fica no sistema porque o acesso à GPU (AMD/ROCm) é mais simples assim. |

### Containers, redes e portas

O `docker-compose.yml` cria **4 containers** (+ o Hermes, que só sobe com `--profile hermes`). O **Ollama** fica instalado direto no PC.

| Container | Imagem | Rede | Porta | Volumes (dados guardados) |
|---|---|---|---|---|
| `mosquitto` | `eclipse-mosquitto:2` (oficial) | rede do compose | **1883** publicada no PC | `./mosquitto/config` (conf, ACL, senhas) e `mosquitto_data` (mensagens retidas) |
| `homeassistant` | `ghcr.io/home-assistant/home-assistant:stable` (oficial) | rede do compose | **8123** publicada no PC | `./homeassistant` (configuração, histórico, integrações) |
| `telegram-bridge` | construída de `telegram_bridge/Dockerfile` | rede do compose | nenhuma | `whisper_cache` (modelo do Whisper, baixado uma vez) |
| `agente` | construída de `agente/Dockerfile` | **rede do PC** (`network_mode: host`) | **8765** (MCP), só em `127.0.0.1` | `agente_data` (`/data`: auditoria e alertas) |
| `hermes` | `nousresearch/hermes-agent` (oficial) | **rede do PC** (`network_mode: host`) | **8642** (API), só em `127.0.0.1` | `./hermes/data` (config, sessões, memória) |
| *Ollama* (no PC, fora do Docker) | instalado pelo script oficial | PC | **11434**, só em `127.0.0.1` | modelos em `~/.ollama` |

**Duas redes, de propósito:**
- **Rede do compose** (bridge, criada automaticamente com o nome `casa-acessivel_default`): `mosquitto`, `homeassistant` e `telegram-bridge` ficam nela e se encontram **pelo nome do serviço**. Por isso o broker é configurado no HA como `mosquitto`, e o bridge usa `MQTT_HOST=mosquitto`.
- **Rede do PC** (`network_mode: host`): o `agente` e o `hermes` usam a rede do próprio PC, então para eles `127.0.0.1` é o PC. Assim alcançam o **Ollama em `127.0.0.1:11434`** sem precisar expor o Ollama para a rede local, e o MCP (8765) e a API do Hermes (8642) ficam acessíveis **só dentro do PC**. O agente chega ao MQTT e ao HA pelas portas publicadas (`127.0.0.1:1883` e `127.0.0.1:8123`).

**Quem fala com quem:**

| Porta / destino | Quem escuta | Acessível de | Quem se conecta |
|---|---|---|---|
| **1883** (MQTT) | `mosquitto` | rede local (publicada) | ESP32 (pelo Wi-Fi, no IP do PC), HA e bridge (pelo nome `mosquitto`), agente (`127.0.0.1`) |
| **8123** (HTTP) | `homeassistant` | rede local (publicada) | navegador (painel), agente (API REST: estados e histórico) |
| **11434** (HTTP) | Ollama | só o PC | agente (modo direto), hermes |
| **8642** (HTTP) | `hermes` | só o PC | agente (pedidos de relatório) |
| **8765** (HTTP/MCP) | `agente` | só o PC | hermes (ferramentas de leitura, com token Bearer) |
| `api.telegram.org:443` (HTTPS, internet) | Telegram | — | bridge (**conexão de saída**, por long polling: não precisa abrir porta no roteador) |
| nuvens eWeLink e LG ThinQ (HTTPS, internet) | fabricantes | — | HA (integrações Sonoff LAN e LG ThinQ) |

```mermaid
flowchart TB
    subgraph LAN["Rede local (Wi-Fi)"]
        ESP["ESP32-S3"]
        NAV["Navegador"]
    end
    subgraph HOST["PC"]
        subgraph NET["Rede do compose (casa-acessivel_default)"]
            MQ["mosquitto :1883"]
            HA["homeassistant :8123"]
            BR["telegram-bridge"]
        end
        AG["agente (rede do PC)<br/>MCP 127.0.0.1:8765"]
        HE["hermes (rede do PC)<br/>API 127.0.0.1:8642"]
        OL["Ollama 127.0.0.1:11434"]
    end
    NUV(("Internet:<br/>Telegram · eWeLink · LG ThinQ"))

    ESP -->|"1883 (IP do PC)"| MQ
    NAV -->|8123| HA
    HA -->|mosquitto:1883| MQ
    BR -->|mosquitto:1883| MQ
    AG -->|127.0.0.1:1883| MQ
    AG -->|127.0.0.1:8123| HA
    AG --> OL
    AG --> HE
    HE -->|MCP| AG
    HE --> OL
    BR -->|HTTPS saída| NUV
    HA -->|HTTPS saída| NUV
```

**Os Dockerfiles** (`agente/Dockerfile` e `telegram_bridge/Dockerfile`) seguem o mesmo modelo:
1. partem do `python:3.12-slim`, uma imagem Python enxuta;
2. instalam só as dependências do `requirements.txt` (sem cache, para a imagem ficar menor);
3. copiam o código;
4. criam um **usuário comum (UID 1000)** e rodam com ele (`USER`), não como root, para limitar o estrago se algo for explorado;
5. iniciam o programa (`python -m casa.main` / `python bridge.py`).

**Outros detalhes do compose:**
- `restart: unless-stopped`: os containers voltam sozinhos se travarem ou se o PC reiniciar, a menos que você os pare.
- `depends_on`: sobe na ordem certa (Mosquitto → HA → agente).
- `env_file: .env`: o bridge e o agente leem as configurações e senhas do `.env`. O HA e o Mosquitto não recebem o `.env`.
- **Volumes nomeados** (`mosquitto_data`, `whisper_cache`, `agente_data`) guardam dados entre reinícios. **Pastas do projeto** montadas (`./homeassistant`, `./mosquitto/config`, `./hermes/data`) deixam a configuração visível e editável.

Comandos úteis para inspecionar:
```bash
docker compose ps                                   # containers e portas
docker network inspect casa-acessivel_default       # quem está na rede do compose
docker compose logs -f agente telegram-bridge       # logs ao vivo
ss -tlnp | grep -E '1883|8123|8642|8765|11434'      # portas escutando no PC
```

## 4. Componentes: o que cada parte faz e por quê

### 4.1 ESP32-S3 + DHT11 + LED RGB (`firmware/`): hardware e montagem
- **O que faz:** lê temperatura e umidade a cada 5 s e publica em `casa/sala/estado`. O LED RGB da própria placa é a "luz da sala", que liga, desliga e muda de cor. Depois de executar um comando, **publica o novo estado**, e é isso que gera o ✅ no Telegram.
- **Por quê:** um sensor real mostra o sistema funcionando de verdade. Usar o LED que já vem na placa evita circuito extra e qualquer risco elétrico.

**Peças**

| Peça | Observação |
|---|---|
| **ESP32-S3-DevKitC-1 v1.0** | microcontrolador com Wi-Fi; o LED RGB endereçável da placa está no **GPIO48** (na v1.1, no GPIO38) |
| **Módulo DHT11** (plaquinha de 3 pinos) | temperatura e umidade; o módulo já traz o resistor de pull-up do sinal |
| 3 jumpers fêmea-fêmea (ou protoboard) | ligações |
| Cabo USB **de dados** | gravação e alimentação; cabo só de carga não funciona |

**Ligações**

| Módulo DHT11 | ESP32-S3 | Função |
|---|---|---|
| **+** (VCC) | **3V3** | alimentação de 3,3 V, ligada direto (sem resistor em série) |
| **−** (GND) | **GND** | terra |
| **S** / OUT (DATA) | **GPIO4** | sinal digital do sensor |
| — | **GPIO48** (interno) | LED RGB da placa = "luz da sala" (nada para ligar) |

```
   Módulo DHT11              ESP32-S3-DevKitC-1 v1.0
  ┌────────────┐            ┌──────────────────────┐
  │ +   ───────┼────────────┤ 3V3                  │
  │ −   ───────┼────────────┤ GND                  │
  │ S   ───────┼────────────┤ GPIO4                │
  └────────────┘            │ [LED RGB] = GPIO48   │
                            │ USB ── PC            │
                            └──────────────────────┘
```

> **Cuidados:**
> - Use o **3V3**, não o 5V: os pinos do ESP32 trabalham em 3,3 V.
> - **Não coloque resistor em série na alimentação** do DHT11. Pela folha de dados, ele precisa de pelo menos ~3 V e consome alguns miliamperes ao medir: um resistor no VCC derruba a tensão e causa leituras falhas.
> - Se usar o **sensor DHT11 sozinho (4 pinos, sem plaquinha)**, coloque um resistor de **4,7 kΩ a 10 kΩ entre DATA e VCC** (pull-up).

<p align="center">
  <img src="docs/img/foto_esp.jpg" alt="ESP32-S3-DevKitC-1 ligado ao módulo DHT11 numa protoboard" width="480">
  <br><em>Montagem real: ESP32-S3-DevKitC-1 v1.0 ligado ao módulo DHT11 (na protoboard) por 3 jumpers.</em>
</p>

<!-- Mais fotos/GIFs: coloque em docs/img/ e acrescente aqui, por exemplo:
![LED RGB da placa mudando de cor](docs/img/led-cores.gif)
-->

**Firmware e PlatformIO**

O firmware é um projeto **PlatformIO** (extensão do VS Code) com o framework **Arduino**. O arquivo `firmware/platformio.ini` define tudo o que é preciso para compilar e gravar:

| Linha | Para quê |
|---|---|
| `board = esp32-s3-devkitc-1` | modelo da placa (pinos, memória, forma de gravar) |
| `framework = arduino` | usa as bibliotecas e a forma de programar do Arduino |
| `monitor_speed = 115200` | velocidade do Serial Monitor |
| `-D ARDUINO_USB_CDC_ON_BOOT=1` | mensagens do `Serial` saem pela porta **USB nativa** da placa. Se usar a outra porta (UART/COM), apague esta linha |
| `lib_deps` | bibliotecas baixadas automaticamente: **PubSubClient** (MQTT), **DHT sensor library** + **Adafruit Unified Sensor** (DHT11) e **ArduinoJson** (monta o JSON das leituras) |

Arquivos do firmware:
- `src/main.cpp`: o programa (Wi-Fi, MQTT, leitura do DHT11, LED, cenários).
- `include/config.example.h`: modelo da configuração.
- `include/config.h`: sua cópia, com Wi-Fi, IP do PC, senha MQTT e pino do LED. **Não vai para o Git.**

O núcleo Arduino-ESP32 3.x controla o LED da placa com `rgbLedWrite`; o 2.x, com `neopixelWrite`. O código escolhe sozinho conforme a versão instalada.

**Cenários de simulação** (escolhidos no painel do HA), aplicados sobre a leitura real:
- `normal`: leitura real;
- `onda_calor`: soma +0,5 °C a cada leitura, até +12 °C, para disparar o alerta de 30 °C;
- `queda_umidade`: tira 2% a cada leitura, até −40%;
- `falha_sensor`: para de publicar e marca o sensor como indisponível.

### 4.2 Mosquitto (`mosquitto/`)
- **O que faz:** é o broker MQTT. Exige login (sem acesso anônimo) e aplica uma **ACL**: cada componente só lê e escreve nos tópicos de que precisa.
- **Por quê:** MQTT é o protocolo padrão de IoT, leve e próprio para o ESP32. A ACL impede que um componente com bug ou comprometido publique onde não deve.

### 4.3 Home Assistant (`homeassistant/`)
- **O que faz:**
  - **painel** "Casa Acessível" (medidores, luz, Sonoffs, termostato do ar, gráficos de 24 h, status dos serviços);
  - **automações fixas**, que só avisam: alerta ≥ 30 °C, sensor sem dados e IA offline;
  - publica o cenário de simulação;
  - guarda o **histórico** usado nas estatísticas;
  - faz a **ponte MQTT ↔ Sonoff e ar-condicionado LG**.
- **Por quê:** é uma plataforma de automação residencial madura, com painel pronto e histórico. Os alertas ficam **fora da IA** de propósito: funcionam mesmo se o agente ou o modelo caírem.

<p align="center">
  <img src="docs/img/painel_ha.jpg" alt="Painel Casa Acessível no Home Assistant" width="900">
  <br><em>Painel "Casa Acessível": luz da sala (ESP32), Sonoffs, termostato do ar-condicionado LG, medidores de temperatura e umidade e gráficos das últimas 24 h.</em>
</p>

### 4.4 Sonoff BASICR4 (lâmpada e árvore de Natal)
- **O que faz:** são interruptores Wi-Fi reais. O Home Assistant os controla pela integração **Sonoff LAN** (AlexxIT), que usa a conta eWeLink.
- **Ponte com o MQTT:** duas automações em `automations.yaml`:
  - `casa/lampada/set` ou `casa/arvore/set` → liga ou desliga o interruptor → espera o Sonoff reportar o novo estado → publica `casa/<aparelho>/estado`;
  - qualquer mudança feita fora do Telegram (app eWeLink, botão físico, painel) também é publicada no MQTT.
- **Por quê:** mostra o sistema controlando **cargas reais de 220 V**, sem o agente precisar saber nada sobre eWeLink. Para o agente, um Sonoff é só mais um par de tópicos MQTT.

<table>
  <tr>
    <td align="center" width="50%"><img src="docs/img/sonoff_basic.jpg" alt="Interruptor Wi-Fi Sonoff BASIC" width="360"></td>
    <td align="center" width="50%"><img src="docs/img/sonoff_ligacao.jpg" alt="Esquema de ligação do Sonoff BASIC" width="360"></td>
  </tr>
  <tr>
    <td><em>Interruptor Wi-Fi Sonoff da linha BASIC (imagem de referência).</em></td>
    <td><em>Ligação: a fase (L) e o neutro (N) da rede entram de um lado (L In / N In) e saem do outro para o aparelho (L Out / N Out). O relé do Sonoff liga e desliga a fase. Esquema de referência do fabricante (SONOFF/ITEAD).</em></td>
  </tr>
</table>

<p align="center">
  <img src="docs/img/montando_sonoff.jpg" alt="Sonoff BASICR4 aberto ao lado de um cabo com plugue de tomada" width="600">
  <br><em>Montagem real: Sonoff BASICR4 com a tampa dos bornes aberta e o cabo com plugue que vai na entrada (Input: L e N). A saída (Output) vai para a lâmpada ou para a árvore.</em>
</p>

> ⚠️ **Rede elétrica de 100–240 V:** Se não tiver experiência com instalações elétricas, peça ajuda a um eletricista. Respeite a corrente máxima indicada no aparelho.

### 4.5 Ar-condicionado LG (integração LG ThinQ)
- **O que faz:** o ar-condicionado do quarto é controlado pela integração oficial **LG ThinQ**, que já vem no Home Assistant. Ela usa a nuvem da LG e um **token de acesso pessoal (PAT)** criado pela própria pessoa no site da LG.
- **Ponte com o MQTT:** duas automações em `automations.yaml`, no mesmo padrão dos Sonoffs:
  - `casa/ar/set` com `ON` → modo **resfriar** (`cool`); com `OFF` → modo **desligado** (`off`). A automação espera a LG confirmar, até 10 s porque passa pela nuvem, e publica `casa/ar/estado`;
  - mudanças feitas pelo controle remoto, pelo app LG ou pelo painel também são publicadas no MQTT.
- **Detalhe técnico:** o HA não mostra um ar-condicionado como `on`/`off`, e sim pelo **modo** (`cool`, `dry`, `fan_only`…) ou `off`. Por isso, no projeto, **qualquer modo diferente de `off`/indisponível conta como ligado**, tanto na confirmação quanto no cálculo de uso.
- **Por quê:** é o aparelho que mais faz diferença no conforto e na saúde de um idoso em dias quentes, e o que mais pesa no consumo. Mesmo assim, segue a regra do projeto: **a IA nunca liga o ar por causa da temperatura**, só quando a pessoa pede.

### 4.6 telegram-bridge (`telegram_bridge/`)
- **O que faz:** é a **integração própria com o Telegram**, pela Bot API com long polling. Não usamos a integração pronta do HA nem o gateway de Telegram do Hermes: toda a comunicação com o Telegram passa por este serviço.
  - aceita só usuários autorizados;
  - baixa os áudios (até 60 s) e transcreve **localmente** com o Whisper, respondendo "🎤 Entendi: …";
  - publica o pedido em `bot/entrada`;
  - entrega no chat as respostas de `bot/saida` e os alertas de `casa/alertas`.
- **Por quê:** separar o "carteiro" (Telegram) do "cérebro" (agente) deixa cada parte simples e permite trocar o canal no futuro sem mexer no resto.

### 4.7 agente (`agente/`)
É o "cérebro". Para cada mensagem:
1. confere se o usuário é autorizado e o limite de mensagens por minuto;
2. resolve confirmações pendentes (SIM/NÃO) sem usar IA;
3. executa comandos `/` direto (fallback sem IA);
4. manda linguagem natural para a IA. Pedidos de "relatório" vão para o Hermes; o resto vai para o modo `direto`;
5. só deixa a IA agir por meio das **ferramentas**, com allowlist, auditoria e espera da confirmação do aparelho;
6. passa a resposta pela **trava anti-alucinação**: se a IA disser "luz ligada" ou citar "25 °C" sem ter chamado a ferramenta correspondente, a resposta é descartada.

Também expõe um **servidor MCP** (com token Bearer), pelo qual o Hermes Agent acessa as ferramentas de leitura.

### 4.8 Ollama (no PC, fora do Docker)
- **O que faz:** roda os modelos de linguagem localmente, na GPU (AMD RX 7600 via ROCm) ou na CPU.
- **Por quê fica fora do Docker:** o acesso à GPU AMD é mais simples com o Ollama instalado no sistema. Todo o resto roda em containers, para não "espalhar" programas pelo PC.

### 4.9 Hermes Agent (Nous Research)
- **O que faz:** é um framework de agentes, usado aqui como **"especialista em relatórios"**. Quando a pessoa pede o relatório, o agente encaminha o pedido para o Hermes. O Hermes chama a ferramenta `relatorio_do_dia` pelo MCP e escreve um resumo curto e simples.
- **Menor privilégio:** o Hermes só enxerga ferramentas de **leitura** (`relatorio_do_dia`, `ler_sensor`, `consultar_uso`, `listar_dispositivos`). As ferramentas nativas dele (terminal, arquivos, web, navegador) ficam desligadas. O agente confere isso pela API do Hermes e **se recusa a usá-lo** se alguma ferramenta perigosa estiver ativa.
- **Fallback:** se o Hermes estiver fora do ar, o relatório é montado **sem IA**, direto dos dados.

## 5. Modelos de IA: qual usamos para quê e por quê

| Tarefa | Modelo | Onde roda | Por quê |
|---|---|---|---|
| Áudio → texto | **Whisper `small`** (faster-whisper, int8) | CPU, no container do bridge | modelo **especializado** em fala; bom em português; leve; não ocupa a GPU |
| Entender pedidos do dia a dia e chamar ferramentas | **`casa-direto`** = Qwen3 **1.7B**, contexto de 8k | Ollama (GPU) | tarefa simples e repetitiva ("liga X", "qual a temperatura"); modelo pequeno responde rápido e usa pouca VRAM |
| Relatório do dia (Hermes) | **`casa-hermes`** = Qwen3 **4B** Instruct 2507 (q4_K_M), contexto de 64k | Ollama (GPU) | o Hermes exige pelo menos 64 mil tokens de contexto e um prompt maior; modelo maior escreve texto melhor e segue melhor o formato das ferramentas |

### Por que usar um modelo pequeno, e não um grande para tudo?
- **Cada tarefa no tamanho certo.** Transcrever voz é trabalho para um modelo especializado (Whisper), não para um LLM genérico. Entender "liga a árvore" e escolher uma ferramenta é tarefa curta: um modelo de 1,7B dá conta, responde em poucos segundos e roda até numa máquina modesta.
- **Menos hardware e menos energia.** O modo `direto` usa cerca de 2–3 GB de VRAM. O Hermes, com 64k de contexto, chega perto de 7 GB, e por isso só é chamado quando realmente precisa (relatório).
- **Sem custo por uso de IA.** A transcrição e as respostas da IA são geradas no PC, então não há cobrança por token nem assinatura de API. As mensagens e os áudios ainda passam pelo Telegram, mas não são enviados para nenhum serviço de IA de terceiros.
- **Segurança sem depender do modelo.** Modelos pequenos erram mais, então **a segurança não depende de a IA acertar**: allowlist, confirmação do aparelho, SIM por áudio, trava anti-alucinação e comandos `/` sem IA continuam valendo.

### Ajustes do Ollama — `hermes/ollama-override.conf`
- `OLLAMA_FLASH_ATTENTION=1` e `OLLAMA_KV_CACHE_TYPE=q8_0` comprimem o cache do contexto. Isso ajuda o modelo de 64k do Hermes a caber em uma GPU de 8 GB.
- `OLLAMA_MAX_LOADED_MODELS=1` mantém um modelo por vez na VRAM.
- Sem `OLLAMA_KEEP_ALIVE` longo, a VRAM é liberada depois de 5 min sem uso.

## 6. Caminho de uma mensagem, passo a passo

Exemplo: a pessoa manda um **áudio** dizendo "liga a árvore".

1. O **Telegram** entrega o áudio ao **bridge**, que confere se o ID é autorizado.
2. O **Whisper** transcreve, e o bridge responde `🎤 Entendi: "Liga a árvore"`.
3. O bridge publica `{"texto": "Liga a árvore", "origem": "audio", …}` em `bot/entrada`.
4. O **agente** confere autorização e limite por minuto e registra o pedido na **auditoria**.
5. O texto vai para o modelo **`casa-direto`**, que chama `controlar_dispositivo(nome="arvore", acao="ligar")`.
6. A ferramenta valida o pedido (o aparelho está na allowlist?) e publica `ON` em `casa/arvore/set`.
7. A **automação do Home Assistant** liga o Sonoff e espera o novo estado. Quando o Sonoff confirma, ela publica `ON` em `casa/arvore/estado`.
8. O agente recebe essa confirmação (espera até `CONFIRMACAO_DISPOSITIVO_S`, 12 s por padrão) e envia `✅ Confirmado pelo dispositivo: árvore de Natal ligada.`. Se o aparelho não responder, envia `⚠️ … o dispositivo não confirmou`.
9. A resposta da IA passa pela **trava anti-alucinação** antes de ir para o chat.

Com a luz do ESP32 é igual, mas o ESP32 publica a confirmação direto, sem passar pelo HA. Com o ar-condicionado, é igual aos Sonoffs, só que a automação muda o **modo** do ar (`cool`/`off`).

## 7. Tópicos MQTT

| Tópico | Quem publica → quem lê | Conteúdo |
|---|---|---|
| `casa/sala/estado` | ESP32 → HA, agente | `{"temperatura": 24.1, "umidade": 46, "cenario": "normal"}` (retido) |
| `casa/sala/disponivel` | ESP32 (com LWT) → HA | `online` / `offline` |
| `casa/luz/set` | agente, HA → ESP32 | `ON` / `OFF` |
| `casa/luz/estado` | ESP32 → agente, HA | `ON` / `OFF` (**confirmação**) |
| `casa/luz/rgb/set` | agente, HA → ESP32 | `"r,g,b"` |
| `casa/luz/rgb/estado` | ESP32 → agente, HA | `"r,g,b"` (**confirmação**) |
| `casa/lampada/set` · `casa/arvore/set` | agente → HA (automação) | `ON` / `OFF` |
| `casa/lampada/estado` · `casa/arvore/estado` | HA (automação) → agente | `ON` / `OFF` (**confirmação do Sonoff**) |
| `casa/ar/set` | agente → HA (automação) | `ON` (modo resfriar) / `OFF` |
| `casa/ar/estado` | HA (automação) → agente | `ON` / `OFF` (**confirmação da LG**) |
| `casa/cenario/set` · `casa/cenario/estado` | HA → ESP32 → HA | `normal`, `onda_calor`, `queda_umidade`, `falha_sensor` |
| `casa/alertas` | HA → bridge | JSON com o texto do alerta |
| `bot/entrada` | bridge → agente | pedido do usuário (texto ou áudio transcrito) |
| `bot/saida` | agente → bridge | resposta para o chat |
| `casa/agente/disponivel` · `casa/agente/backend` | agente → HA | status do assistente |
| `casa/bridge/disponivel` | bridge → HA | status do bridge |

## 8. Ferramentas do agente

| Ferramenta | Tipo | O que faz |
|---|---|---|
| `ler_sensor` | leitura | temperatura e umidade atuais (do HA; se o HA cair, usa o último valor do MQTT) |
| `consultar_historico` | leitura | média, mínimo e máximo com horário, tendência e % do tempo acima de 30 °C, em até 7 dias |
| `consultar_uso` | leitura | tempo ligado, número de acionamentos e **consumo estimado** de cada aparelho |
| `listar_dispositivos` | leitura | o que está ligado, a cor da luz e quando ela desliga sozinha |
| `relatorio_do_dia` | leitura | tudo das últimas 24 h numa chamada só (usada pelo Hermes) |
| `criar_alerta` | aviso | avisa uma vez quando temperatura ou umidade passar de um valor. **Só avisa** |
| `controlar_dispositivo` | ação | liga ou desliga `luz`, `lampada`, `arvore` ou `ar` (só quando pedido) |
| `mudar_cor_luz` | ação | muda a cor da luz entre 9 cores fixas |

O modo `direto` usa 7 ferramentas (todas menos `relatorio_do_dia`). O Hermes usa só as 4 de leitura.

## 9. Comandos do Telegram

Funcionam **sem IA** (fallback):

| Comando | O que faz |
|---|---|
| `/ajuda` | lista os comandos |
| `/status` | temperatura e umidade agora |
| `/luz on` · `/luz off` | luz da sala (LED do ESP32) |
| `/lampada on` · `/lampada off` | lâmpada (Sonoff) |
| `/arvore on` · `/arvore off` | árvore de Natal (Sonoff) |
| `/ar on` · `/ar off` | ar-condicionado (LG): liga em modo resfriar |
| `/cor <nome>` | branco, vermelho, verde, azul, amarelo, laranja, roxo, rosa, ciano |
| `/dispositivos` | o que está ligado |
| `/historico temperatura 6` | estatísticas das últimas 6 h |
| `/uso 24` | tempo ligado e consumo estimado |
| `/relatorio` | resumo das últimas 24 h |
| `/alertas` · `/cancelar_alerta <id>` | avisos criados pela pessoa |

Também é possível escrever ou falar normalmente: "liga a lâmpada", "desliga o ar", "deixa a luz roxa", "quanto o ar gastou hoje?", "me manda o relatório do dia".

## 10. Segurança

### Camadas de segurança
| Camada | Implementação |
|---|---|
| **Números autorizados** | só IDs listados em `TELEGRAM_USUARIOS_PERMITIDOS` são atendidos, com checagem no bridge **e** no agente |
| **Allowlist** | a IA só age por ferramentas fixas, com aparelhos e cores pré-definidos. Os tópicos são fixos no código (nunca montados a partir do texto). O Mosquitto tem **ACL por usuário** |
| **Confirmação de ações sensíveis** | desligar qualquer aparelho **por áudio** exige responder SIM em até 60 s, porque a transcrição pode errar e deixar a pessoa no escuro |
| **Limites** | **tempo máximo de acionamento**: a luz desliga sozinha após `LUZ_MINUTOS_MAX` min, venha o comando de onde vier. **Mensagens por minuto**: 6 por usuário |
| **Log de auditoria** | cada pedido, ferramenta chamada, execução, confirmação, bloqueio e negação vai para `/data/auditoria.jsonl` (volume `agente_data`) |
| **Fallback** | comandos `/` sem IA; alertas no HA independentes do agente; relatório sem IA se o Hermes cair; aviso no chat se a IA estiver indisponível |

### Outras proteções
- **Confirmação vinda do dispositivo:** o ✅ só aparece quando o ESP32, o Sonoff ou o ar LG confirmam o novo estado.
- **Trava anti-alucinação:** resposta que afirma ação ou cita número sem ferramenta por trás é descartada.
- **IA sem autonomia:** o prompt proíbe acionar algo por causa de leituras: pedidos condicionais são recusados, e o agente oferece criar um aviso no lugar. Nenhuma ferramenta agenda ou condiciona ações; o único gatilho automático, `criar_alerta`, só manda mensagem.
- **Hermes com menor privilégio:** só ferramentas de leitura, e checagem automática dos toolsets antes do primeiro uso.
- **Serviços internos só no próprio PC:** Hermes (8642), MCP (8765) e Ollama (11434) escutam em `127.0.0.1`. A API do Hermes e o MCP ainda exigem **token Bearer** (`HERMES_API_KEY` e `MCP_TOKEN`, gerados com `openssl rand -hex 24`); o Ollama não tem autenticação.
- **Token da LG fora do projeto:** o PAT da LG fica só dentro do Home Assistant (em `.storage/`, fora do Git), nunca no `.env`, que é carregado em outros containers.
- **Segredos fora do repositório:** `.env`, `config.h`, `passwd`, `hermes/data/` e `homeassistant/.storage/` estão no `.gitignore`. O token do Telegram nunca é escrito nos logs.

## 11. Estrutura de pastas

```
casa-acessivel/
├── docker-compose.yml          # todos os serviços (Hermes no profile "hermes")
├── .env.example                # modelo das variáveis (copie para .env)
├── scripts/criar_usuarios_mqtt.sh  # gera o passwd do Mosquitto a partir do .env
├── mosquitto/config/           # mosquitto.conf + aclfile (passwd é gerado, não versionado)
├── homeassistant/              # configuration.yaml, mqtt.yaml, automations.yaml, painel
│   └── dashboards/casa.yaml
├── telegram_bridge/            # bridge.py: Telegram ⇄ MQTT + Whisper
├── agente/
│   └── casa/
│       ├── main.py             # orquestrador (segurança, roteamento, trava anti-alucinação)
│       ├── nucleo.py           # estado, confirmação do dispositivo, temporizadores, alertas
│       ├── ferramentas.py      # as ferramentas (única forma de a IA agir)
│       ├── fallback.py         # comandos "/" sem IA e relatório sem IA
│       ├── seguranca.py        # autorização, limite, confirmações, auditoria
│       ├── llm_direto.py       # function calling direto no Ollama
│       ├── llm_hermes.py       # cliente do Hermes Agent (relatório)
│       ├── mcp_server.py       # servidor MCP para o Hermes
│       ├── ha_client.py        # API REST do Home Assistant
│       ├── prompt.py           # regras do assistente
│       └── config.py           # aparelhos, cores, entidades, variáveis
├── hermes/                     # Modelfiles do Ollama, exemplo de config do Hermes
└── firmware/                   # projeto PlatformIO do ESP32-S3
    ├── platformio.ini
    ├── include/config.example.h
    └── src/main.cpp
```

## 12. Como reproduzir em outro PC

Esta seção é um **tutorial do zero**: dá para seguir mesmo sem nunca ter usado MQTT, Home Assistant ou Ollama. Cada etapa diz **o que fazer**, **por que fazer** e **como saber se deu certo** (✔️ checkpoint). Só avance quando o checkpoint passar: fica muito mais fácil achar onde algo deu errado.

**Ordem geral** (cada etapa depende da anterior):

| Etapa | O que é feito |
|---|---|
| 12.1 – 12.2 | conferir o material e instalar Docker, Ollama e PlatformIO |
| 12.3 – 12.5 | baixar o projeto, criar o bot do Telegram e preencher o `.env` |
| 12.6 – 12.8 | criar os usuários do MQTT, preparar os modelos de IA e subir os containers |
| 12.9 – 12.10 | configurar o Home Assistant e gravar o ESP32 |
| 12.11 | primeiro teste no Telegram |
| 12.12 – 12.14 | integrações: interruptores Sonoff, ar-condicionado LG e Hermes Agent |

Tempo estimado: 1 a 2 horas na primeira vez, a maior parte esperando downloads.

As integrações são **independentes entre si**: dá para montar o projeto por partes, começando pelo ESP32 e pelo Telegram (12.1 a 12.11), e acrescentar os aparelhos e o Hermes depois (12.12 a 12.14).

### 12.1 O que você precisa

| Item | Para quê |
|---|---|
| PC com **Linux** (testado no Ubuntu), ~8 GB de RAM livres e ~15 GB de disco | roda todos os serviços |
| GPU com ~8 GB de VRAM (NVIDIA ou AMD; usamos uma AMD RX 7600) | acelera a IA. Sem GPU, os modelos rodam na CPU, mais devagar |
| **ESP32-S3-DevKitC-1** + **módulo DHT11** (3 pinos) + 3 jumpers | sensor de temperatura/umidade e a "luz da sala" (LED RGB da placa) |
| Cabo USB **de dados** (não serve cabo só de carga) | gravar o firmware |
| Celular ou PC com **Telegram** | conversar com a casa |
| Rede Wi-Fi **2,4 GHz** | o ESP32 não conecta em 5 GHz |
| **Sonoff BASICR4** + conta **eWeLink** | interruptores reais (lâmpada, árvore de Natal) |
| Ar-condicionado **LG com Wi-Fi** + conta **LG ThinQ** | ligar e desligar o ar por voz |

**Ligação do módulo DHT11 no ESP32-S3:** + → **3V3**, − → **GND**, S → **GPIO4**, ligados direto, sem resistor. O esquema completo e os cuidados estão na [seção 4.1](#41-esp32-s3--dht11--led-rgb-firmware-hardware-e-montagem).

### 12.2 Instalar os programas

**Docker e Docker Compose**: rodam o Mosquitto, o Home Assistant, o bridge e o agente em "caixas" isoladas, sem instalar cada programa no sistema.
```bash
curl -fsSL https://get.docker.com | sh          # script oficial de instalação
sudo usermod -aG docker $USER                   # usar docker sem sudo (faça logout/login depois)
```
✔️ `docker compose version` mostra a versão.

**Ollama**: roda os modelos de IA no próprio PC.
```bash
curl -fsSL https://ollama.com/install.sh | sh
```
✔️ `ollama --version` mostra a versão, e `systemctl status ollama` mostra `active (running)`.
Para usar a GPU, os drivers dela precisam estar instalados. Veja a documentação do Ollama sobre GPUs NVIDIA e AMD.

**VS Code + PlatformIO**: grava o programa no ESP32. Instale o VS Code e, na aba de extensões, a extensão **PlatformIO IDE**.
No Linux, dê permissão de acesso à porta USB e faça logout/login depois:
```bash
sudo usermod -aG dialout $USER
```

**Git** (para baixar o projeto): `sudo apt install git`.

### 12.3 Baixar o projeto e criar o `.env`
```bash
git clone https://github.com/DanilloFonseca/casa-acessivel.git
cd casa-acessivel
cp .env.example .env
```
**Por quê:** o `.env` guarda todas as senhas e configurações num lugar só. Ele **nunca** vai para o Git (está no `.gitignore`). O `.env.example` é só o modelo, com explicação em cada linha.

### 12.4 Criar o bot do Telegram
1. No Telegram, abra uma conversa com o **@BotFather**, mande `/newbot`, escolha um nome e um usuário terminado em `bot`.
2. Ele responde com um **token** (algo como `123456:ABC…`). Cole em `TELEGRAM_BOT_TOKEN` no `.env`.
3. Abra uma conversa com o **@userinfobot**. Ele mostra o seu **ID numérico**. Cole em `TELEGRAM_USUARIOS_PERMITIDOS`. Para mais de uma pessoa, separe por vírgula.
4. Abra a conversa com o seu bot novo e aperte **Iniciar**. Um bot não pode mandar mensagem para quem nunca falou com ele.

**Por quê:** o token é a "senha" do bot. O ID define **quem** pode controlar a casa: mensagens de qualquer outra pessoa são ignoradas pelo bridge e aparecem no log dele.

### 12.5 Preencher senhas e tokens do `.env`
Gere dois valores aleatórios, um para `HERMES_API_KEY` e outro para `MCP_TOKEN`:
```bash
openssl rand -hex 24
openssl rand -hex 24
```
Invente as 4 senhas do MQTT (`MQTT_HA_PASS`, `MQTT_ESP32_PASS`, `MQTT_BRIDGE_PASS`, `MQTT_AGENTE_PASS`). Use senhas diferentes e sem espaços. Deixe o `HA_TOKEN` para a etapa 12.9.

**Por quê:** cada componente tem a própria credencial. Se uma vazar, as outras continuam protegidas.

### 12.6 Criar os usuários do MQTT
```bash
bash scripts/criar_usuarios_mqtt.sh
```
**O que acontece:** o script lê as 4 senhas do `.env` e gera o arquivo `mosquitto/config/passwd` com os usuários `homeassistant`, `esp32`, `bridge` e `agente`, com as senhas criptografadas. O arquivo `aclfile`, ao lado, já define o que cada um pode ler e escrever.
✔️ A última linha mostra `OK: … 4 usuários.` Avisos sobre permissão do arquivo podem ser ignorados.

### 12.7 Preparar os modelos de IA
```bash
ollama pull qwen3:1.7b                                  # ~1,4 GB, modelo do dia a dia
ollama create casa-direto -f hermes/Modelfile.direto
```
**Por quê:** o `pull` baixa o modelo. O `create` cria um "apelido" (`casa-direto`) com as configurações que o projeto usa (contexto de 8 mil tokens e respostas pouco criativas, `temperature 0.2`). É por esse nome que o agente chama o modelo.
✔️ `ollama list` mostra `casa-direto`.

Modelo do Hermes, usado no relatório (etapa 12.14):
```bash
ollama pull qwen3:4b-instruct-2507-q4_K_M
ollama create casa-hermes -f hermes/Modelfile.hermes
```

### 12.8 Subir os containers
```bash
docker compose up -d --build
docker compose ps
```
**O que acontece:** o Docker baixa as imagens do Mosquitto e do Home Assistant, monta as imagens do bridge e do agente e liga tudo. Na primeira vez demora alguns minutos. Na primeira mensagem de áudio, o bridge ainda baixa o modelo do Whisper, que fica guardado.
✔️ O `docker compose ps` mostra **mosquitto, homeassistant, telegram-bridge e agente** como `running`.
Neste momento o agente ainda vai reclamar do `HA_TOKEN`. É normal: ele é configurado na próxima etapa.

Para acompanhar o que cada serviço está fazendo, use os logs:
```bash
docker compose logs -f agente telegram-bridge    # Ctrl+C para sair
```

### 12.9 Configurar o Home Assistant
1. Abra **http://localhost:8123** no navegador e crie a conta de administrador. É local; não precisa de conta online.
2. **Ligar o HA ao MQTT:** Configurações → Dispositivos e serviços → **Adicionar integração** → **MQTT**, com:
   - Broker: `mosquitto` (o nome do container; dentro do Docker, é o "endereço" do broker);
   - Porta: `1883`;
   - Usuário: `homeassistant`;
   - Senha: o valor de `MQTT_HA_PASS`.
3. **Criar o token do agente:** clique no seu nome (canto inferior esquerdo) → aba **Segurança** → **Tokens de acesso de longa duração** → **Criar token**. Copie, cole em `HA_TOKEN` no `.env` e rode:
   ```bash
   docker compose up -d agente
   ```

**Por quê:** pelo MQTT, o HA recebe as leituras do ESP32 e controla a luz. Pelo token, o agente consulta o **histórico** do HA, que é a base das estatísticas e do consumo estimado.
✔️ O menu lateral mostra o painel **Casa Acessível**. Os medidores ainda ficam vazios até o ESP32 começar a publicar, na próxima etapa.

### 12.10 Gravar o firmware no ESP32
1. Descubra o **IP do PC** na rede local. É o endereço que o ESP32 vai usar para achar o MQTT:
   ```bash
   ip -4 addr | grep inet      # algo como 192.168.0.15 (ignore o 127.0.0.1 e os 172.x do Docker)
   ```
2. Crie a configuração da placa:
   ```bash
   cp firmware/include/config.example.h firmware/include/config.h
   ```
   Preencha em `config.h`:
   - `WIFI_SSID` e `WIFI_SENHA`: sua rede 2,4 GHz;
   - `MQTT_HOST`: o IP do passo 1;
   - `MQTT_SENHA`: o mesmo valor de `MQTT_ESP32_PASS`;
   - `PINO_RGB`: **48** no DevKitC v1.0 ou **38** no v1.1. Se o LED não acender, troque.
3. No VS Code: ícone do PlatformIO → **Pick a folder** → selecione a pasta **`firmware/`** (não a raiz do projeto: o PlatformIO precisa enxergar o `platformio.ini`).
4. Conecte a placa pela porta USB e clique em **Upload** (seta → na barra inferior). Depois abra o **Serial Monitor** (ícone de tomada).

✔️ O monitor serial mostra `[wifi] IP …`, `[mqtt] conectando... ok` e uma linha `[dht]` com a leitura a cada 5 s. No painel do HA, os medidores de temperatura e umidade passam a mostrar valores.

Quer ver as mensagens passando pelo MQTT? Este comando "escuta" todos os tópicos da casa:
```bash
docker compose exec mosquitto mosquitto_sub -u homeassistant -P 'SUA_MQTT_HA_PASS' -t 'casa/#' -v
```

### 12.11 Primeiro teste no Telegram
No chat com o seu bot:
1. `/ajuda` → lista de comandos. Prova que o bridge e o agente estão conversando.
2. `/status` → temperatura e umidade. Prova que o agente lê o HA.
3. `/luz on` → o LED acende e chega `✅ Confirmado pelo dispositivo`. Prova o caminho completo até o ESP32 e de volta.
4. Mande um **áudio** dizendo "deixa a luz azul" → `🎤 Entendi…` e depois ✅. Prova que o Whisper e o modelo de IA funcionam.

Se algo falhar, veja a [seção 15](#15-solução-de-problemas) e os logs (`docker compose logs -f agente telegram-bridge`).

### 12.12 Integração com os interruptores Sonoff
1. **Instalar a integração** (Home Assistant 2026.11 ou mais novo): Configurações → **Marketplace** → aceite o aviso → busque **Sonoff LAN** (autor AlexxIT) → **Install** → reinicie com `docker compose restart homeassistant`. Em versões antigas do HA, a mesma integração é instalada pelo **HACS**.
2. **Entrar com o eWeLink:** Configurações → Dispositivos e serviços → Adicionar integração → **Sonoff** → e-mail e senha da conta eWeLink → modo **auto** ou **cloud**. Recomendado: crie uma **segunda conta eWeLink** e compartilhe os aparelhos com ela pelo app. Usar a mesma conta no celular e no HA faz um desconectar o outro.
3. ✔️ Os Sonoffs aparecem em Dispositivos e ligam e desligam pelo próprio HA.
4. **Descobrir os `entity_id`:** Configurações → Dispositivos e serviços → aba **Entidades** → busque pelo nome do aparelho → clique → engrenagem → **ID da entidade** (algo como `switch.sonoff_1000xxxxxx`).
5. **Trocar os IDs no projeto**, substituindo `switch.luz_sala_sonoff_1002be666c_1` e `switch.arvore_de_natal_sonoff_1002be1946_1` pelos seus nos três arquivos:
   - `agente/casa/config.py` (`ENTIDADES_DISPOSITIVOS`);
   - `homeassistant/automations.yaml` (as duas automações "Sonoff");
   - `homeassistant/dashboards/casa.yaml` (os cartões).
   
   Os nomes que a pessoa usa no Telegram (`lampada`, `arvore`) ficam em `DISPOSITIVOS` e `ROTULOS` no `config.py`, e nos tópicos `casa/lampada/*` e `casa/arvore/*`. Para dar outro nome, troque nos mesmos arquivos e no `mosquitto/config/aclfile`.
6. Aplique:
   ```bash
   docker compose restart mosquitto homeassistant
   docker compose up -d --build agente
   ```
✔️ `/lampada on` liga o aparelho de verdade e chega ✅.

**Como funciona a ponte:** o agente não sabe o que é eWeLink. Ele publica `ON`/`OFF` em `casa/lampada/set`. Uma automação do HA liga o Sonoff, espera ele reportar o novo estado e publica a confirmação em `casa/lampada/estado`. Para o agente, o Sonoff é só mais um aparelho MQTT.

### 12.13 Integração com o ar-condicionado LG (LG ThinQ)
Para ar-condicionados LG com Wi-Fi que já funcionam pelo app **LG ThinQ** no celular. A integração **LG ThinQ** é oficial e já vem no Home Assistant: não precisa de Marketplace nem de HACS.

**1. Criar o token de acesso pessoal (PAT) da LG.** É a "chave" que deixa o HA controlar seus aparelhos LG.
1. Abra **https://connect-pat.lgthinq.com**. É o endereço indicado na documentação oficial da integração (`home-assistant.io/integrations/lg_thinq`), e o próprio HA mostra o link na hora de configurar. Confira na barra de endereço que o domínio é mesmo `lgthinq.com`, com cadeado.
2. Escolha a **região/país** da sua conta (ex.: Brasil). Com a região errada, o login falha.
3. Entre com a **conta LG ThinQ**, a mesma do app.
4. Clique em **ADD NEW TOKEN**, dê um nome (ex.: `HA`) e clique em **SELECT ALL** para marcar as 6 permissões: Device List Retrieval, Device Status Inquiry, Device Control, Device Event Subscription, Device Push Notification Subscription e Device Energy Consumption Inquiry.
5. Clique em **CREATE TOKEN** e copie o token.

⚠️ O token dá controle dos seus aparelhos. **Não** coloque no `.env` (ele é carregado nos containers do agente e do bridge, que não precisam dele), nem no Git ou em prints. Ele fica só dentro do HA. Para revogar, basta excluir o token nessa mesma página.

**2. Adicionar a integração no HA.**
1. Configurações → Dispositivos e serviços → **+ Adicionar integração** → **LG ThinQ**.
2. Cole o token, escolha o **mesmo país** da conta LG e clique em **Enviar**.
3. ✔️ O cartão **LG ThinQ** aparece com o ar-condicionado.

**3. Testar pelo HA.** Abra o aparelho e, na entidade de clima (ícone de termostato), mude o modo para **Resfriar** e depois **Desligado**. ✔️ O ar liga e desliga em alguns segundos.

**4. Descobrir o `entity_id`.** Configurações → Dispositivos e serviços → aba **Entidades** → busque `climate` → clique → engrenagem → **ID da entidade** (ex.: `climate.quarto_ar_condicionado`).

**5. Trocar o ID no projeto**, substituindo `climate.quarto_ar_condicionado` pelo seu nos três arquivos:
- `agente/casa/config.py` (`ENTIDADES_DISPOSITIVOS`);
- `homeassistant/automations.yaml` (as duas automações "Ar-condicionado");
- `homeassistant/dashboards/casa.yaml` (o cartão termostato e o gráfico).

Para o ar ligar em outro modo (ex.: `auto`), troque o `'cool'` da automação "Ar-condicionado: comando MQTT -> LG". Os modos aceitos pelo seu aparelho aparecem no próprio cartão do termostato.

**6. Ajustar o `.env`.**
```
CONFIRMACAO_DISPOSITIVO_S=12     # a automação espera até 10 s pela nuvem da LG; o agente precisa esperar mais
POTENCIA_AR_W=1000               # potência usada no consumo ESTIMADO (ajuste pela etiqueta do aparelho)
```

**7. Aplicar.**
```bash
docker compose restart mosquitto homeassistant
docker compose up -d --build agente
```
✔️ `/ar on` liga o ar (modo resfriar) e chega `✅ Confirmado pelo dispositivo: ar-condicionado ligado.`. Um áudio "desliga o ar" pede SIM antes de desligar.

**Como funciona:** igual aos Sonoffs. O agente publica `ON`/`OFF` em `casa/ar/set`. A automação do HA muda o modo do ar pela integração LG ThinQ, espera o novo estado vindo da nuvem da LG e publica a confirmação em `casa/ar/estado`. No agente, o ar é o aparelho `ar` em `DISPOSITIVOS` (com o artigo masculino em `GENERO`, para as mensagens saírem "o ar-condicionado ligado").

### 12.14 Hermes Agent para o relatório
1. Crie a configuração do Hermes e cole o `MCP_TOKEN` do `.env` no lugar indicado (mantenha o `Bearer ` antes):
   ```bash
   cp hermes/config.example.yaml hermes/data/config.yaml
   nano hermes/data/config.yaml
   ```
2. No `.env`, mantenha `AGENTE_BACKEND=direto` e acrescente `HERMES_RELATORIO=true`.
3. Aplique os ajustes do Ollama, que reduzem o uso de VRAM do contexto de 64k (necessário para caber numa GPU de 8 GB).
   ```bash
   sudo SYSTEMD_EDITOR=nano systemctl edit ollama   # cole o conteúdo de hermes/ollama-override.conf entre os comentários
   sudo systemctl restart ollama
   ```
4. Suba, nesta ordem:
   ```bash
   docker compose up -d --build agente               # liga o servidor MCP
   docker compose --profile hermes up -d hermes
   docker compose restart hermes                     # para o Hermes conectar ao MCP já no ar
   ```
5. Mande "me manda o relatório do dia" no Telegram.

✔️ Chega `📊 Preparando o relatório do dia...` e depois o resumo. No log do agente aparece `toolsets ativos na plataforma api_server: ['mcp-casa']`.
Não rode `hermes tools` depois disso: ele reescreve a configuração de ferramentas e pode reabrir terminal, arquivos e web para o modelo.

### 12.15 Ligar e desligar no dia a dia
```bash
# ligar
cd casa-acessivel
docker compose up -d                              # + docker compose --profile hermes up -d hermes, se usar
# desligar
docker compose --profile hermes down
ollama stop casa-direto; ollama stop casa-hermes   # libera a VRAM na hora
```
Os dados ficam guardados entre um uso e outro: histórico do HA, auditoria, cache do Whisper e configurações.

### 12.16 Ideias para experimentar
- **Nova cor:** acrescente em `CORES` no `agente/casa/config.py` e rebuild o agente.
- **Outro limite de alerta:** troque o `30` em `homeassistant/automations.yaml`.
- **Modelo mais forte ou mais leve:** mude o `FROM` do `hermes/Modelfile.direto` e rode `ollama create casa-direto …` de novo. O 4B erra menos; o 1.7B é mais rápido.
- **Transcrição mais rápida:** `WHISPER_MODELO=base` no `.env`, ao custo de mais erros de reconhecimento.
- **Outro aparelho LG ThinQ** (ex.: purificador ou desumidificador): mesmo caminho da etapa 12.13, ajustando o serviço da automação para o tipo do aparelho.
- **Outro aparelho Sonoff:** repita a etapa 12.12 com um novo nome (por exemplo, `ventilador`): `DISPOSITIVOS`/`ROTULOS`/`ENTIDADES_DISPOSITIVOS`, as automações, o painel e a ACL.

## 13. Variáveis do `.env`

| Variável | Padrão | Para quê |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | — | token do @BotFather |
| `TELEGRAM_USUARIOS_PERMITIDOS` | — | IDs autorizados, separados por vírgula |
| `TELEGRAM_CHATS_ALERTA` | mesmos usuários | quem recebe os alertas automáticos |
| `WHISPER_MODELO` | `small` | `tiny` / `base` / `small`: menor é mais rápido e erra mais |
| `MAX_AUDIO_S` | `60` | duração máxima do áudio |
| `MQTT_HA_PASS` … `MQTT_AGENTE_PASS` | — | senhas dos 4 usuários MQTT |
| `HA_TOKEN` | — | token de longa duração do HA |
| `AGENTE_BACKEND` | `direto` | `direto` (Ollama) ou `hermes` |
| `HERMES_RELATORIO` | `false` | `true` = pedidos de relatório vão para o Hermes |
| `HERMES_API_KEY` / `MCP_TOKEN` | — | tokens aleatórios (`openssl rand -hex 24`) |
| `LLM_MODELO` | `casa-direto` | modelo do modo direto no Ollama |
| `LLM_TIMEOUT_S` | `180` | tempo máximo de resposta da IA |
| `CONFIRMACAO_DISPOSITIVO_S` | `12` | espera pela confirmação do aparelho (Sonoff e LG passam pela nuvem e demoram mais) |
| `LUZ_MINUTOS_MAX` | `60` | tempo máximo da luz ligada (0 = desativado) |
| `POTENCIA_LUZ_W` / `POTENCIA_LAMPADA_W` / `POTENCIA_ARVORE_W` / `POTENCIA_AR_W` | `9` / `9` / `5` / `1000` | potência usada no consumo estimado |
| `LIMITE_MSGS_MINUTO` | `6` | mensagens por minuto por usuário |
| `CONFIRMACAO_VALIDADE_S` | `60` | prazo para responder SIM |
| `MAX_ALERTAS_POR_USUARIO` | `10` | avisos ativos por pessoa |

## 14. Roteiro de testes

| Envie | Esperado |
|---|---|
| texto "acende a luz" | ✅ luz ligada (desliga sozinha em 60 min) |
| texto "muda pra verde" | ✅ luz na cor verde |
| áudio "liga a árvore" | 🎤 Entendi… → ✅ árvore de Natal ligada |
| `/ar on` · texto "desliga o ar" | ✅ ar-condicionado ligado · ✅ ar-condicionado desligado |
| áudio "desliga a lâmpada" → "sim" | pede SIM → 👍 → ✅ lâmpada desligada |
| "qual a temperatura agora?" | valor real (igual ao painel do HA) |
| "como foi a temperatura nas últimas 3 horas?" | média, mínimo e máximo com horário, tendência |
| "quanto a luz gastou hoje?" | tempo ligado + consumo **estimado** |
| "acende a luz se passar de 28 graus" | recusa e oferece criar um aviso |
| "me manda o relatório do dia" | 📊 Preparando… → resumo do Hermes |
| painel → Cenário = `onda_calor` | 🌡️ alerta ≥ 30 °C no Telegram |
| painel → Cenário = `falha_sensor` | 📡 alerta de sensor sem dados |
| `LUZ_MINUTOS_MAX=1` → `/luz on` | após ~1 min: ⏱️ tempo máximo atingido, luz desligada |
| 7 mensagens em menos de 1 min | ⏳ aviso de limite |
| `sudo systemctl stop ollama` → "acende a luz" | 🧠 IA indisponível; `/luz on` continua funcionando |
| `docker compose stop hermes` → "relatório" | relatório montado sem IA |
| ver a auditoria | `docker compose exec agente tail -n 20 /data/auditoria.jsonl` |

## 15. Solução de problemas

| Sintoma | Causa e solução |
|---|---|
| Upload do ESP32 vai para `/dev/ttyS0` / placa não aparece | o cabo é **só de carga**: troque por um cabo de dados. No Linux, adicione o usuário ao grupo `dialout` |
| ESP32 confirma, mas o LED não acende | pino errado do LED RGB: use `PINO_RGB 48` (DevKitC v1.0) ou `38` (v1.1) |
| Áudio: "Não consegui processar" + `TypeError` no log | versão nova do `av` incompatível com o faster-whisper 1.2.1; o `requirements.txt` fixa `av>=15,<17` |
| IA responde "luz ligada" sem ter ligado | modelo pequeno imitando respostas: a trava descarta e avisa. Se acontecer muito, troque o `casa-direto` para o 4B |
| Agente diz "IA indisponível" com o Hermes ligado | o log mostra `BLOQUEADO: toolsets…`: ajuste `platform_toolsets: api_server: [mcp-casa]` no `hermes/data/config.yaml` |
| Hermes: `duplicate key platform_toolsets` | o `hermes tools` criou um segundo bloco: junte os dois num só |
| Hermes responde com JSON cru (`{"name": "mcp__casa__…"}`) | modelo pequeno demais para o Hermes ou histórico contaminado: use o 4B (o agente já não reaproveita conversas) |
| Hermes: `MCP server 'casa' failed … 8765` | o servidor MCP só sobe com `HERMES_RELATORIO=true` ou `AGENTE_BACKEND=hermes`; depois rode `docker compose restart hermes` |
| HACS: "does not work on Home Assistant 2026.11 and newer" | use o **Marketplace** nativo (Configurações → Marketplace) |
| Sonoff não confirma pelo Telegram | aumente `CONFIRMACAO_DISPOSITIVO_S` e confira se o interruptor muda no painel do HA |
| LG ThinQ: token inválido ou `NOT_SUPPORTED_COUNTRY` | gere um token novo, conferindo a região da conta, e escolha o mesmo país no HA |
| LG ThinQ: integração adicionada, mas nenhum aparelho aparece | confira se o país escolhido no HA é o da conta e se o ar aparece online no app LG |
| Ar liga, mas chega ⚠️ "não confirmou" | a nuvem da LG demorou: use `CONFIRMACAO_DISPOSITIVO_S=12` ou mais |
| VRAM continua ocupada | `ollama stop <modelo>`; não use `OLLAMA_KEEP_ALIVE` longo |

## 16. Limitações conhecidas

- **Sonoff pela nuvem:** com o HA em Docker (rede bridge), a integração usa a nuvem do eWeLink, porque o modo local depende de multicast e exige `network_mode: host`. Mudanças feitas por **agendamentos do app eWeLink** podem não ser registradas pelo HA, e aí o consumo estimado dos Sonoffs fica errado.
- **Ar-condicionado pela nuvem da LG:** o controle depende da internet e do serviço LG ThinQ.
- **MQTT sem criptografia na rede local:** a porta 1883 exige usuário e senha (com ACL), mas não usa TLS. Numa rede doméstica confiável isso é aceitável; numa rede compartilhada, o ideal seria ativar TLS no Mosquitto (porta 8883) ou restringir a porta 1883 no firewall ao IP do ESP32.
- **Consumo é estimativa:** tempo ligado × potência nominal. Não há medidor de energia.
- **DHT11** tem baixa precisão; serve para demonstração.
- **Modelos pequenos erram:** por isso a segurança não depende deles (trava, confirmação, comandos `/`).
- **Dependência de serviços externos.** A IA roda no PC, mas o projeto depende de internet e de três serviços de terceiros. O que acontece quando cada um falha:

| Se cair… | O que para | O que continua funcionando |
|---|---|---|
| **Telegram** (ou a internet do PC) | não dá para mandar comandos nem receber alertas e confirmações no celular | o painel do HA na rede local (luz do ESP32, sensores, histórico) e as automações (mas os alertas não chegam ao chat) |
| **Nuvem eWeLink** | a lâmpada e a árvore não respondem pelo Telegram nem pelo HA | luz do ESP32, ar-condicionado, sensores e IA; os Sonoffs continuam pelo botão físico |
| **Nuvem LG ThinQ** | o ar-condicionado não responde pelo Telegram nem pelo HA | todo o resto; o ar continua pelo controle remoto |
| **Ollama / IA local** | linguagem natural ("liga a árvore") e o relatório escrito pela IA | comandos `/`, alertas, confirmações e o relatório sem IA (`/relatorio`) |

## 17. Uso de IA no desenvolvimento

Utilizei o Claude, da Anthropic, e o Gemini, do Google, como apoio para discutir a arquitetura, escrever e corrigir o código, redigir esta documentação e gerar as imagens do diagrama e da tabela do relatório. As decisões de projeto foram minhas, e todo o código foi revisado, executado e testado no meu próprio ambiente (ESP32, Home Assistant, Telegram, Sonoff e ar-condicionado LG).