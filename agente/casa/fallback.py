"""Comandos diretos (sem LLM): funcionam mesmo com o modelo fora do ar."""
from __future__ import annotations

from .config import CORES, DISPOSITIVOS, ROTULOS, artigo
from .ferramentas import Ferramentas
from .nucleo import Nucleo, Requisicao

AJUDA = """🏠 Comandos rápidos (funcionam mesmo sem a IA):
/status — temperatura e umidade agora
/luz on|off — luz da sala (LED)
/lampada on|off — lâmpada (Sonoff)
/arvore on|off — árvore de Natal (Sonoff)
/ar on|off — ar-condicionado (LG)
/cor <nome> — cor da luz: {cores}
/dispositivos — o que está ligado e a cor da luz
/historico temperatura|umidade [horas] — estatísticas
/uso [horas] — tempo ligado e consumo estimado de cada aparelho
/relatorio — resumo das últimas 24 h
/alertas — seus avisos  ·  /cancelar_alerta <id>

Ou mande texto/áudio: "liga a árvore", "deixa a luz azul",
"como esteve a temperatura hoje?", "quanto a luz gastou hoje?"."""

LIGAR = {"on", "ligar", "liga"}
DESLIGAR = {"off", "desligar", "desliga"}


class Fallback:
    def __init__(self, nucleo: Nucleo, ferramentas: Ferramentas):
        self.n = nucleo
        self.f = ferramentas

    async def processar(self, req: Requisicao) -> None:
        partes = req.texto.split()
        comando = partes[0].split("@")[0].lower()  # /luz@MeuBot -> /luz
        args = [a.lower() for a in partes[1:]]
        self.n.auditoria.registrar("comando_direto", pedido_id=req.pedido_id, usuario_id=req.usuario_id,
                                   comando=comando, argumentos=args)
        resposta = await self._executar(comando, args, req)
        if resposta:  # comandos de aparelho já recebem a confirmação do dispositivo
            await self.n.enviar(req.chat_id, resposta)

    async def _executar(self, comando: str, args: list[str], req: Requisicao) -> str | None:
        if comando in ("/start", "/ajuda", "/help"):
            return AJUDA.format(cores=", ".join(CORES))

        if comando == "/status":
            r = await self.f.executar("ler_sensor", {})
            if "erro" in r:
                return f"⚠️ {r['erro']}"
            linhas = []
            for g, icone in (("temperatura", "🌡️"), ("umidade", "💧")):
                v = r[g]["valor"]
                linhas.append(f"{icone} {g.capitalize()}: "
                              + (f"{v:.1f} {r[g]['unidade']}" if v is not None else "indisponível"))
            return "\n".join(linhas)

        if comando.lstrip("/") in DISPOSITIVOS:       # /luz, /lampada, /arvore, /ar
            nome = comando.lstrip("/")
            if not args or args[0] not in LIGAR | DESLIGAR:
                return f"Use: {comando} on  ou  {comando} off"
            r = await self.f.executar("controlar_dispositivo",
                                      {"nome": nome, "acao": "ligar" if args[0] in LIGAR else "desligar"})
            return f"⚠️ {r['erro']}" if "erro" in r else None

        if comando == "/cor":
            if not args:
                return f"Use: /cor <nome>. Cores: {', '.join(CORES)}"
            r = await self.f.executar("mudar_cor_luz", {"cor": args[0]})
            return f"⚠️ {r['erro']}" if "erro" in r else None

        if comando == "/dispositivos":
            r = await self.f.executar("listar_dispositivos", {})
            linhas = []
            for n, i in r.items():
                extra = f", cor {i['cor']}" if "cor" in i else ""
                linhas.append(f"• {n}: {i['estado']}{extra}")
            return "\n".join(linhas)

        if comando == "/historico":
            grandeza = args[0] if args else "temperatura"
            horas = _numero(args[1]) if len(args) > 1 else 3
            r = await self.f.executar("consultar_historico", {"grandeza": grandeza, "horas": horas or 3})
            if "erro" in r:
                return f"⚠️ {r['erro']}"
            if not r.get("amostras"):
                return "Sem dados no período."
            u = r["unidade"]
            texto = (f"📈 {grandeza.capitalize()} nas últimas {r['horas']:g} h\n"
                     f"média {r['media']} {u} · tendência: {r['tendencia']}\n"
                     f"mín {r['minimo']} {u} ({r['horario_minimo']}) · máx {r['maximo']} {u} ({r['horario_maximo']})")
            if "percentual_leituras_acima_de_30" in r:
                texto += f"\nacima de 30 °C em {r['percentual_leituras_acima_de_30']}% das leituras"
            return texto

        if comando == "/uso":
            horas = _numero(args[0]) if args else 24
            r = await self.f.executar("consultar_uso", {"horas": horas or 24})
            if "erro" in r:
                return f"⚠️ {r['erro']}"
            linhas = [f"⚡ Uso nas últimas {r['periodo_horas']:g} h (consumo estimado)"]
            for n in DISPOSITIVOS:
                i = r[n]
                linhas.append(f"• {n}: {i['tempo_ligado_min']} min ligado, {i['acionamentos']} vez(es), "
                              f"~{i['energia_estimada_wh']} Wh")
            return "\n".join(linhas)

        if comando == "/relatorio":
            r = await self.f.executar("relatorio_do_dia", {})
            return texto_relatorio(r)

        if comando == "/alertas":
            meus = [a for a in self.n.alertas if a["usuario_id"] == req.usuario_id]
            return "\n".join(f"• {a['id']}: {a['grandeza']} {a['condicao']} de {a['valor']:g}" for a in meus) \
                or "Você não tem avisos ativos."

        if comando == "/cancelar_alerta":
            if not args:
                return "Use: /cancelar_alerta <id>"
            return "Aviso removido." if self.n.remover_alerta(args[0], req.usuario_id) else "Aviso não encontrado."

        return "Comando desconhecido. Use /ajuda."


def texto_relatorio(r: dict) -> str:
    """Relatório das últimas 24 h montado sem IA (usado em /relatorio e quando o Hermes está fora)."""
    linhas = ["📊 Relatório das últimas 24 h"]
    for g, icone in (("temperatura", "🌡️"), ("umidade", "💧")):
        h = r.get(g) or {}
        if h.get("erro") or not h.get("amostras"):
            linhas.append(f"{icone} {g.capitalize()}: sem dados.")
            continue
        u = h["unidade"]
        linha = (f"{icone} {g.capitalize()}: média {h['media']} {u}, mín {h['minimo']} {u} ({h['horario_minimo']}), "
                 f"máx {h['maximo']} {u} ({h['horario_maximo']}), {h['tendencia']}")
        if "percentual_leituras_acima_de_30" in h:
            linha += f"; acima de 30 °C em {h['percentual_leituras_acima_de_30']}% das leituras"
        linhas.append(linha)
    uso = r.get("uso_aparelhos") or {}
    if uso.get("erro"):
        linhas.append("⚡ Aparelhos: sem dados.")
    else:
        linhas.append("⚡ Aparelhos (consumo estimado):")
        for nome in DISPOSITIVOS:
            i = uso.get(nome)
            if i:
                linhas.append(f"• {ROTULOS.get(nome, nome)}: {i['tempo_ligado_min']} min ligad{artigo(nome)}, "
                              f"~{i['energia_estimada_wh']} Wh")
        linhas.append(f"Total estimado: ~{uso.get('total_estimado_wh', 0)} Wh")
    return "\n".join(linhas)


def _numero(texto: str) -> float | None:
    try:
        return float(texto.replace(",", "."))
    except ValueError:
        return None