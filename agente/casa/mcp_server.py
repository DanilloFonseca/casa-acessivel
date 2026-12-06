"""Servidor MCP 'casa' (Streamable HTTP) para o Hermes Agent, com token Bearer.
O Hermes só recebe as ferramentas listadas em tools.include do hermes/data/config.yaml (hoje: só leitura)."""
from __future__ import annotations

import hmac
from typing import Literal

import uvicorn
from mcp.server.fastmcp import FastMCP

from .config import Config
from .ferramentas import Ferramentas


def criar_app(cfg: Config, f: Ferramentas):
    mcp = FastMCP("casa", host=cfg.mcp_host, port=cfg.mcp_porta,
                  instructions="Ferramentas da Casa Acessível. Nunca invente leituras.")

    @mcp.tool()
    async def ler_sensor() -> dict:
        """Lê a temperatura e a umidade atuais da sala."""
        return await f.executar("ler_sensor", {})

    @mcp.tool()
    async def consultar_historico(grandeza: Literal["temperatura", "umidade"], horas: float = 3) -> dict:
        """Estatísticas nas últimas N horas (0.25 a 168): média, mínimo/máximo com horário, tendência, % acima de 30 °C."""
        return await f.executar("consultar_historico", {"grandeza": grandeza, "horas": horas})

    @mcp.tool()
    async def consultar_uso(horas: float = 24) -> dict:
        """Tempo ligado, acionamentos e consumo de energia ESTIMADO de cada aparelho nas últimas N horas."""
        return await f.executar("consultar_uso", {"horas": horas})

    @mcp.tool()
    async def controlar_dispositivo(nome: Literal["luz", "lampada", "arvore", "ar"],
                                    acao: Literal["ligar", "desligar"]) -> dict:
        """Liga/desliga luz, lampada, arvore ou ar SOMENTE quando o usuário pede. Desligar por áudio exige SIM."""
        return await f.executar("controlar_dispositivo", {"nome": nome, "acao": acao})

    @mcp.tool()
    async def relatorio_do_dia() -> dict:
        """Relatório das últimas 24 h numa chamada só: temperatura e umidade (média, mínimo e máximo com horário,
        tendência), leitura atual e tempo ligado/consumo ESTIMADO de cada aparelho. Sem argumentos."""
        return await f.executar("relatorio_do_dia", {})

    @mcp.tool()
    async def mudar_cor_luz(cor: Literal["branco", "vermelho", "verde", "azul", "amarelo",
                                         "laranja", "roxo", "rosa", "ciano"]) -> dict:
        """Muda a cor da luz da sala (e a acende) quando o usuário pede."""
        return await f.executar("mudar_cor_luz", {"cor": cor})

    @mcp.tool()
    async def criar_alerta(grandeza: Literal["temperatura", "umidade"],
                           condicao: Literal["acima", "abaixo"], valor: float) -> dict:
        """Avisa o usuário uma única vez quando a condição ocorrer. Só avisa: não liga nem desliga nada."""
        return await f.executar("criar_alerta", {"grandeza": grandeza, "condicao": condicao, "valor": valor})

    @mcp.tool()
    async def listar_dispositivos() -> dict:
        """Mostra quais aparelhos estão ligados (luz, lâmpada, árvore, ar-condicionado) e a cor da luz."""
        return await f.executar("listar_dispositivos", {})

    app = mcp.streamable_http_app()
    esperado = f"Bearer {cfg.mcp_token}".encode()

    async def app_com_token(scope, receive, send):
        if scope["type"] == "http":
            auth = dict(scope.get("headers") or []).get(b"authorization", b"")
            if not hmac.compare_digest(auth, esperado):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"text/plain")]})
                await send({"type": "http.response.body", "body": b"unauthorized"})
                return
        await app(scope, receive, send)

    return app_com_token


async def servir(cfg: Config, f: Ferramentas) -> None:
    config = uvicorn.Config(criar_app(cfg, f), host=cfg.mcp_host, port=cfg.mcp_porta,
                            log_level="warning", lifespan="on")
    await uvicorn.Server(config).serve()