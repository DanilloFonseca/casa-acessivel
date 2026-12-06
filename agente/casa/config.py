"""Configuração do agente, lida do .env."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo


def _env(nome: str, padrao: str | None = None, obrigatorio: bool = False) -> str:
    valor = os.getenv(nome, padrao)
    if obrigatorio and not valor:
        raise RuntimeError(f"Variável de ambiente obrigatória ausente: {nome}")
    return valor or ""


def _ids(nome: str) -> set[int]:
    return {int(x) for x in _env(nome, "").replace(";", ",").split(",") if x.strip()}


@dataclass(frozen=True)
class Politica:
    topico_set: str
    topico_estado: str          # onde o ESP32 confirma que executou
    minutos_padrao: int | None  # None = sem desligamento automático
    minutos_max: int | None


# Tempo máximo de acionamento da luz (minutos). 0 = desativado.
LUZ_MINUTOS_MAX = int(_env("LUZ_MINUTOS_MAX", "60")) or None

# Allowlist: o agente só publica nestes tópicos fixos, nunca monta tópico a partir do texto.
DISPOSITIVOS: dict[str, Politica] = {
    "luz": Politica("casa/luz/set", "casa/luz/estado", LUZ_MINUTOS_MAX, LUZ_MINUTOS_MAX),
    # Sonoff BASICR4 (eWeLink) via Home Assistant: automações do HA fazem a ponte MQTT <-> interruptor
    "lampada": Politica("casa/lampada/set", "casa/lampada/estado", None, None),
    "arvore": Politica("casa/arvore/set", "casa/arvore/estado", None, None),
    # Ar-condicionado LG (integração LG ThinQ) via Home Assistant, mesma ponte MQTT dos Sonoffs
    "ar": Politica("casa/ar/set", "casa/ar/estado", None, None),
}
# Como cada aparelho aparece nas mensagens
ROTULOS = {"luz": "luz", "lampada": "lâmpada", "arvore": "árvore de Natal", "ar": "ar-condicionado"}
# Artigo de cada aparelho ("a luz", "o ar-condicionado"); o padrão é feminino
GENERO = {"ar": "o"}


def artigo(nome: str) -> str:
    return GENERO.get(nome, "a")


TOPICO_COR_SET = "casa/luz/rgb/set"
TOPICO_COR_ESTADO = "casa/luz/rgb/estado"

# Cores aceitas para a luz (LED RGB da placa). Só estes nomes: o LLM não escolhe valores livres.
CORES: dict[str, tuple[int, int, int]] = {
    "branco": (255, 255, 255),
    "vermelho": (255, 0, 0),
    "verde": (0, 255, 0),
    "azul": (0, 0, 255),
    "amarelo": (255, 200, 0),
    "laranja": (255, 100, 0),
    "roxo": (150, 0, 255),
    "rosa": (255, 60, 150),
    "ciano": (0, 255, 255),
}

ENTIDADES = {"temperatura": "sensor.casa_sala_temperatura", "umidade": "sensor.casa_sala_umidade"}
ENTIDADES_DISPOSITIVOS = {
    "luz": "light.casa_luz_sala",
    "lampada": "switch.luz_sala_sonoff_1002be666c_1",
    "arvore": "switch.arvore_de_natal_sonoff_1002be1946_1",
    "ar": "climate.quarto_ar_condicionado",
}
UNIDADES = {"temperatura": "°C", "umidade": "%"}
FAIXAS_ALERTA = {"temperatura": (0.0, 50.0), "umidade": (0.0, 100.0)}


@dataclass(frozen=True)
class Config:
    mqtt_host: str = field(default_factory=lambda: _env("MQTT_HOST", "localhost"))
    mqtt_porta: int = field(default_factory=lambda: int(_env("MQTT_PORT", "1883")))
    mqtt_usuario: str = field(default_factory=lambda: _env("MQTT_AGENTE_USER", "agente"))
    mqtt_senha: str = field(default_factory=lambda: _env("MQTT_AGENTE_PASS", obrigatorio=True))

    ha_url: str = field(default_factory=lambda: _env("HA_URL", "http://localhost:8123").rstrip("/"))
    ha_token: str = field(default_factory=lambda: _env("HA_TOKEN", obrigatorio=True))

    usuarios_permitidos: set[int] = field(default_factory=lambda: _ids("TELEGRAM_USUARIOS_PERMITIDOS"))
    chats_alerta: set[int] = field(default_factory=lambda: _ids("TELEGRAM_CHATS_ALERTA") or _ids("TELEGRAM_USUARIOS_PERMITIDOS"))
    limite_msgs_minuto: int = field(default_factory=lambda: int(_env("LIMITE_MSGS_MINUTO", "6")))
    confirmacao_validade_s: int = field(default_factory=lambda: int(_env("CONFIRMACAO_VALIDADE_S", "60")))
    max_alertas_por_usuario: int = field(default_factory=lambda: int(_env("MAX_ALERTAS_POR_USUARIO", "10")))
    arquivo_auditoria: str = field(default_factory=lambda: _env("ARQUIVO_AUDITORIA", "/data/auditoria.jsonl"))
    arquivo_alertas: str = field(default_factory=lambda: _env("ARQUIVO_ALERTAS", "/data/alertas.json"))

    backend: str = field(default_factory=lambda: _env("AGENTE_BACKEND", "direto").lower())
    llm_timeout_s: float = field(default_factory=lambda: float(_env("LLM_TIMEOUT_S", "180")))
    hermes_url: str = field(default_factory=lambda: _env("HERMES_URL", "http://127.0.0.1:8642").rstrip("/"))
    hermes_key: str = field(default_factory=lambda: _env("HERMES_API_KEY", ""))
    hermes_modelo: str = field(default_factory=lambda: _env("HERMES_MODELO", "hermes-agent"))
    # Hermes só para o relatório do dia (o resto continua no backend principal)
    hermes_relatorio: bool = field(default_factory=lambda: _env("HERMES_RELATORIO", "false").lower() == "true")
    hermes_verificar_toolsets: bool = field(default_factory=lambda: _env("HERMES_VERIFICAR_TOOLSETS", "true").lower() == "true")
    direto_url: str = field(default_factory=lambda: _env("LLM_BASE_URL", "http://127.0.0.1:11434/v1").rstrip("/"))
    direto_key: str = field(default_factory=lambda: _env("LLM_API_KEY", "no-key"))
    direto_modelo: str = field(default_factory=lambda: _env("LLM_MODELO", "casa-direto"))

    mcp_host: str = field(default_factory=lambda: _env("MCP_HOST", "127.0.0.1"))
    mcp_porta: int = field(default_factory=lambda: int(_env("MCP_PORT", "8765")))
    mcp_token: str = field(default_factory=lambda: _env("MCP_TOKEN", obrigatorio=True))

    # Confirmação do dispositivo e métricas
    confirmacao_dispositivo_s: float = field(default_factory=lambda: float(_env("CONFIRMACAO_DISPOSITIVO_S", "5")))
    potencia_w: dict = field(default_factory=lambda: {
        "luz": float(_env("POTENCIA_LUZ_W", "9")),
        "lampada": float(_env("POTENCIA_LAMPADA_W", "9")),
        "arvore": float(_env("POTENCIA_ARVORE_W", "5")),
        "ar": float(_env("POTENCIA_AR_W", "1000")),
    })
    fuso: ZoneInfo = field(default_factory=lambda: ZoneInfo(_env("TZ", "America/Fortaleza")))