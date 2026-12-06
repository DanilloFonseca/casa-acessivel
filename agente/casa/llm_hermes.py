"""Backend Hermes Agent (Nous Research) via API Server. As ferramentas chegam pelo nosso MCP."""
from __future__ import annotations

import json
import httpx

from .config import Config
from .nucleo import Requisicao
from .prompt import SISTEMA

# Toolsets nativos do Hermes que não podem estar ativos na plataforma do API Server
TOOLSETS_PROIBIDOS = {"terminal", "file", "web", "browser", "code_execution", "homeassistant", "delegation"}

# Prompt do Hermes como "especialista em relatórios": só lê dados, nunca aciona nada.
PROMPT_RELATORIO = """Você gera o relatório diário da Casa Acessível para uma pessoa idosa ou com deficiência.
1. Chame a ferramenta relatorio_do_dia (sem argumentos) e use SOMENTE os números que ela devolver.
2. Escreva em português do Brasil, com frases curtas e simples, em no máximo 8 linhas:
   temperatura (média, mínima e máxima com horário, tendência), umidade (média, mínima e máxima),
   quanto tempo cada aparelho ficou ligado e o consumo de energia ESTIMADO.
3. Se a temperatura passou de 30 °C, sugira beber água e ventilar o ambiente.
4. Você não liga nem desliga nada. Se pedirem, diga para usar /luz, /lampada ou /arvore.
5. Se algum dado vier com erro ou sem amostras, diga que não há dados daquela parte.
"""


class BackendHermes:
    nome = "hermes"

    def __init__(self, cfg: Config, instrucoes: str = SISTEMA):
        self.cfg = cfg
        self.instrucoes = instrucoes
        self._http = httpx.AsyncClient(base_url=cfg.hermes_url, timeout=cfg.llm_timeout_s,
                                       headers={"Authorization": f"Bearer {cfg.hermes_key}"})
        self._toolsets_ok = not cfg.hermes_verificar_toolsets

    async def disponivel(self) -> bool:
        try:
            r = await self._http.get("/health", timeout=5)
            if r.status_code != 200:
                return False
            if not self._toolsets_ok:
                self._toolsets_ok = await self._verificar_toolsets()
            return self._toolsets_ok
        except httpx.HTTPError:
            return False

    async def _verificar_toolsets(self) -> bool:
        """Falha fechada: se o Hermes expõe ferramentas perigosas, o LLM não é usado."""
        r = await self._http.get("/v1/toolsets", timeout=10)
        r.raise_for_status()
        dados = r.json()
        # Só contam os toolsets HABILITADOS (a lista também traz os desligados)
        ativos = {t.get("name") for t in dados.get("data", []) if isinstance(t, dict) and t.get("enabled")}
        print(f"[hermes] toolsets ativos na plataforma {dados.get('platform')}: {sorted(ativos)}", flush=True)
        proibidos = ativos & TOOLSETS_PROIBIDOS
        if proibidos:
            print(f"[hermes] BLOQUEADO: toolsets perigosos ativos {sorted(proibidos)}. Ajuste platform_toolsets "
                  "no hermes/data/config.yaml. Operando em modo fallback.", flush=True)
            return False
        return True

    async def responder(self, req: Requisicao) -> tuple[str, list[dict]]:
        # Sem "conversation": cada pedido é uma sessão nova (modelos pequenos copiam respostas antigas).
        corpo = {"model": self.cfg.hermes_modelo, "instructions": self.instrucoes, "input": req.texto}
        r = await self._http.post("/v1/responses", json=corpo)
        r.raise_for_status()
        return _texto(r.json()), []  # as ferramentas são auditadas no servidor MCP


def _texto(dados: dict) -> str:
    if isinstance(dados.get("output_text"), str) and dados["output_text"].strip():
        return dados["output_text"].strip()
    partes = [c["text"] for item in dados.get("output", []) if item.get("type") == "message"
              for c in item.get("content", []) if c.get("type") in ("output_text", "text") and c.get("text")]
    return "\n".join(partes).strip() or "(sem resposta do assistente)"