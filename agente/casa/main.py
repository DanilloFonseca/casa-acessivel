"""Orquestrador: MQTT <-> segurança <-> (Hermes | modo direto | comandos diretos) <-> ferramentas.

O agente nunca aciona aparelhos por conta própria: só executa pedidos diretos do usuário."""
from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import time
import uuid

import aiomqtt

from . import mcp_server
from .config import DISPOSITIVOS, TOPICO_COR_ESTADO, Config
from .fallback import Fallback
from .ferramentas import Ferramentas
from .llm_direto import BackendDireto
from .llm_hermes import PROMPT_RELATORIO, BackendHermes
from .nucleo import Nucleo, Requisicao
from .seguranca import RESPOSTAS_NAO, RESPOSTAS_SIM, Autorizacao, LimiteTaxa, normalizar


FERRAMENTAS_ACAO = {"controlar_dispositivo", "mudar_cor_luz"}
FERRAMENTAS_DADOS = {"ler_sensor", "consultar_historico", "consultar_uso", "listar_dispositivos", "relatorio_do_dia"}
# Ferramentas que informam se algo ficou ligado: permitem falar "ficou ligada 30 min" sem acionar nada
FERRAMENTAS_ESTADO = {"consultar_uso", "listar_dispositivos", "relatorio_do_dia"}
# Frases que afirmam que algo foi executado (texto já normalizado: minúsculo, sem acento)
AFIRMA_ACAO = re.compile(r"\b(ligad[oa]s?|desligad[oa]s?|acesa|acendi|apagad[oa]|apaguei|liguei|desliguei|"
                         r"mudei|mudada|mudou|alterei)\b")
# Números de temperatura/umidade/consumo
AFIRMA_DADO = re.compile(r"\d+([.,]\d+)?\s*(°|graus|%|wh|kwh)")


def resposta_sem_lastro(resposta: str, ferramentas: list[str]) -> str | None:
    """Retorna o motivo se o LLM afirmou uma ação ou um dado sem ter chamado a ferramenta correspondente."""
    texto = normalizar(resposta)
    if AFIRMA_ACAO.search(texto) and not (FERRAMENTAS_ACAO | FERRAMENTAS_ESTADO) & set(ferramentas):
        return "afirmou_acao_sem_executar"
    if AFIRMA_DADO.search(resposta.lower()) and not FERRAMENTAS_DADOS & set(ferramentas):
        return "citou_dado_sem_consultar"
    return None


class Agente:
    def __init__(self) -> None:
        self.cfg = Config()
        self.n = Nucleo(self.cfg)
        self.ferramentas = Ferramentas(self.n)
        self.backend = (BackendHermes(self.cfg) if self.cfg.backend == "hermes"
                        else BackendDireto(self.cfg, self.ferramentas))
        # Hermes "especialista em relatórios": recebe só os pedidos de relatório
        self.relatorio = BackendHermes(self.cfg, PROMPT_RELATORIO) if self.cfg.hermes_relatorio else None
        self.autorizacao = Autorizacao(self.cfg.usuarios_permitidos)
        self.limite = LimiteTaxa(self.cfg.limite_msgs_minuto)
        self.fallback = Fallback(self.n, self.ferramentas)
        self.fila: asyncio.Queue[dict] = asyncio.Queue()
        self.lock = asyncio.Lock()  # um pedido por vez

    # --------------------------------------------------------------- MQTT
    async def loop_mqtt(self) -> None:
        will = aiomqtt.Will("casa/agente/disponivel", "offline", qos=1, retain=True)
        while True:
            try:
                async with aiomqtt.Client(self.cfg.mqtt_host, self.cfg.mqtt_porta, username=self.cfg.mqtt_usuario,
                                          password=self.cfg.mqtt_senha, identifier="casa-agente", will=will) as cli:
                    async def publicar(topico: str, payload: str, retain: bool = False) -> None:
                        await cli.publish(topico, payload, qos=1, retain=retain)

                    self.n.conectar_publicador(publicar)
                    await cli.publish("casa/agente/disponivel", "online", qos=1, retain=True)
                    await cli.publish("casa/agente/backend", self.backend.nome, qos=1, retain=True)
                    topicos_estado = [p.topico_estado for p in DISPOSITIVOS.values()] + [TOPICO_COR_ESTADO]
                    for t in ("bot/entrada", "casa/sala/estado", *topicos_estado):
                        await cli.subscribe(t, qos=1)
                    print(f"[mqtt] conectado em {self.cfg.mqtt_host}:{self.cfg.mqtt_porta}", flush=True)
                    async for msg in cli.messages:
                        try:
                            await self.tratar_mqtt(str(msg.topic), msg.payload)
                        except aiomqtt.MqttError:
                            raise
                        except Exception as e:  # noqa: BLE001 - uma mensagem ruim não derruba o agente
                            print(f"[mqtt] erro em {msg.topic}: {type(e).__name__}: {e}", flush=True)
            except aiomqtt.MqttError as e:
                self.n.conectar_publicador(None)
                print(f"[mqtt] desconectado ({e}); nova tentativa em 5 s", flush=True)
                await asyncio.sleep(5)

    async def tratar_mqtt(self, topico: str, payload) -> None:
        texto = bytes(payload).decode(errors="replace")
        if topico == "bot/entrada":
            await self.fila.put(json.loads(texto))
        elif topico == TOPICO_COR_ESTADO or topico in {p.topico_estado for p in DISPOSITIVOS.values()}:
            self.n.atualizar_estado(topico, texto.strip())   # confirmação vinda do ESP32
        elif topico == "casa/sala/estado":
            dados = json.loads(texto)
            for grandeza in ("temperatura", "umidade"):
                if isinstance(dados.get(grandeza), (int, float)):
                    await self.n.registrar_leitura(grandeza, float(dados[grandeza]))

    # ------------------------------------------------------------ pedidos
    async def processar_fila(self) -> None:
        while True:
            msg = await self.fila.get()
            async with self.lock:
                try:
                    await self.processar(msg)
                except Exception as e:  # noqa: BLE001
                    print(f"[agente] erro: {type(e).__name__}: {e}", flush=True)
                finally:
                    self.n.requisicao_atual = None

    async def processar(self, msg: dict) -> None:
        usuario_id, chat_id = msg.get("usuario_id"), msg.get("chat_id")
        texto = (msg.get("texto") or "").strip()
        pedido_id = msg.get("id") or uuid.uuid4().hex[:8]

        # 1) usuários autorizados (o bridge também filtra)
        if not self.autorizacao.autorizado(usuario_id):
            self.n.auditoria.registrar("negado", pedido_id=pedido_id, usuario_id=usuario_id, texto=texto)
            return
        if not texto or chat_id is None:
            return
        # 2) limite de mensagens por minuto
        if not self.limite.permitir(usuario_id):
            self.n.auditoria.registrar("limite_excedido", pedido_id=pedido_id, usuario_id=usuario_id)
            if self.limite.deve_avisar(usuario_id):
                await self.n.enviar(chat_id, f"⏳ Muitas mensagens. Aguarde um minuto "
                                             f"(máx. {self.cfg.limite_msgs_minuto}/min).")
            return

        req = Requisicao(pedido_id, chat_id, usuario_id, msg.get("usuario", ""), texto, msg.get("origem", "texto"))
        self.n.requisicao_atual = req
        self.n.ferramentas_do_pedido = []
        self.n.auditoria.registrar("pedido", pedido_id=pedido_id, usuario_id=usuario_id, usuario=req.usuario,
                                   chat_id=chat_id, origem=req.origem, texto=texto)

        # 3) confirmação pendente: resolvida sem LLM (aceita "sim" por texto ou áudio)
        pendente = self.n.confirmacoes.obter(chat_id)
        if pendente:
            resposta = normalizar(texto)
            self.n.confirmacoes.remover(chat_id)
            if resposta in RESPOSTAS_SIM:
                self.n.auditoria.registrar("confirmado", pedido_id=pendente.pedido_id, acao=pendente.descricao)
                await self.n.enviar(chat_id, f"👍 Ok, vou {pendente.descricao}.")
                await pendente.executar()   # cada aparelho envia a própria confirmação
                return
            self.n.auditoria.registrar("confirmacao_cancelada", pedido_id=pendente.pedido_id, resposta=texto)
            await self.n.enviar(chat_id, f"❌ Cancelado: {pendente.descricao}.")
            if resposta in RESPOSTAS_NAO:
                return

        # 4) comandos diretos (fallback)
        if texto.startswith("/"):
            await self.fallback.processar(req)
            return

        # 5) linguagem natural -> LLM. Pedido de "relatório" vai para o Hermes (só leitura).
        backend = self.backend
        if self.relatorio and "relatorio" in normalizar(texto):
            if not await self.relatorio.disponivel():   # Hermes fora: relatório montado sem IA
                self.n.auditoria.registrar("llm_indisponivel", pedido_id=pedido_id, backend="hermes-relatorio")
                await self.fallback.processar(dataclasses.replace(req, texto="/relatorio"))
                return
            backend = self.relatorio
            await self.n.enviar(chat_id, "📊 Preparando o relatório do dia...")
        if not await backend.disponivel():
            self.n.auditoria.registrar("llm_indisponivel", pedido_id=pedido_id, backend=backend.nome)
            await self.n.enviar(chat_id, "🧠 O assistente de IA está indisponível agora.\n"
                                         "Use /luz on, /cor azul ou /ajuda. Os alertas continuam funcionando.")
            return
        inicio = time.monotonic()
        try:
            resposta, chamadas = await asyncio.wait_for(backend.responder(req), self.cfg.llm_timeout_s)
        except Exception as e:  # noqa: BLE001
            self.n.auditoria.registrar("llm_erro", pedido_id=pedido_id, erro=f"{type(e).__name__}: {e}")
            await self.n.enviar(chat_id, "⚠️ O assistente falhou ao responder. Use /ajuda para comandos rápidos.")
            return
        ferramentas = list(self.n.ferramentas_do_pedido)
        self.n.auditoria.registrar("resposta_llm", pedido_id=pedido_id, backend=backend.nome,
                                   interpretacao=chamadas, ferramentas_chamadas=ferramentas, resposta=resposta,
                                   duracao_s=round(time.monotonic() - inicio, 1))
        motivo = resposta_sem_lastro(resposta, ferramentas)
        if motivo:  # trava: não repassa resposta inventada pelo modelo
            self.n.auditoria.registrar("resposta_bloqueada", pedido_id=pedido_id, motivo=motivo, resposta=resposta)
            await self.n.enviar(chat_id, "⚠️ O assistente respondeu sem executar ou consultar nada de verdade, "
                                         "então descartei a resposta. Tente de novo, ou use /luz on, /cor azul, /status.")
            return
        await self.n.enviar(chat_id, resposta)

    async def temporizadores(self) -> None:
        while True:
            await asyncio.sleep(5)
            try:
                await self.n.verificar_temporizadores()
            except Exception as e:  # noqa: BLE001
                print(f"[temporizador] {type(e).__name__}: {e}", flush=True)

    async def rodar(self) -> None:
        print(f"[agente] backend={self.backend.nome} usuarios={sorted(self.cfg.usuarios_permitidos)}", flush=True)
        async with asyncio.TaskGroup() as tg:
            tg.create_task(self.loop_mqtt())
            tg.create_task(self.processar_fila())
            tg.create_task(self.temporizadores())
            if self.cfg.backend == "hermes" or self.cfg.hermes_relatorio:   # servidor MCP para o Hermes
                tg.create_task(mcp_server.servir(self.cfg, self.ferramentas))


def main() -> None:
    asyncio.run(Agente().rodar())


if __name__ == "__main__":
    main()