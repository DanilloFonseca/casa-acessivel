"""Cliente mínimo da API REST do Home Assistant (estados e histórico)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import httpx


# Estados que contam como DESLIGADO. Qualquer outro conta como ligado: "on" (luz, Sonoff)
# ou o modo do ar-condicionado ("cool", "dry", "fan_only", "auto"...).
DESLIGADOS = {"off", "unavailable", "unknown", "", "none"}


def _ts(texto: str) -> datetime:
    return datetime.fromisoformat(texto.replace("Z", "+00:00"))


class HomeAssistant:
    def __init__(self, url: str, token: str):
        self._http = httpx.AsyncClient(base_url=url, timeout=15,
                                       headers={"Authorization": f"Bearer {token}"})

    async def estado(self, entity_id: str) -> dict:
        r = await self._http.get(f"/api/states/{entity_id}")
        r.raise_for_status()
        return r.json()

    async def _historico_bruto(self, entity_id: str, horas: float) -> list[dict]:
        """Pontos do histórico. O HA inclui como 1º ponto o estado vigente no início do período."""
        agora = datetime.now(timezone.utc)
        inicio = agora - timedelta(hours=horas)
        r = await self._http.get(
            f"/api/history/period/{quote(inicio.isoformat(), safe='')}",
            params={"filter_entity_id": entity_id, "end_time": agora.isoformat(),
                    "minimal_response": "", "no_attributes": "", "significant_changes_only": "0"},
            timeout=30,
        )
        r.raise_for_status()
        return [p for serie in r.json() for p in serie if "state" in p and "last_changed" in p]

    async def historico(self, entity_id: str, horas: float) -> list[tuple[datetime, float]]:
        """Série numérica (sensores); ignora 'unavailable'/'unknown'."""
        pontos: list[tuple[datetime, float]] = []
        for p in await self._historico_bruto(entity_id, horas):
            try:
                pontos.append((_ts(p["last_changed"]), float(p["state"])))
            except (TypeError, ValueError):
                continue
        return sorted(pontos, key=lambda x: x[0])

    async def historico_estados(self, entity_id: str, horas: float) -> list[tuple[datetime, str]]:
        """Série on/off de um aparelho, em ordem de horário.

        "off", "unavailable" (aparelho sem energia ou fora da rede) e "unknown" viram "off"; qualquer outro
        estado ("on" ou um modo do ar-condicionado) vira "on". Pontos repetidos são descartados."""
        pontos = sorted(((_ts(p["last_changed"]), "off" if str(p["state"]).lower() in DESLIGADOS else "on")
                         for p in await self._historico_bruto(entity_id, horas)), key=lambda x: x[0])
        saida: list[tuple[datetime, str]] = []
        for t, estado in pontos:
            if saida and saida[-1][1] == estado:
                continue
            saida.append((t, estado))
        return saida