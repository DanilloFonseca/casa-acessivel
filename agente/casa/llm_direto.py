"""Backend 'direto': function calling próprio contra o Ollama (sem o Hermes Agent)."""
from __future__ import annotations

import json
import re

import httpx

from .config import Config
from .ferramentas import SCHEMAS, Ferramentas
from .nucleo import Requisicao
from .prompt import SISTEMA

MAX_ITERACOES = 6
PENSAMENTO = re.compile(r"<think>.*?</think>", re.DOTALL)  # modelos com raciocínio (ex.: qwen3)


class BackendDireto:
    nome = "direto"

    def __init__(self, cfg: Config, ferramentas: Ferramentas):
        self.cfg = cfg
        self.ferramentas = ferramentas
        self._http = httpx.AsyncClient(base_url=cfg.direto_url, timeout=cfg.llm_timeout_s,
                                       headers={"Authorization": f"Bearer {cfg.direto_key}"})

    async def disponivel(self) -> bool:
        try:
            return (await self._http.get("/models", timeout=5)).status_code == 200
        except httpx.HTTPError:
            return False

    async def responder(self, req: Requisicao) -> tuple[str, list[dict]]:
        # Sem histórico: cada pedido é independente. Modelos pequenos tendem a copiar respostas antigas
        # ("Luz ligada.") em vez de chamar a ferramenta.
        msgs = [{"role": "system", "content": SISTEMA}, {"role": "user", "content": req.texto}]
        chamadas: list[dict] = []
        for _ in range(MAX_ITERACOES):
            r = await self._http.post("/chat/completions", json={
                "model": self.cfg.direto_modelo, "messages": msgs, "tools": SCHEMAS,
                "tool_choice": "auto", "temperature": 0.2})
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                resposta = PENSAMENTO.sub("", msg.get("content") or "").strip() or "(sem resposta do modelo)"
                return resposta, chamadas
            msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": tool_calls})
            for tc in tool_calls:
                nome = tc["function"]["name"]
                args = tc["function"].get("arguments") or "{}"
                try:
                    args = json.loads(args) if isinstance(args, str) else args
                except json.JSONDecodeError:
                    args = {}
                resultado = await self.ferramentas.executar(nome, args)
                chamadas.append({"ferramenta": nome, "argumentos": args})
                msgs.append({"role": "tool", "tool_call_id": tc.get("id", nome),
                             "content": json.dumps(resultado, ensure_ascii=False)})
        return "Não consegui concluir. Pode repetir de outro jeito?", chamadas