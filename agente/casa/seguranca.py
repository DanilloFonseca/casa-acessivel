"""Segurança: autorização, limite de taxa, confirmações e log de auditoria."""
from __future__ import annotations

import json
import os
import re
import threading
import time
import unicodedata
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable


def normalizar(texto: str) -> str:
    """Minúsculas, sem acentos e sem pontuação (o áudio transcrito costuma vir como 'Sim.')."""
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"[^\w\s]", "", sem_acento).strip().lower()


RESPOSTAS_SIM = {"sim", "s", "confirmo", "confirma", "pode", "pode sim"}
RESPOSTAS_NAO = {"nao", "n", "cancela", "cancelar", "nao quero"}


class Autorizacao:
    def __init__(self, permitidos: set[int]):
        self.permitidos = permitidos

    def autorizado(self, usuario_id: int | None) -> bool:
        return usuario_id is not None and usuario_id in self.permitidos


class LimiteTaxa:
    """Janela deslizante de 60 s por usuário."""

    def __init__(self, max_por_minuto: int):
        self.max = max_por_minuto
        self._hist: dict[int, deque[float]] = defaultdict(deque)
        self._avisado: dict[int, float] = {}

    def permitir(self, usuario_id: int) -> bool:
        agora = time.monotonic()
        fila = self._hist[usuario_id]
        while fila and agora - fila[0] > 60:
            fila.popleft()
        if len(fila) >= self.max:
            return False
        fila.append(agora)
        return True

    def deve_avisar(self, usuario_id: int) -> bool:
        agora = time.monotonic()
        if agora - self._avisado.get(usuario_id, 0) > 60:
            self._avisado[usuario_id] = agora
            return True
        return False


@dataclass
class AcaoPendente:
    descricao: str
    executar: Callable[[], Awaitable[None]]
    expira_em: float
    pedido_id: str


class Confirmacoes:
    """Ações sensíveis ficam pendentes até o usuário responder SIM (resolvido sem LLM)."""

    def __init__(self, validade_s: int):
        self.validade_s = validade_s
        self._pendentes: dict[int, AcaoPendente] = {}

    def registrar(self, chat_id: int, descricao: str, executar: Callable[[], Awaitable[None]], pedido_id: str) -> None:
        self._pendentes[chat_id] = AcaoPendente(descricao, executar, time.monotonic() + self.validade_s, pedido_id)

    def obter(self, chat_id: int) -> AcaoPendente | None:
        acao = self._pendentes.get(chat_id)
        if acao and time.monotonic() > acao.expira_em:
            self._pendentes.pop(chat_id, None)
            return None
        return acao

    def remover(self, chat_id: int) -> None:
        self._pendentes.pop(chat_id, None)


class Auditoria:
    """Log JSONL: quem pediu, o que o agente entendeu e o que foi executado."""

    def __init__(self, caminho: str):
        self.caminho = caminho
        os.makedirs(os.path.dirname(caminho) or ".", exist_ok=True)
        self._lock = threading.Lock()

    def registrar(self, evento: str, /, **dados: Any) -> None:
        registro = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "evento": evento, **dados}
        linha = json.dumps(registro, ensure_ascii=False, default=str)
        with self._lock, open(self.caminho, "a", encoding="utf-8") as f:
            f.write(linha + "\n")
        print(f"[auditoria] {linha}", flush=True)
