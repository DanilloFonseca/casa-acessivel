"""Estado compartilhado: leituras, dispositivos, confirmações do ESP32, temporizadores e alertas."""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass
from typing import Awaitable, Callable

from .config import CORES, DISPOSITIVOS, ROTULOS, artigo, TOPICO_COR_ESTADO, TOPICO_COR_SET, UNIDADES, Config
from .ha_client import HomeAssistant
from .seguranca import Auditoria, Confirmacoes


@dataclass
class Requisicao:
    """Pedido em processamento (tratados um por vez)."""
    pedido_id: str
    chat_id: int
    usuario_id: int
    usuario: str
    texto: str
    origem: str  # texto | audio


Publicar = Callable[[str, str, bool], Awaitable[None]]


def rgb_texto(rgb: tuple[int, int, int]) -> str:
    return ",".join(str(v) for v in rgb)


def nome_da_cor(texto: str | None) -> str:
    for nome, rgb in CORES.items():
        if texto == rgb_texto(rgb):
            return nome
    return texto or "desconhecida"


class Nucleo:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.ha = HomeAssistant(cfg.ha_url, cfg.ha_token)
        self.auditoria = Auditoria(cfg.arquivo_auditoria)
        self.confirmacoes = Confirmacoes(cfg.confirmacao_validade_s)
        self.requisicao_atual: Requisicao | None = None
        self.ferramentas_do_pedido: list[str] = []   # o que o LLM realmente chamou neste pedido
        self.leituras: dict[str, float] = {}
        self.leituras_ts: dict[str, float] = {}
        self.estados: dict[str, str] = {}            # ex.: {"luz": "ON", "cor": "255,0,0"}
        self.desligar_em: dict[str, tuple[float, int | None]] = {}
        self._esperas: dict[str, list[tuple[str, asyncio.Future]]] = defaultdict(list)
        self._publicar: Publicar | None = None
        self.alertas: list[dict] = self._carregar_alertas()

    # ---------------------------------------------------------------- MQTT
    def conectar_publicador(self, publicar: Publicar | None) -> None:
        self._publicar = publicar

    async def publicar(self, topico: str, payload: str, retain: bool = False) -> None:
        if self._publicar is None:
            raise RuntimeError("MQTT desconectado")
        await self._publicar(topico, payload, retain)

    async def enviar(self, chat_id: int, texto: str) -> None:
        await self.publicar("bot/saida", json.dumps({"chat_id": chat_id, "texto": texto}, ensure_ascii=False))

    # ------------------------------------------- confirmação vinda do ESP32
    def atualizar_estado(self, topico: str, payload: str) -> None:
        """Chamado a cada mensagem de estado do ESP32; libera quem estava esperando essa confirmação."""
        if topico == TOPICO_COR_ESTADO:
            self.estados["cor"] = payload
        else:
            for nome, pol in DISPOSITIVOS.items():
                if topico == pol.topico_estado:
                    self.estados[nome] = payload
                    # Tempo máximo vale para QUALQUER origem (Telegram, painel do HA, mudança de cor)
                    if pol.minutos_max and payload == "ON" and nome not in self.desligar_em:
                        self.desligar_em[nome] = (time.time() + pol.minutos_max * 60, None)
                    elif payload == "OFF":
                        self.desligar_em.pop(nome, None)
        pendentes = self._esperas.get(topico, [])
        for esperado, fut in list(pendentes):
            if payload == esperado and not fut.done():
                fut.set_result(True)
                pendentes.remove((esperado, fut))

    async def _publicar_e_confirmar(self, topico_set: str, payload: str, topico_estado: str, esperado: str) -> bool:
        """Publica o comando e espera o ESP32 confirmar no tópico de estado. True = executou de verdade."""
        fut = asyncio.get_running_loop().create_future()
        self._esperas[topico_estado].append((esperado, fut))
        await self.publicar(topico_set, payload)
        try:
            return await asyncio.wait_for(fut, self.cfg.confirmacao_dispositivo_s)
        except asyncio.TimeoutError:
            return False
        finally:
            if (esperado, fut) in self._esperas[topico_estado]:
                self._esperas[topico_estado].remove((esperado, fut))

    async def _avisar(self, chat_id: int | None, confirmado: bool, feito: str, pedido: str) -> None:
        if chat_id is None:
            return
        if confirmado:
            await self.enviar(chat_id, f"✅ Confirmado pelo dispositivo: {feito}.")
        else:
            await self.enviar(chat_id, f"⚠️ Enviei o comando para {pedido}, mas o dispositivo não confirmou em "
                                       f"{self.cfg.confirmacao_dispositivo_s:g} s. Verifique se o aparelho está ligado e conectado.")

    # -------------------------------------------------------- dispositivos
    async def acionar(self, nome: str, ligar: bool, minutos: int | None = None, chat_id: int | None = None,
                      origem: str = "agente", pedido_id: str | None = None) -> bool:
        pol = DISPOSITIVOS[nome]  # KeyError se não estiver na allowlist
        payload = "ON" if ligar else "OFF"
        confirmado = await self._publicar_e_confirmar(pol.topico_set, payload, pol.topico_estado, payload)
        if ligar and pol.minutos_max:
            minutos = minutos or pol.minutos_padrao
            self.desligar_em[nome] = (time.time() + minutos * 60, chat_id)
        else:
            self.desligar_em.pop(nome, None)
            minutos = None
        acao = "ligar" if ligar else "desligar"
        self.auditoria.registrar("execucao", pedido_id=pedido_id, origem=origem, dispositivo=nome, acao=acao,
                                 minutos=minutos, topico=pol.topico_set, confirmado_pelo_dispositivo=confirmado)
        rotulo, g = ROTULOS.get(nome, nome), artigo(nome)   # g = "a" (luz) ou "o" (ar-condicionado)
        extra = f" (desliga sozinh{g} em {minutos} min)" if minutos else ""
        await self._avisar(chat_id, confirmado, f"{rotulo} {'ligad' if ligar else 'desligad'}{g}{extra}",
                           f"{acao} {g} {rotulo}")
        return confirmado

    async def mudar_cor(self, cor: str, chat_id: int | None = None, origem: str = "agente",
                        pedido_id: str | None = None) -> bool:
        rgb = rgb_texto(CORES[cor])  # KeyError se a cor não estiver na allowlist
        confirmado = await self._publicar_e_confirmar(TOPICO_COR_SET, rgb, TOPICO_COR_ESTADO, rgb)
        self.auditoria.registrar("execucao", pedido_id=pedido_id, origem=origem, dispositivo="luz",
                                 acao="mudar_cor", cor=cor, rgb=rgb, topico=TOPICO_COR_SET,
                                 confirmado_pelo_dispositivo=confirmado)
        await self._avisar(chat_id, confirmado, f"luz na cor {cor}", f"mudar a luz para {cor}")
        return confirmado

    async def verificar_temporizadores(self) -> None:
        """Tempo máximo de acionamento: desliga sozinho após minutos_max. Não depende de temperatura."""
        agora = time.time()
        for nome, (instante, chat_id) in list(self.desligar_em.items()):
            if agora < instante:
                continue
            self.desligar_em.pop(nome, None)
            destinos = [chat_id] if chat_id is not None else sorted(self.cfg.chats_alerta)
            minutos = DISPOSITIVOS[nome].minutos_max
            confirmado = await self.acionar(nome, False, origem="temporizador")
            rotulo, g = ROTULOS.get(nome, nome), artigo(nome)
            texto = (f"⏱️ Tempo máximo d{g} {rotulo} ({minutos} min) atingido: desliguei automaticamente. ✅"
                     if confirmado else
                     f"⏱️ Tempo máximo d{g} {rotulo} ({minutos} min) atingido, mas o dispositivo não confirmou "
                     f"o desligamento. Verifique o aparelho.")
            for destino in destinos:
                await self.enviar(destino, texto)

    # -------------------------------------------------- alertas do usuário
    def _carregar_alertas(self) -> list[dict]:
        try:
            with open(self.cfg.arquivo_alertas, encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return []

    def _salvar_alertas(self) -> None:
        os.makedirs(os.path.dirname(self.cfg.arquivo_alertas) or ".", exist_ok=True)
        with open(self.cfg.arquivo_alertas, "w", encoding="utf-8") as f:
            json.dump(self.alertas, f, ensure_ascii=False, indent=2)

    def adicionar_alerta(self, grandeza: str, condicao: str, valor: float, chat_id: int, usuario_id: int) -> dict:
        alerta = {"id": uuid.uuid4().hex[:6], "grandeza": grandeza, "condicao": condicao, "valor": valor,
                  "chat_id": chat_id, "usuario_id": usuario_id}
        self.alertas.append(alerta)
        self._salvar_alertas()
        return alerta

    def remover_alerta(self, alerta_id: str, usuario_id: int) -> bool:
        antes = len(self.alertas)
        self.alertas = [a for a in self.alertas if not (a["id"] == alerta_id and a["usuario_id"] == usuario_id)]
        self._salvar_alertas()
        return len(self.alertas) < antes

    async def registrar_leitura(self, grandeza: str, valor: float) -> None:
        """Guarda a leitura e dispara avisos pedidos pelo usuário. Só AVISA: nunca liga nem desliga nada."""
        self.leituras[grandeza] = valor
        self.leituras_ts[grandeza] = time.time()
        disparados = [a for a in self.alertas if a["grandeza"] == grandeza and (
            (a["condicao"] == "acima" and valor > a["valor"]) or (a["condicao"] == "abaixo" and valor < a["valor"]))]
        for a in disparados:
            simbolo = ">" if a["condicao"] == "acima" else "<"
            u = UNIDADES[grandeza]
            await self.enviar(a["chat_id"], f"🔔 Aviso: a {grandeza} da sala está em {valor:.1f} {u} "
                                            f"({simbolo} {a['valor']:g} {u}).")
            self.auditoria.registrar("alerta_usuario_disparado", alerta=a, valor=valor)
        if disparados:
            ids = {a["id"] for a in disparados}
            self.alertas = [a for a in self.alertas if a["id"] not in ids]
            self._salvar_alertas()