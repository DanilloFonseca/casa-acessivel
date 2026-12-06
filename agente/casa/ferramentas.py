"""As ferramentas do agente: a ÚNICA forma do LLM consultar ou agir sobre a casa.

Consulta e métricas: ler_sensor, consultar_historico, consultar_uso, listar_dispositivos, criar_alerta,
relatorio_do_dia (só no Hermes)
Comando (só quando o usuário pede): controlar_dispositivo, mudar_cor_luz
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import CORES, DISPOSITIVOS, ENTIDADES, ROTULOS, artigo, ENTIDADES_DISPOSITIVOS, FAIXAS_ALERTA, UNIDADES
from .nucleo import Nucleo, nome_da_cor
from .seguranca import normalizar


class ErroFerramenta(ValueError):
    pass


class Ferramentas:
    def __init__(self, nucleo: Nucleo):
        self.n = nucleo

    async def executar(self, nome: str, argumentos: dict[str, Any]) -> dict[str, Any]:
        """Despacho com allowlist + auditoria."""
        metodo = {
            "ler_sensor": self.ler_sensor,
            "consultar_historico": self.consultar_historico,
            "consultar_uso": self.consultar_uso,
            "controlar_dispositivo": self.controlar_dispositivo,
            "mudar_cor_luz": self.mudar_cor_luz,
            "criar_alerta": self.criar_alerta,
            "listar_dispositivos": self.listar_dispositivos,
            "relatorio_do_dia": self.relatorio_do_dia,
        }.get(nome)
        req = self.n.requisicao_atual
        self.n.ferramentas_do_pedido.append(nome)
        if metodo is None:
            resultado: dict[str, Any] = {"erro": f"Ferramenta não permitida: {nome}"}
        else:
            try:
                resultado = await metodo(**(argumentos or {}))
            except ErroFerramenta as e:
                resultado = {"erro": str(e)}
            except TypeError as e:
                resultado = {"erro": f"Argumentos inválidos: {e}"}
            except Exception as e:  # noqa: BLE001
                resultado = {"erro": f"Falha interna: {type(e).__name__}: {e}"}
        self.n.auditoria.registrar("ferramenta", pedido_id=req.pedido_id if req else None,
                                   usuario_id=req.usuario_id if req else None,
                                   ferramenta=nome, argumentos=argumentos, resultado=resultado)
        return resultado

    def _req(self):
        req = self.n.requisicao_atual
        if req is None:
            raise ErroFerramenta("Só é permitido dentro de um pedido de usuário autorizado.")
        return req

    def _hora_local(self, ts: datetime) -> str:
        return ts.astimezone(self.n.cfg.fuso).strftime("%d/%m %H:%M")

    # ------------------------------------------------------- 1. ler_sensor
    async def ler_sensor(self) -> dict[str, Any]:
        saida: dict[str, Any] = {}
        for grandeza, entity_id in ENTIDADES.items():
            try:
                st = await self.n.ha.estado(entity_id)
                ok = st["state"] not in ("unavailable", "unknown")
                saida[grandeza] = {"valor": float(st["state"]) if ok else None, "unidade": UNIDADES[grandeza],
                                   "disponivel": ok, "atualizado_em": st.get("last_updated"),
                                   "fonte": "home_assistant"}
            except Exception:  # noqa: BLE001 - HA fora do ar: usa o último valor recebido por MQTT
                valor, ts = self.n.leituras.get(grandeza), self.n.leituras_ts.get(grandeza)
                saida[grandeza] = {"valor": valor, "unidade": UNIDADES[grandeza], "disponivel": valor is not None,
                                   "atualizado_em": datetime.fromtimestamp(ts).isoformat() if ts else None,
                                   "fonte": "cache_mqtt"}
        return saida

    # ---------------------------------------------- 2. consultar_historico
    async def consultar_historico(self, grandeza: str, horas: float = 3) -> dict[str, Any]:
        grandeza = normalizar(grandeza)
        if grandeza not in ENTIDADES:
            raise ErroFerramenta("Use 'temperatura' ou 'umidade'.")
        horas = float(horas)
        if not 0.25 <= horas <= 168:
            raise ErroFerramenta("Período deve estar entre 0.25 e 168 horas (7 dias).")
        pontos = await self.n.ha.historico(ENTIDADES[grandeza], horas)
        if not pontos:
            return {"grandeza": grandeza, "horas": horas, "amostras": 0, "aviso": "Sem dados no período."}
        valores = [v for _, v in pontos]
        xs = [(t - pontos[0][0]).total_seconds() / 3600 for t, _ in pontos]
        inc = _inclinacao(xs, valores)
        tendencia = "estável" if inc is None or abs(inc) < 0.3 else ("subindo" if inc > 0 else "caindo")
        t_max, v_max = max(pontos, key=lambda p: p[1])
        t_min, v_min = min(pontos, key=lambda p: p[1])
        acima_30 = sum(1 for v in valores if v >= 30) if grandeza == "temperatura" else None
        return {"grandeza": grandeza, "unidade": UNIDADES[grandeza], "horas": horas, "amostras": len(valores),
                "media": round(sum(valores) / len(valores), 1),
                "minimo": round(v_min, 1), "horario_minimo": self._hora_local(t_min),
                "maximo": round(v_max, 1), "horario_maximo": self._hora_local(t_max),
                "ultimo": round(valores[-1], 1), "tendencia": tendencia,
                "variacao_por_hora": round(inc, 2) if inc is not None else None,
                **({"percentual_leituras_acima_de_30": round(100 * acima_30 / len(valores), 1)}
                   if acima_30 is not None else {})}

    # --------------------------------------------------- 3. consultar_uso
    async def consultar_uso(self, horas: float = 24) -> dict[str, Any]:
        """Tempo ligado, número de acionamentos e consumo ESTIMADO de cada aparelho (tempo ligado × potência)."""
        horas = float(horas)
        if not 0.25 <= horas <= 168:
            raise ErroFerramenta("Período deve estar entre 0.25 e 168 horas (7 dias).")
        agora = datetime.now(timezone.utc)
        inicio = agora - timedelta(hours=horas)
        saida: dict[str, Any] = {}
        total_wh = 0.0
        for nome, entity_id in ENTIDADES_DISPOSITIVOS.items():
            pontos = await self.n.ha.historico_estados(entity_id, horas)
            ligado_s, acionamentos, anterior = 0.0, 0, None
            for i, (t, estado) in enumerate(pontos):
                fim = pontos[i + 1][0] if i + 1 < len(pontos) else agora
                if estado == "on":
                    ligado_s += max(0.0, (fim - max(t, inicio)).total_seconds())
                    if anterior != "on" and t >= inicio:
                        acionamentos += 1
                anterior = estado
            potencia = self.n.cfg.potencia_w[nome]
            wh = potencia * ligado_s / 3600
            total_wh += wh
            saida[nome] = {"tempo_ligado_min": round(ligado_s / 60, 1), "acionamentos": acionamentos,
                           "potencia_nominal_w": potencia, "energia_estimada_wh": round(wh, 1)}
        return {"periodo_horas": horas, **saida, "total_estimado_wh": round(total_wh, 1),
                "observacao": "Consumo estimado: tempo ligado × potência nominal configurada. "
                              "Não há medidor de energia."}

    # ------------------------------------------- 4. controlar_dispositivo
    async def controlar_dispositivo(self, nome: str, acao: str) -> dict[str, Any]:
        nome, acao = normalizar(nome), normalizar(acao)
        if nome not in DISPOSITIVOS:
            raise ErroFerramenta(f"Aparelho desconhecido. Disponíveis: {', '.join(DISPOSITIVOS)}.")
        if acao not in ("ligar", "desligar"):
            raise ErroFerramenta("Ação deve ser 'ligar' ou 'desligar'.")
        req = self._req()

        # Ação sensível: desligar por ÁUDIO exige SIM (a transcrição pode errar e
        # deixar a pessoa no escuro). Por texto ou /luz off executa direto.
        if acao == "desligar" and req.origem == "audio":
            rotulo, g = ROTULOS.get(nome, nome), artigo(nome)

            async def executar() -> None:
                await self.n.acionar(nome, False, chat_id=req.chat_id, origem="confirmacao", pedido_id=req.pedido_id)

            self.n.confirmacoes.registrar(req.chat_id, f"desligar {g} {rotulo}", executar, req.pedido_id)
            return {"status": "aguardando_confirmacao",
                    "mensagem_para_usuario": f"Entendi pelo áudio que você quer DESLIGAR {g} {rotulo}. "
                                             "Confirma? Responda SIM ou NÃO."}

        confirmado = await self.n.acionar(nome, acao == "ligar", chat_id=req.chat_id, origem="usuario",
                                          pedido_id=req.pedido_id)
        return {"status": "executado" if confirmado else "sem_confirmacao_do_dispositivo",
                "dispositivo": nome, "acao": acao, "confirmado_pelo_dispositivo": confirmado}

    # --------------------------------------------------- 5. mudar_cor_luz
    async def mudar_cor_luz(self, cor: str) -> dict[str, Any]:
        cor = normalizar(cor)
        if cor not in CORES:
            raise ErroFerramenta(f"Cor não disponível. Use: {', '.join(CORES)}.")
        req = self._req()
        confirmado = await self.n.mudar_cor(cor, chat_id=req.chat_id, origem="usuario", pedido_id=req.pedido_id)
        return {"status": "executado" if confirmado else "sem_confirmacao_do_dispositivo",
                "cor": cor, "confirmado_pelo_dispositivo": confirmado}

    # ---------------------------------------------------- 6. criar_alerta
    async def criar_alerta(self, grandeza: str, condicao: str, valor: float) -> dict[str, Any]:
        grandeza, condicao, valor = normalizar(grandeza), normalizar(condicao), float(valor)
        if grandeza not in FAIXAS_ALERTA:
            raise ErroFerramenta("Use 'temperatura' ou 'umidade'.")
        if condicao not in ("acima", "abaixo"):
            raise ErroFerramenta("Condição deve ser 'acima' ou 'abaixo'.")
        minimo, maximo = FAIXAS_ALERTA[grandeza]
        if not minimo <= valor <= maximo:
            raise ErroFerramenta(f"Valor fora da faixa permitida ({minimo:g}–{maximo:g}).")
        req = self._req()
        if sum(1 for a in self.n.alertas if a["usuario_id"] == req.usuario_id) >= self.n.cfg.max_alertas_por_usuario:
            raise ErroFerramenta(f"Limite de {self.n.cfg.max_alertas_por_usuario} alertas ativos atingido.")
        a = self.n.adicionar_alerta(grandeza, condicao, valor, req.chat_id, req.usuario_id)
        return {"status": "criado", "id": a["id"], "grandeza": grandeza, "condicao": condicao, "valor": valor,
                "observacao": "Só envia um aviso (uma vez). Não liga nem desliga nada."}

    # --------------------------------------------- 7. listar_dispositivos
    async def listar_dispositivos(self) -> dict[str, Any]:
        agora = time.time()
        saida = {}
        for nome, pol in DISPOSITIVOS.items():
            timer = self.n.desligar_em.get(nome)
            saida[nome] = {"estado": self.n.estados.get(nome, "desconhecido"),
                           "desliga_em_min": round((timer[0] - agora) / 60, 1) if timer else None,
                           "tempo_maximo_min": pol.minutos_max}
        saida["luz"]["cor"] = nome_da_cor(self.n.estados.get("cor"))
        return saida

    # ------------------------------------------------ 8. relatorio_do_dia
    async def relatorio_do_dia(self) -> dict[str, Any]:
        """Tudo das últimas 24 h numa chamada só (sem argumentos): leitura atual, estatísticas e uso."""
        saida: dict[str, Any] = {"periodo": "últimas 24 horas", "agora": await self.ler_sensor()}
        for grandeza in ("temperatura", "umidade"):
            try:
                saida[grandeza] = await self.consultar_historico(grandeza, 24)
            except Exception as e:  # noqa: BLE001
                saida[grandeza] = {"erro": str(e)}
        try:
            saida["uso_aparelhos"] = await self.consultar_uso(24)
        except Exception as e:  # noqa: BLE001
            saida["uso_aparelhos"] = {"erro": str(e)}
        return saida


def _inclinacao(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 2:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    return None if den == 0 else sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


# Esquemas OpenAI (backend direto)
SCHEMAS: list[dict[str, Any]] = [
    {"type": "function", "function": {
        "name": "ler_sensor", "description": "Lê a temperatura e a umidade atuais da sala.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "consultar_historico",
        "description": "Estatísticas de temperatura ou umidade nas últimas N horas: média, mínimo e máximo "
                       "(com horário), tendência e % de leituras acima de 30 °C.",
        "parameters": {"type": "object", "properties": {
            "grandeza": {"type": "string", "enum": ["temperatura", "umidade"]},
            "horas": {"type": "number", "minimum": 0.25, "maximum": 168}},
            "required": ["grandeza", "horas"]}}},
    {"type": "function", "function": {
        "name": "consultar_uso",
        "description": "Tempo ligado, número de acionamentos e consumo de energia ESTIMADO de cada aparelho "
                       "(luz, lâmpada, árvore de Natal, ar-condicionado) nas últimas N horas.",
        "parameters": {"type": "object", "properties": {
            "horas": {"type": "number", "minimum": 0.25, "maximum": 168}},
            "required": ["horas"]}}},
    {"type": "function", "function": {
        "name": "controlar_dispositivo",
        "description": "Liga ou desliga um aparelho SOMENTE quando o usuário pede explicitamente: "
                       "luz (LED da sala), lampada (lâmpada), arvore (árvore de Natal) ou ar (ar-condicionado). "
                       "Desligar por áudio pede confirmação.",
        "parameters": {"type": "object", "properties": {
            "nome": {"type": "string", "enum": list(DISPOSITIVOS)},
            "acao": {"type": "string", "enum": ["ligar", "desligar"]}},
            "required": ["nome", "acao"]}}},
    {"type": "function", "function": {
        "name": "mudar_cor_luz",
        "description": "Muda a cor da luz da sala (e a acende) quando o usuário pede.",
        "parameters": {"type": "object", "properties": {
            "cor": {"type": "string", "enum": list(CORES)}},
            "required": ["cor"]}}},
    {"type": "function", "function": {
        "name": "criar_alerta",
        "description": "Avisa o usuário uma vez quando a condição ocorrer. Só avisa: não liga nem desliga nada.",
        "parameters": {"type": "object", "properties": {
            "grandeza": {"type": "string", "enum": ["temperatura", "umidade"]},
            "condicao": {"type": "string", "enum": ["acima", "abaixo"]},
            "valor": {"type": "number"}},
            "required": ["grandeza", "condicao", "valor"]}}},
    {"type": "function", "function": {
        "name": "listar_dispositivos",
        "description": "Mostra quais aparelhos estão ligados (luz, lâmpada, árvore, ar-condicionado) e a cor da luz.",
        "parameters": {"type": "object", "properties": {}}}},
]