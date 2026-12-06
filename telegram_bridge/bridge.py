"""Bridge Telegram <-> MQTT (integração própria, sem a integração telegram_bot do Home Assistant).

Bot API por HTTP:
  * getUpdates (long polling) -> texto ou áudio transcrito (faster-whisper, CPU) -> bot/entrada
  * bot/saida                 -> sendMessage
  * casa/alertas              -> envia para os chats de alerta
Não contém lógica de decisão: autoriza remetentes, transcreve e repassa.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
from datetime import datetime, timezone

import aiomqtt
import httpx

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
API = f"https://api.telegram.org/bot{TOKEN}"
ARQUIVOS = f"https://api.telegram.org/file/bot{TOKEN}"
MQTT_HOST = os.getenv("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_USER = os.getenv("MQTT_BRIDGE_USER", "bridge")
MQTT_PASS = os.environ["MQTT_BRIDGE_PASS"]
WHISPER_MODELO = os.getenv("WHISPER_MODELO", "small")
MAX_AUDIO_S = int(os.getenv("MAX_AUDIO_S", "60"))
LIMITE_TEXTO = 4096


def _ids(nome: str) -> set[int]:
    return {int(x) for x in os.getenv(nome, "").replace(";", ",").split(",") if x.strip()}


PERMITIDOS = _ids("TELEGRAM_USUARIOS_PERMITIDOS")
CHATS_ALERTA = _ids("TELEGRAM_CHATS_ALERTA") or PERMITIDOS
_whisper = None


def log(msg: str) -> None:
    print(f"[bridge] {msg}", flush=True)


def transcrever(audio: bytes) -> str:
    """Transcrição local em português na CPU (roda numa thread para não travar o loop)."""
    global _whisper
    if _whisper is None:
        from faster_whisper import WhisperModel
        log(f"carregando Whisper '{WHISPER_MODELO}' (na primeira vez o modelo é baixado)")
        _whisper = WhisperModel(WHISPER_MODELO, device="cpu", compute_type="int8")
    segmentos, _info = _whisper.transcribe(io.BytesIO(audio), language="pt", vad_filter=True)
    return " ".join(s.text.strip() for s in segmentos).strip()


class Telegram:
    def __init__(self) -> None:
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(70, connect=10))

    async def chamar(self, metodo: str, **kwargs) -> dict:
        r = await self.http.post(f"{API}/{metodo}", **kwargs)
        dados = r.json()
        if not dados.get("ok"):
            # nunca logar a URL: ela contém o token
            raise RuntimeError(f"{metodo}: {dados.get('error_code')} {dados.get('description')}")
        return dados["result"]

    async def enviar_texto(self, chat_id: int, texto: str) -> None:
        for i in range(0, max(len(texto), 1), LIMITE_TEXTO):
            await self.chamar("sendMessage", json={"chat_id": chat_id, "text": texto[i:i + LIMITE_TEXTO]})

    async def baixar(self, file_id: str) -> bytes:
        info = await self.chamar("getFile", json={"file_id": file_id})
        r = await self.http.get(f"{ARQUIVOS}/{info['file_path']}")
        r.raise_for_status()
        return r.content


async def extrair_texto(tg: Telegram, msg: dict) -> tuple[str | None, str]:
    """Retorna (texto, origem). Áudio é transcrito e o texto entendido é mostrado ao usuário."""
    if msg.get("text"):
        return msg["text"], "texto"
    audio = msg.get("voice") or msg.get("audio")
    if not audio:
        return None, ""
    chat_id = msg["chat"]["id"]
    if audio.get("duration", 0) > MAX_AUDIO_S:
        await tg.enviar_texto(chat_id, f"⏱️ Áudio muito longo. Envie até {MAX_AUDIO_S} segundos.")
        return None, ""
    try:
        dados = await tg.baixar(audio["file_id"])
        texto = await asyncio.to_thread(transcrever, dados)
    except Exception as e:  # noqa: BLE001
        log(f"falha no áudio: {type(e).__name__}: {str(e).replace(TOKEN, '***')}")
        await tg.enviar_texto(chat_id, "😕 Não consegui processar o áudio. Pode tentar de novo?")
        return None, ""
    if not texto:
        await tg.enviar_texto(chat_id, "🎤 Não entendi o áudio. Pode repetir mais devagar?")
        return None, ""
    await tg.enviar_texto(chat_id, f"🎤 Entendi: “{texto}”")
    return texto, "audio"


async def polling(tg: Telegram, cli: aiomqtt.Client) -> None:
    await tg.chamar("deleteWebhook", json={"drop_pending_updates": False})
    eu = await tg.chamar("getMe")
    log(f"conectado como @{eu.get('username')}; usuários permitidos: {sorted(PERMITIDOS)}")
    offset = None
    while True:
        try:
            updates = await tg.chamar("getUpdates", json={"timeout": 50, "offset": offset,
                                                           "allowed_updates": ["message"]})
        except (httpx.HTTPError, RuntimeError, ValueError) as e:
            log(f"getUpdates falhou: {type(e).__name__}; nova tentativa em 5 s")
            await asyncio.sleep(5)
            continue
        for up in updates:
            offset = up["update_id"] + 1
            msg = up.get("message") or {}
            remetente = msg.get("from") or {}
            usuario_id = remetente.get("id")
            if usuario_id not in PERMITIDOS:
                log(f"ignorado: usuário não autorizado {usuario_id}")
                continue
            texto, origem = await extrair_texto(tg, msg)
            if not texto:
                continue
            payload = {
                "id": f"tg-{up['update_id']}",
                "canal": "telegram",
                "origem": origem,
                "chat_id": msg["chat"]["id"],
                "usuario_id": usuario_id,
                "usuario": remetente.get("username") or remetente.get("first_name", ""),
                "texto": texto,
                "ts": datetime.fromtimestamp(msg.get("date", 0), timezone.utc).isoformat(),
            }
            await cli.publish("bot/entrada", json.dumps(payload, ensure_ascii=False), qos=1)


async def saida(tg: Telegram, cli: aiomqtt.Client) -> None:
    async for m in cli.messages:
        try:
            dados = json.loads(m.payload)
        except (json.JSONDecodeError, TypeError):
            continue
        topico = str(m.topic)
        if topico == "bot/saida":
            destinos = [dados.get("chat_id")]
        elif topico == "casa/alertas":
            destinos = sorted(CHATS_ALERTA)
        else:
            continue
        for chat_id in destinos:
            if chat_id not in PERMITIDOS and chat_id not in CHATS_ALERTA:
                log(f"bloqueado envio para chat não autorizado {chat_id}")
                continue
            try:
                await tg.enviar_texto(chat_id, dados.get("texto", ""))
            except (httpx.HTTPError, RuntimeError, ValueError) as e:
                log(f"falha ao enviar para {chat_id}: {type(e).__name__}: {e}")


async def main() -> None:
    tg = Telegram()
    will = aiomqtt.Will("casa/bridge/disponivel", "offline", qos=1, retain=True)
    while True:
        try:
            async with aiomqtt.Client(MQTT_HOST, MQTT_PORT, username=MQTT_USER, password=MQTT_PASS,
                                      identifier="casa-telegram-bridge", will=will) as cli:
                await cli.publish("casa/bridge/disponivel", "online", qos=1, retain=True)
                await cli.subscribe("bot/saida", qos=1)
                await cli.subscribe("casa/alertas", qos=1)
                async with asyncio.TaskGroup() as grupo:
                    grupo.create_task(polling(tg, cli))
                    grupo.create_task(saida(tg, cli))
        except* aiomqtt.MqttError as e:
            log(f"MQTT desconectado ({e.exceptions[0]}); nova tentativa em 5 s")
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
