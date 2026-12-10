"""Tráfego divulgado pela concessionária ao mercado x tráfego da agência reguladora (ANTT/ARTESP).

Dados: trafego_divulgado/trafego_concessionarias.csv, gerado por scripts/coletar_trafego_concessionarias.py (workflow
trafego_divulgado.yml) a partir do RI do grupo (Motiva: planilha "Movimentação Mensal"; Ecorodovias: comunicado mensal).

Usado na aba "Operacional por SPE": (1) seletor da fonte do tráfego (agência ou concessionária) e (2) seção
"Concessionária × agência" com a conciliação mês a mês, a decomposição da série da agência por componente e as notas
metodológicas. Tudo o que é razão, decomposição ou diagnóstico aqui é cálculo próprio.
"""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

ARQ = Path(__file__).resolve().parent / "trafego_divulgado" / "trafego_concessionarias.csv"
URL_RESERVA = ("https://raw.githubusercontent.com/pricediscoveryblog-ops/br-toll-roads-fin-data/main/"
               "trafego_divulgado/trafego_concessionarias.csv")
ARQ_TRI = Path(__file__).resolve().parent / "trafego_divulgado" / "trafego_concessionarias_trimestral.csv"
URL_RESERVA_TRI = URL_RESERVA.replace("trafego_concessionarias.csv", "trafego_concessionarias_trimestral.csv")
PRACA_DIV = "Total divulgado pela concessionária"

COMP_CONV = "Praças convencionais"
COMP_FF_PORT = "Free flow — pórtico (cobrança por passagem)"
COMP_FF_TRECHO = "Free flow — trecho (pórtico de entrada × saída)"
COMP_ISENTO = "Isentos e evasões (fora da série do app)"
CORES = {COMP_CONV: "#9ecae1", COMP_FF_PORT: "#6baed6", COMP_FF_TRECHO: "#fd8d3c", COMP_ISENTO: "#d9d9d9",
         "Pagantes (ARTESP)": "#9ecae1"}

# notas específicas por SPE (fatos com fonte; conclusões marcadas como cálculo/hipótese própria)
NOTAS_SPE = {
    "F-RIOSP": [
        "**Fato (RioSP/Motiva e ANTT, Deliberação nº 467/2025):** em 06/12/2025 começou a cobrança do free flow na pista "
        "expressa da Via Dutra entre São Paulo e Arujá (km 204–231), com tarifa por quilômetro (TBP de R$ 0,13720/km, "
        "referida à praça de Arujá); as marginais seguem gratuitas.",
        "**Fato (dados abertos da ANTT):** a partir de 12/2025 a base da ANTT da RioSP passa a ter ~70 registros "
        "'Free Flow PFE… – PFS…' (pórtico de entrada × pórtico de saída). Cada passagem entra com o multiplicador cheio da "
        "categoria (1 para passeio, nº de eixos para comercial), sem ponderar pela distância percorrida.",
        "**Cálculo próprio (dados até 10/2026, conta de 09/12/2026):** de 01/2024 a 11/2025 a série da Motiva ficou "
        "entre 96,7% e 98,5% da ANTT em todos os meses, em passeio e em comercial. De 12/2025 em diante a ANTT soma de "
        "2,0 a 6,3 milhões de veíc. eq./mês no free flow por trecho e a série da Motiva cai para 70%–92% da ANTT. No LTM "
        "até 09/2026: ANTT 243,9 mi × Motiva 198,1 mi; crescimento LTM a/a de +34,1% na ANTT × +12,2% na Motiva.",
        "**Hipótese própria (não confirmada pela empresa):** a Motiva converte a viagem no free flow por trecho em "
        "'veículo equivalente' pela fração da tarifa de referência (ou conta só o que foi cobrado/pago), enquanto a ANTT "
        "conta a passagem inteira. Supondo nas praças convencionais a mesma razão de antes (97,2%), a Motiva estaria "
        "reconhecendo em mediana ~24% do volume que a ANTT registra no free flow por trecho, com grande oscilação mês a "
        "mês — compatível com ponderação por tarifa e também com reconhecimento só do que foi pago (o usuário tem até 30 "
        "dias para pagar). A diferença estável de ~3% antes do free flow é compatível com a ANTT incluir isentos e "
        "evasões (na ARTESP, que separa pagantes, a AutoBAn da Motiva bate com os pagantes: 27,84 mi na Motiva × 27,86 "
        "mi de pagantes na ARTESP em 05/2026).",
        "**Cálculo próprio:** em 08–09/2026 o tráfego comercial das praças convencionais na ANTT sobe ~10% m/m (cobrança "
        "automática), sem contrapartida na série da Motiva. Tratar com cautela: pode ser reprocessamento/reclassificação "
        "na base da ANTT.",
    ],
}

NOTAS_GERAIS = [
    "**ANTT (fato — dicionário do conjunto 'Volume de Tráfego Equivalente por Praça'):** uma linha por praça, sentido, "
    "tipo de cobrança (automática, manual, OCR/placa), categoria por eixo e tipo de veículo, com volume, multiplicador de "
    "tarifa e volume equivalente (= volume × multiplicador). Os dados são enviados pelas concessionárias à ANTT. A base "
    "não separa pagantes de isentos/evasões. Em 2026 a ANTT publica um arquivo diário e um mensal consolidado; o último "
    "mês costuma estar incompleto.",
    "**ARTESP (fato — dados abertos):** separa a passagem em pagante, isenta e evasão. O app usa só os pagantes.",
    "**Concessionária (fato — planilha 'Movimentação Mensal' do RI da Motiva):** veículos equivalentes (mil) por "
    "concessão, abertos em passeio e comercial; a página do RI diz que o tráfego é apresentado em 'eixos equivalentes'. "
    "Publicação no 7º dia útil do mês seguinte. A planilha de 2023 informa que a ViaOeste (cobrança em um só sentido) "
    "aparece com o tráfego duplicado no consolidado, para ficar comparável às praças bidirecionais.",
    "**Concessionária (fato — 'Comunicado ao Mercado – Desempenho Operacional' da Ecorodovias):** veículos "
    "equivalentes **pagantes** (mil) por concessão, só o total (sem leves × pesados); pesados convertidos por "
    "multiplicador sobre o número de eixos, conforme cada contrato; resultados gerenciais e sujeitos a revisão. O "
    "coletor lê o texto do PDF ou, quando o PDF é só imagem, faz OCR e confere cada linha com a variação impressa e com "
    "o 'Total Comparável'.",
    "**Concessionária (fato — planilha 'Dados Operacionais' do RI da Triunfo):** veículos equivalentes pagantes (mil) "
    "por concessão e mês, e veículos equivalentes passantes abertos em pesado e leve. O app usa os pagantes como total e "
    "os passantes só na abertura por categoria (base diferente).",
    "**Concessionária (fato — planilha 'Dados Operacionais e Financeiros' do RI da Arteris):** veículos equivalentes "
    "(mil) por concessão e trimestre, com a participação % de pesados e leves; não há série mensal por SPE. Leves e "
    "pesados no app = total × participação (cálculo próprio).",
    "**Cálculo próprio — o que costuma separar as duas séries:** (1) pagantes × todas as passagens (a ANTT inclui "
    "isentos e evasões; a concessionária reporta o que é tarifado); (2) free flow com cobrança por distância: a agência "
    "conta a passagem com o multiplicador cheio, a concessionária tende a reportar algo mais próximo da receita; "
    "(3) último mês parcial na base da agência; (4) revisões e reclassificações posteriores numa das fontes; (5) "
    "convenções do grupo (ex.: ViaOeste duplicada).",
    "**Para valuation (opinião própria):** a série da concessionária costuma ser a mais próxima da receita de pedágio "
    "(é a que a empresa usa para explicar a receita); a da agência é a única aberta por praça e a única para quem não "
    "divulga. Conferir sempre com receita ÷ veíc. eq. (tarifa média) no bloco financeiro.",
]


# ================================================================== dados
def _versao() -> float:
    return ARQ.stat().st_mtime if ARQ.exists() else 0.0


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _ler(versao: float) -> pd.DataFrame:
    try:
        d = pd.read_csv(ARQ if ARQ.exists() else URL_RESERVA, sep=";", dtype=str, keep_default_na=False)
    except Exception:  # noqa: BLE001
        return pd.DataFrame()
    if d.empty or "id_concessao" not in d:
        return pd.DataFrame()
    d["mes"] = pd.to_datetime(d.mes, errors="coerce")
    for c in ("veic_eq_passeio", "veic_eq_comercial", "veic_eq"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    return d[d.mes.notna() & d.veic_eq.notna() & (d.id_concessao != "")]


def ler() -> pd.DataFrame:
    return _ler(_versao())


def rotulo_fonte(op: str) -> str:
    d = ler()
    d = d[d.id_concessao == op] if not d.empty else d
    if d.empty:
        return ""
    return f"Concessionária ({d.grupo.iloc[0]}, RI)"


def como_trafego(op: str) -> pd.DataFrame:
    """Série da concessionária no formato de trafego_mensal() do app (uma 'praça' só: o total divulgado)."""
    d = ler()
    d = d[d.id_concessao == op] if not d.empty else d
    if d.empty:
        return pd.DataFrame()
    return pd.DataFrame({"id_concessao": op, "praca": PRACA_DIV, "mes": d.mes.values, "veic_eq": d.veic_eq.values,
                         "veic_total": np.nan, "veic_pesado": np.nan, "fonte": rotulo_fonte(op)})


# ================================================================== leves x pesados (só com a fonte "concessionária")
@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _ler_tri(versao: float) -> pd.DataFrame:
    try:
        d = pd.read_csv(ARQ_TRI if ARQ_TRI.exists() else URL_RESERVA_TRI, sep=";", dtype=str, keep_default_na=False)
    except Exception:  # noqa: BLE001
        return pd.DataFrame()
    if d.empty or "trimestre" not in d:
        return pd.DataFrame()
    for c in ("veic_eq_leve", "veic_eq_pesado", "veic_eq"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d["tri"] = pd.PeriodIndex(d.trimestre, freq="Q")
    d = d[d.veic_eq.notna() & (d.id_concessao != "")]
    return d[~d.duplicated(["id_concessao", "trimestre"], keep=False)]      # SPE x trimestre ambíguo fica fora


def ler_tri() -> pd.DataFrame:
    return _ler_tri(ARQ_TRI.stat().st_mtime if ARQ_TRI.exists() else 0.0)


def _rot_tri(p) -> str:
    return f"{p.quarter}T{str(p.year)[2:]}"


# rótulos e fonte da abertura mensal (série com passeio/comercial no CSV mensal) e da trimestral, por grupo
MIX_MENSAL = {
    "Motiva": (("Passeio", "Comercial"), "planilha 'Movimentação Mensal' do RI da Motiva (mensal)", None),
    "Triunfo": (("Leves (passantes)", "Pesados (passantes)"),
                "planilha 'Dados Operacionais' do RI da Triunfo (mensal). Leves e pesados em veículos equivalentes "
                "passantes; o total da série é o de pagantes",
                "Total pagante (soma)"),
}
MIX_TRI = {
    "Ecorodovias": "planilha 'Dados Operacionais e Financeiros' do RI da Ecorodovias (trimestral)",
    "Arteris": ("planilha 'Dados Operacionais e Financeiros' do RI da Arteris (trimestral). Leves e pesados = total × "
                "participação % divulgada (cálculo próprio)"),
}


def tem_tri(op: str) -> bool:
    t = ler_tri()
    return not t.empty and op in set(t.id_concessao)


def rotulo_fonte_tri(op: str) -> str:
    t = ler_tri()
    t = t[t.id_concessao == op] if not t.empty else t
    return f"Concessionária ({t.grupo.iloc[0]}, RI — só trimestral)" if not t.empty else ""


def _agg_mensal(m: pd.DataFrame, freq: str) -> pd.DataFrame:
    """Série mensal (calendário completo; colunas leve, pesado, total) -> frequência da seção Volume, só períodos
    completos na abertura."""
    if freq == "Mensal":
        return m.dropna(subset=["leve", "pesado"])
    if freq.startswith("Últimos 12"):
        return m.rolling(12, min_periods=12).sum().dropna(subset=["leve", "pesado"])
    por = m.index.to_period("Q") if freq == "Trimestral" else m.index.year
    n_ok = 3 if freq == "Trimestral" else 12
    g = m.groupby(por)
    s = g.sum(min_count=n_ok)
    n = g[["leve", "pesado"]].count()
    s = s[(n.leve == n_ok) & (n.pesado == n_ok)]
    s.index = [_rot_tri(p) for p in s.index] if freq == "Trimestral" else [str(x) for x in s.index]
    return s


def mix_concessionaria(op: str, freq: str) -> dict | None:
    """Abertura leves x pesados (ou passeio x comercial) divulgada pela concessionária, na frequência da seção Volume:
    mensal (Motiva, Triunfo) ou trimestral (Ecorodovias, Arteris). Devolve None se a SPE não tem abertura;
    {'msg': ...} se não há abertura nesta frequência."""
    div = ler()
    div = div[div.id_concessao == op] if not div.empty else div
    if not div.empty and div.veic_eq_comercial.notna().any():              # abertura mensal
        grupo = div.grupo.iloc[0]
        rot, fonte, rot_total = MIX_MENSAL.get(grupo, (("Leves", "Pesados"), f"RI da {grupo} (mensal)", None))
        m = div.set_index("mes")[["veic_eq_passeio", "veic_eq_comercial", "veic_eq"]].sort_index()
        m.columns = ["leve", "pesado", "total"]
        m = m.reindex(pd.date_range(m.index.min(), m.index.max(), freq="MS"))
        s = _agg_mensal(m, freq)
        return {"v": s[["leve", "pesado"]], "rot": rot, "fonte": fonte,
                "total_div": s["total"] if rot_total else None, "rot_total": rot_total,
                "nota_total": (f"Marcador azul = {rot_total.lower()} no mesmo período (o total da série; base "
                               "diferente da abertura)." if rot_total else ""),
                "x_data": freq == "Mensal" or freq.startswith("Últimos 12")}
    tri = ler_tri()
    tri = tri[tri.id_concessao == op] if not tri.empty else tri
    if tri.empty:
        return None
    grupo = tri.grupo.iloc[0]
    rot = ("Leves", "Pesados")
    fonte = MIX_TRI.get(grupo, f"RI da {grupo} (trimestral)")
    if freq == "Mensal":
        return {"msg": f"A {grupo} só divulga a abertura entre leves e pesados por trimestre. Escolha Trimestral, "
                       "Últimos 12 meses (LTM) ou Anual para ver a abertura."}
    q = tri.set_index("tri")[["veic_eq_leve", "veic_eq_pesado"]].sort_index()
    q.columns = ["leve", "pesado"]
    q = q.reindex(pd.period_range(q.index.min(), q.index.max(), freq="Q"))
    # total do comunicado mensal (quando há), na mesma frequência, para conferência
    tot = div.set_index("mes").veic_eq.sort_index() if not div.empty else pd.Series(dtype=float)
    if len(tot):
        tq = tot.groupby(tot.index.to_period("Q")).agg(["sum", "count"])
        tq = tq[tq["count"] == 3]["sum"]
    else:
        tq = pd.Series(dtype=float, index=pd.PeriodIndex([], freq="Q"))
    if freq == "Trimestral":
        v = q.dropna()
        td = tq.reindex(v.index)
        v.index = td.index = [_rot_tri(p) for p in v.index]
    elif freq.startswith("Últimos 12"):
        v = q.rolling(4, min_periods=4).sum().dropna()
        td = tq.reindex(q.index).rolling(4, min_periods=4).sum().reindex(v.index)
        idx = [p.asfreq("M", "end").to_timestamp() for p in v.index]      # mês de fim do trimestre
        v.index = td.index = idx
    else:
        n = q.notna().all(axis=1).groupby(q.index.year).sum()
        v = q.groupby(q.index.year).sum()[n == 4]
        ta = tq.groupby(tq.index.year).agg(["sum", "count"]) if len(tq) else pd.DataFrame(columns=["sum", "count"])
        td = ta[ta["count"] == 4]["sum"].reindex(v.index) if len(ta) else pd.Series(np.nan, index=v.index)
        v.index = td.index = [str(x) for x in v.index]
    tem_td = td.notna().any()
    return {"v": v, "rot": rot, "fonte": fonte, "total_div": td if tem_td else None,
            "rot_total": "Total do comunicado mensal (soma)" if tem_td else None,
            "nota_total": (f"Marcador azul = soma do total do comunicado mensal da {grupo} no mesmo período, para "
                           "conferir com a planilha trimestral (as fontes podem diferir por revisões)." if tem_td else ""),
            "x_data": freq.startswith("Últimos 12")}


def mix_agencia(op: str, freq: str, e_antt: pd.DataFrame, ate=None) -> dict | None:
    """Abertura leves (passeio + moto) x pesados (comercial) em veículos equivalentes pela base da ANTT, na frequência
    da seção Volume (mesmo formato de mix_concessionaria). None se a SPE não está na base da ANTT."""
    if e_antt is None or e_antt.empty or op not in set(e_antt.id_concessao):
        return None
    e = e_antt[e_antt.id_concessao == op]
    if ate is not None:
        e = e[pd.to_datetime(e.mes) <= pd.Timestamp(ate)]
    if e.empty:
        return None
    pes = e.tipo_veiculo.str.upper().str.startswith("COMERCIAL")
    m = pd.DataFrame({"pesado": e[pes].groupby("mes").veic_eq.sum(), "leve": e[~pes].groupby("mes").veic_eq.sum()})
    m.index = pd.to_datetime(m.index)
    m = m.sort_index().fillna(0.0)
    m["total"] = m.leve + m.pesado
    m = m.reindex(pd.date_range(m.index.min(), m.index.max(), freq="MS"))
    s = _agg_mensal(m, freq)
    return {"v": s[["leve", "pesado"]], "rot": ("Leves (passeio + moto)", "Pesados (comercial)"),
            "fonte": ("dados abertos da ANTT, 'Volume de Tráfego Equivalente por Praça' (mensal, soma das praças; "
                      "leves = passeio + moto, pesados = comercial, pela coluna de tipo de veículo da base). Inclui "
                      "isentos e evasões, que a base da ANTT não separa"),
            "total_div": None, "rot_total": None, "nota_total": "",
            "x_data": freq == "Mensal" or freq.startswith("Últimos 12")}


def legenda_mix(mx: dict, freq: str) -> str:
    v, (r_l, r_p) = mx["v"], mx["rot"]
    x, u = v.index[-1], v.iloc[-1]
    per = f"{x:%m/%Y}" + (" LTM" if freq.startswith("Últimos 12") else "") if isinstance(x, pd.Timestamp) else str(x)
    txt = (f"Fonte: {mx['fonte']}. Em veículos equivalentes os pesados entram multiplicados pelo número de eixos, "
           f"por isso pesam mais aqui do que em número de veículos. Participação = {r_p.lower()} ÷ ({r_l.lower()} + "
           f"{r_p.lower()}), cálculo próprio. Último período ({per}): {r_p.lower()} {_fmt_mi(u.pesado)}, "
           f"{r_l.lower()} {_fmt_mi(u.leve)}, participação de {r_p.lower()} {_p(u.pesado / (u.leve + u.pesado))}.")
    if mx.get("nota_total"):
        txt += " " + mx["nota_total"]
    return txt


def figs_mix(mx: dict, freq: str) -> tuple[go.Figure, go.Figure]:
    """(1) volume aberto por categoria (empilhado) e (2) participação da categoria pesada/comercial."""
    v, (r_l, r_p) = mx["v"], mx["rot"]
    cor = {"leve": "#2ca02c", "pesado": "#d62728"}
    if freq.startswith("Últimos 12"):
        f1 = go.Figure([go.Scatter(x=v.index, y=v[c], name=r, mode="lines", stackgroup="um", line=dict(width=0.5,
                                   color=cor[c])) for c, r in (("pesado", r_p), ("leve", r_l))])
    else:
        f1 = go.Figure([go.Bar(x=v.index, y=v[c], name=r, marker_color=cor[c]) for c, r in (("pesado", r_p), ("leve", r_l))])
        f1.update_layout(barmode="stack", bargap=0.1)
    td = mx.get("total_div")
    if td is not None and td.notna().any():
        f1.add_trace(go.Scatter(x=td.index, y=td.values, name=mx.get("rot_total") or "Total", mode="markers",
                                marker=dict(symbol="line-ew-open", size=14, color="#08306b", line=dict(width=2))))
    sh = v.pesado / (v.leve + v.pesado)
    f2 = go.Figure([go.Scatter(x=sh.index, y=sh, name=f"% {r_p.lower()} nos veíc. eq.", mode="lines+markers",
                               line=dict(width=3, color=cor["pesado"]), hovertemplate="%{y:.1%}")])
    for f in (f1, f2):
        if not mx["x_data"]:
            f.update_xaxes(type="category")
    return f1, f2


def _comp_praca(p: str) -> str:
    p_ = str(p)
    if p_.lower().startswith("free flow"):
        # pares entrada x saída (ex.: "Free Flow PFE001 - PFS003 Sul")
        return COMP_FF_TRECHO if (" - " in p_ and any(k in p_.upper() for k in ("PFE", "PPF", "PFS"))) else COMP_FF_PORT
    return COMP_CONV


def componentes_agencia(op: str, e_antt: pd.DataFrame, a_artesp: pd.DataFrame) -> pd.DataFrame:
    """Veíc. eq. da agência por mês, componente e categoria (Passeio = passeio + moto; Comercial)."""
    if e_antt is not None and not e_antt.empty and op in set(e_antt.id_concessao):
        e = e_antt[e_antt.id_concessao == op]
        cat = np.where(e.tipo_veiculo.str.upper().str.startswith("COMERCIAL"), "Comercial", "Passeio")
        g = e.assign(componente=e.praca.map(_comp_praca), categoria=cat).groupby(
            ["mes", "componente", "categoria"], as_index=False).veic_eq.sum()
        g["agencia"] = "ANTT"
    elif a_artesp is not None and not a_artesp.empty and op in set(a_artesp.id_concessao):
        a = a_artesp[a_artesp.id_concessao == op]
        g = a.assign(componente=np.where(a.pagante, "Pagantes (ARTESP)", COMP_ISENTO), categoria="Total").groupby(
            ["mes", "componente", "categoria"], as_index=False).veic_eq.sum()
        g["agencia"] = "ARTESP"
    else:
        return pd.DataFrame()
    g["mes"] = pd.to_datetime(g.mes)
    return g


def _parcial(s: pd.Series) -> bool:
    """Último mês < 80% da média dos 3 anteriores: provável mês incompleto na fonte (heurística própria)."""
    s = s.dropna()
    return len(s) >= 4 and s.iloc[-1] < 0.8 * s.iloc[-4:-1].mean()


def conciliar(comp: pd.DataFrame, div: pd.DataFrame) -> pd.DataFrame:
    """Tabela mensal: agência (total, na série do app, por componente) x concessionária, com razões."""
    base = comp[comp.componente != COMP_ISENTO]
    w = comp.pivot_table(index="mes", columns="componente", values="veic_eq", aggfunc="sum")
    t = pd.DataFrame({"agencia": base.groupby("mes").veic_eq.sum()}).join(w)
    t["agencia_sem_ff_trecho"] = t.agencia - t.get(COMP_FF_TRECHO, 0).fillna(0) if COMP_FF_TRECHO in t else t.agencia
    pc = base[base.categoria != "Total"].pivot_table(index="mes", columns="categoria", values="veic_eq", aggfunc="sum")
    pc_sem = base[(base.categoria != "Total") & (base.componente != COMP_FF_TRECHO)].pivot_table(
        index="mes", columns="categoria", values="veic_eq", aggfunc="sum")
    for c in ("Passeio", "Comercial"):
        if c in pc:
            t[f"agencia_{c.lower()}"] = pc[c]
            t[f"agencia_{c.lower()}_sem_ff_trecho"] = pc_sem.get(c)
    d = div.set_index("mes")[["veic_eq", "veic_eq_passeio", "veic_eq_comercial"]].rename(
        columns={"veic_eq": "concessionaria", "veic_eq_passeio": "concessionaria_passeio",
                 "veic_eq_comercial": "concessionaria_comercial"})
    t = t.join(d, how="outer").sort_index()
    t = t.reindex(pd.date_range(t.index.min(), t.index.max(), freq="MS"))
    t["razao"] = t.concessionaria / t.agencia
    t["razao_sem_ff_trecho"] = t.concessionaria / t.agencia_sem_ff_trecho
    for c in ("passeio", "comercial"):
        if f"agencia_{c}" in t:
            t[f"razao_{c}"] = t[f"concessionaria_{c}"].replace(0, np.nan) / t[f"agencia_{c}_sem_ff_trecho"]
    return t


# ================================================================== seção do app
def _fmt_mi(v) -> str:
    return "-" if pd.isna(v) else f"{v / 1e6:,.1f} mi".replace(",", "X").replace(".", ",").replace("X", ".")


def _p(v, casas=1) -> str:
    return "-" if pd.isna(v) else f"{v:.{casas}%}".replace(".", ",")


def _fmt_pct(v, casas=1) -> str:
    return "-" if pd.isna(v) else f"{v:+.{casas}%}".replace(".", ",")


def secao_comparativo(op: str, nome: str, e_antt: pd.DataFrame, a_artesp: pd.DataFrame, layout, eixo_mensal,
                      baixar_botao) -> None:
    div = ler()
    div = div[div.id_concessao == op] if not div.empty else div
    comp = componentes_agencia(op, e_antt, a_artesp)
    st.markdown("#### Concessionária × agência reguladora")
    if div.empty or comp.empty:
        st.info("Sem as duas séries (concessionária e agência) para esta SPE.")
        return
    ag = comp.agencia.iloc[0]
    fonte_div = rotulo_fonte(op)
    t = conciliar(comp, div)
    tem_ff = COMP_FF_TRECHO in t and t[COMP_FF_TRECHO].fillna(0).sum() > 0
    st.caption(f"Conciliação mês a mês entre o tráfego que a {fonte_div.split('(')[1].split(',')[0]} divulga ao mercado "
               f"(RI) e o que está na base da {ag} (série usada no restante do app). Razão = concessionária ÷ agência "
               "(cálculo próprio). Notas metodológicas no fim da seção.")

    # mês parcial na agência
    s_ag = t.agencia.dropna()
    parcial = _parcial(s_ag)
    comuns = t.dropna(subset=["agencia", "concessionaria"])
    if parcial and len(comuns) and comuns.index[-1] == s_ag.index[-1]:
        comuns = comuns.iloc[:-1]
    if comuns.empty:
        st.info("Sem meses em comum entre as duas fontes.")
        return
    ult = comuns.index[-1]
    j12 = comuns[comuns.index > ult - pd.DateOffset(months=12)]
    j12_ant = comuns[(comuns.index > ult - pd.DateOffset(months=24)) & (comuns.index <= ult - pd.DateOffset(months=12))]
    ltm_ag, ltm_cs = (j12.agencia.sum(), j12.concessionaria.sum()) if len(j12) == 12 else (np.nan, np.nan)
    cr_ag = ltm_ag / j12_ant.agencia.sum() - 1 if len(j12_ant) == 12 and len(j12) == 12 else np.nan
    cr_cs = ltm_cs / j12_ant.concessionaria.sum() - 1 if len(j12_ant) == 12 and len(j12) == 12 else np.nan
    k = st.columns(5)
    k[0].metric(f"LTM {ag} até {ult:%m/%Y}", _fmt_mi(ltm_ag))
    k[1].metric("LTM concessionária", _fmt_mi(ltm_cs))
    k[2].metric("Concessionária ÷ agência (LTM)", _p(ltm_cs / ltm_ag))
    k[3].metric(f"Crescimento LTM a/a — {ag}", _fmt_pct(cr_ag))
    k[4].metric("Crescimento LTM a/a — concessionária", _fmt_pct(cr_cs),
                help="Mesma janela de 12 meses nas duas fontes (só meses com as duas séries).")
    if parcial:
        st.warning(f"⚠ {s_ag.index[-1]:%m/%Y} na {ag} tem {_p(s_ag.iloc[-1] / s_ag.iloc[-4:-1].mean(), 0)} da média dos 3 "
                   "meses anteriores: provável mês ainda incompleto na base da agência (fica fora das métricas acima; "
                   "heurística própria). No restante do app ele entra como mês cheio.")

    per = st.radio("Período", ["Últimos 36 meses", "Tudo"], horizontal=True, key=f"cmp_div_per_{op}")
    tv = t if per == "Tudo" else t[t.index > t.index.max() - pd.DateOffset(months=36)]
    c1, c2 = st.columns(2)
    comps = [c for c in (COMP_CONV, "Pagantes (ARTESP)", COMP_FF_PORT, COMP_FF_TRECHO, COMP_ISENTO) if c in tv]
    fig = go.Figure([go.Bar(x=tv.index, y=tv[c], name=c + (f" ({ag})" if c != COMP_ISENTO else ""),
                            marker_color=CORES.get(c)) for c in comps])
    fig.add_trace(go.Scatter(x=tv.index, y=tv.concessionaria, name="Concessionária (RI)", mode="lines+markers",
                             line=dict(width=3, color="#08306b")))
    fig.update_layout(barmode="stack")
    eixo_mensal(fig)
    c1.plotly_chart(layout(fig, f"Veíc. equivalentes por mês: {ag} por componente × concessionária", h=420),
                    width="stretch")
    fig = go.Figure([go.Scatter(x=tv.index, y=tv.razao, name=f"Total ÷ {ag} (série do app)", mode="lines+markers",
                                line=dict(width=3))])
    if tem_ff:
        fig.add_trace(go.Scatter(x=tv.index, y=tv.razao_sem_ff_trecho, name=f"Total ÷ {ag} sem free flow por trecho",
                                 mode="lines", line=dict(dash="dash")))
    for c, cor in (("passeio", "#2ca02c"), ("comercial", "#d62728")):
        if f"razao_{c}" in tv and tv[f"razao_{c}"].notna().any():
            fig.add_trace(go.Scatter(x=tv.index, y=tv[f"razao_{c}"], mode="lines", line=dict(width=1.5, color=cor),
                                     name=f"{c.capitalize()} ÷ {ag}" + (" sem FF por trecho" if tem_ff else "")))
    fig.add_hline(y=1, line_dash="dot", line_color="gray")
    eixo_mensal(fig)
    c2.plotly_chart(layout(fig, "Concessionária ÷ agência (1 = mesmo número)", h=420, pct=True), width="stretch")

    # crescimento a/a mensal nas duas fontes
    yoy = pd.DataFrame({f"{ag}": t.agencia / t.agencia.shift(12) - 1,
                        "Concessionária": t.concessionaria / t.concessionaria.shift(12) - 1})
    if tem_ff:
        yoy[f"{ag} sem FF por trecho"] = t.agencia_sem_ff_trecho / t.agencia_sem_ff_trecho.shift(12) - 1
    yoy = yoy.loc[tv.index].dropna(how="all")
    if len(yoy):
        fig = go.Figure([go.Scatter(x=yoy.index, y=yoy[c], name=c, mode="lines+markers",
                                    line=dict(width=3 if c == "Concessionária" else 2,
                                              dash="dash" if "sem FF" in c else None)) for c in yoy.columns])
        fig.add_hline(y=0, line_color="gray")
        eixo_mensal(fig)
        st.plotly_chart(layout(fig, "Crescimento mensal a/a (mesmo mês do ano anterior) — as duas fontes", h=360,
                               pct=True), width="stretch")

    # diagnóstico automático
    diag = []
    if tem_ff:
        ini_ff = t[COMP_FF_TRECHO].dropna().loc[lambda s: s > 0].index.min()
        antes = t.loc[t.index < ini_ff].dropna(subset=["razao"]).razao.tail(24)
        depois = t.loc[t.index >= ini_ff].dropna(subset=["razao"])
        if parcial:
            depois = depois.drop(s_ag.index[-1], errors="ignore")
        if len(antes):
            diag.append(f"Antes do free flow por trecho (até {ini_ff - pd.DateOffset(months=1):%m/%Y}): concessionária = "
                        f"{_p(antes.min())} a {_p(antes.max())} da {ag} (mediana {_p(antes.median())}, últimos "
                        f"{len(antes)} meses).")
        if len(depois):
            ff_m = t.loc[depois.index, COMP_FF_TRECHO]
            diag.append(f"Desde {ini_ff:%m/%Y}: a {ag} soma de {_fmt_mi(ff_m.min())} a {_fmt_mi(ff_m.max())} de veíc. eq. "
                        f"por mês no free flow por trecho; a razão concessionária ÷ {ag} cai para {_p(depois.razao.min())} "
                        f"a {_p(depois.razao.max())}.")
            if len(antes):
                ref = antes.median()
                impl = ((depois.concessionaria - ref * depois.agencia_sem_ff_trecho) / ff_m).clip(lower=-1)
                diag.append("Fração implícita do free flow por trecho que aparece na série da concessionária (supondo nas "
                            f"praças convencionais a mesma razão de antes): {_p(impl.min(), 0)} a {_p(impl.max(), 0)}, "
                            f"mediana {_p(impl.median(), 0)}. Valor instável ou negativo indica que há outra diferença "
                            "além do free flow nesses meses.")
    else:
        r24 = comuns.razao.tail(24)
        if len(r24):
            diag.append(f"Últimos {len(r24)} meses com as duas séries: concessionária = {_p(r24.min())} a {_p(r24.max())} "
                        f"da {ag} (mediana {_p(r24.median())}).")
    if diag:
        st.markdown("**Diagnóstico (cálculo próprio):**\n" + "\n".join(f"- {x}" for x in diag))

    with st.expander("Notas metodológicas: por que as duas séries diferem"):
        for x in NOTAS_SPE.get(op, []):
            st.markdown(f"- {x}")
        if op in NOTAS_SPE:
            st.markdown("---")
        for x in NOTAS_GERAIS:
            st.markdown(f"- {x}")
        obs = div.obs.replace("", np.nan).dropna().unique()
        for x in obs:
            st.markdown(f"- **Nota da fonte:** {x}")
        url = div.sort_values("mes").url.iloc[-1] if "url" in div else ""
        st.caption(f"Fonte da concessionária: {div.fonte.iloc[0]} (última coleta {div.coletado_em.max()}); "
                   f"arquivo mais recente: {url}")

    with st.expander("Tabela mensal da conciliação"):
        out = t.drop(columns=[c for c in t.columns if t[c].isna().all()]).copy()
        out.index.name = "mes"
        out = out.reset_index()
        st.dataframe(out, hide_index=True, width="stretch",
                     column_config={"mes": st.column_config.DateColumn("Mês", format="MM/YYYY"),
                                    **{c: st.column_config.NumberColumn(format="percent") for c in out if c.startswith("razao")},
                                    **{c: st.column_config.NumberColumn(format="%.0f") for c in out
                                       if not c.startswith("razao") and c != "mes"}})
        baixar_botao(out, f"conciliacao_trafego_{op}")


def conciliar_tri(comp: pd.DataFrame, tri: pd.DataFrame) -> pd.DataFrame:
    """Tabela trimestral: agência (soma de 3 meses completos; último mês provavelmente incompleto fora) x concessionária
    (planilha trimestral), no total e por categoria, com razões (cálculo próprio)."""
    base = comp[comp.componente != COMP_ISENTO]
    m = base.groupby("mes").veic_eq.sum().sort_index()
    pc = base[base.categoria != "Total"].pivot_table(index="mes", columns="categoria", values="veic_eq", aggfunc="sum")
    if _parcial(m):
        m, pc = m.iloc[:-1], pc[pc.index < m.index[-1]]
    m = m.reindex(pd.date_range(m.index.min(), m.index.max(), freq="MS"))
    per = m.index.to_period("Q")
    q = pd.DataFrame({"agencia": m.groupby(per).sum(min_count=3), "n": m.groupby(per).count()})
    for c in ("Passeio", "Comercial"):
        if c in pc:
            x = pc[c].reindex(m.index)
            q[f"agencia_{c.lower()}"] = x.groupby(per).sum(min_count=3)
    q = q[q.n == 3].drop(columns="n")
    d = tri.set_index("tri")[["veic_eq", "veic_eq_leve", "veic_eq_pesado"]].rename(
        columns={"veic_eq": "concessionaria", "veic_eq_leve": "concessionaria_leves",
                 "veic_eq_pesado": "concessionaria_pesados"})
    t = q.join(d, how="outer").sort_index()
    t = t.reindex(pd.period_range(t.index.min(), t.index.max(), freq="Q"))
    t["razao"] = t.concessionaria / t.agencia
    if "agencia_passeio" in t:
        t["razao_leves"] = t.concessionaria_leves / t.agencia_passeio
    if "agencia_comercial" in t:
        t["razao_pesados"] = t.concessionaria_pesados / t.agencia_comercial
    return t


def meses_atipicos(comp: pd.DataFrame, lim=(0.7, 1.4)) -> pd.Series:
    """Meses da agência fora de 70%–140% da mediana móvel de 13 meses (centrada): prováveis falhas, atrasos ou
    lançamentos no mês errado na base da agência (heurística própria). Devolve a razão mês ÷ mediana."""
    m = comp[comp.componente != COMP_ISENTO].groupby("mes").veic_eq.sum().sort_index()
    if len(m) < 7:
        return pd.Series(dtype=float)
    med = m.rolling(13, center=True, min_periods=5).median()
    r = m / med
    return r[(r < lim[0]) | (r > lim[1])]


def _ltm_tri(c: pd.DataFrame) -> dict:
    """LTM (4 trimestres consecutivos com as duas séries) e crescimento a/a nas duas fontes."""
    out = {"ult": c.index[-1] if len(c) else None}
    j = c.tail(4)
    if len(j) == 4 and (j.index[-1] - j.index[0]).n == 3:
        out["ag"], out["cs"] = j.agencia.sum(), j.concessionaria.sum()
        ant = c[(c.index <= j.index[0] - 1) & (c.index >= j.index[0] - 4)]
        if len(ant) == 4:
            out["cr_ag"] = out["ag"] / ant.agencia.sum() - 1
            out["cr_cs"] = out["cs"] / ant.concessionaria.sum() - 1
    return out


def secao_comparativo_tri(op: str, nome: str, e_antt: pd.DataFrame, a_artesp: pd.DataFrame, layout,
                          baixar_botao) -> None:
    """Concessionária (só planilha trimestral, ex.: Arteris) x agência, por trimestre."""
    tri = ler_tri()
    tri = tri[tri.id_concessao == op] if not tri.empty else tri
    comp = componentes_agencia(op, e_antt, a_artesp)
    st.markdown("#### Concessionária × agência reguladora (trimestral)")
    if tri.empty or comp.empty:
        st.info("Sem as duas séries (concessionária e agência) para esta SPE.")
        return
    ag, grupo = comp.agencia.iloc[0], tri.grupo.iloc[0]
    t = conciliar_tri(comp, tri)
    st.caption(f"A {grupo} divulga o tráfego por SPE só por trimestre. Conciliação trimestre a trimestre entre a planilha "
               f"do RI da {grupo} e a soma dos três meses na base da {ag} (série usada no restante do app; só trimestres "
               "com os três meses, e o último mês fica fora se parecer incompleto). Razão = concessionária ÷ agência "
               "(cálculo próprio).")
    c = t.dropna(subset=["agencia", "concessionaria"])
    if c.empty:
        st.info("Sem trimestres em comum entre as duas fontes.")
        return
    k = _ltm_tri(c)
    rot = _rot_tri(k["ult"])
    cols = st.columns(5)
    cols[0].metric(f"LTM {ag} até {rot}", _fmt_mi(k.get("ag", np.nan)))
    cols[1].metric("LTM concessionária", _fmt_mi(k.get("cs", np.nan)))
    cols[2].metric("Concessionária ÷ agência (LTM)", _p(k.get("cs", np.nan) / k.get("ag", np.nan)))
    cols[3].metric(f"Crescimento LTM a/a — {ag}", _fmt_pct(k.get("cr_ag", np.nan)))
    cols[4].metric("Crescimento LTM a/a — concessionária", _fmt_pct(k.get("cr_cs", np.nan)),
                   help="Mesma janela de 4 trimestres nas duas fontes (só trimestres com as duas séries).")

    per = st.radio("Período", ["Últimos 12 trimestres", "Tudo"], horizontal=True, key=f"cmp_tri_per_{op}")
    tv = t if per == "Tudo" else t[t.index > t.index.max() - 12]
    tv = tv.dropna(subset=["agencia", "concessionaria"], how="all")
    x = [_rot_tri(p) for p in tv.index]
    c1, c2 = st.columns(2)
    fig = go.Figure([go.Bar(x=x, y=tv.agencia, name=f"{ag} (soma do trimestre)", marker_color="#9ecae1")])
    fig.add_trace(go.Scatter(x=x, y=tv.concessionaria, name=f"Concessionária ({grupo}, RI)", mode="lines+markers",
                             line=dict(width=3, color="#08306b")))
    fig.update_xaxes(type="category")
    c1.plotly_chart(layout(fig, f"Veíc. equivalentes por trimestre: {ag} × concessionária", h=420), width="stretch")
    fig = go.Figure([go.Scatter(x=x, y=tv.razao, name=f"Total ÷ {ag}", mode="lines+markers", line=dict(width=3))])
    for cc, nm, cor in (("razao_pesados", f"Pesados ÷ comercial {ag}", "#d62728"),
                        ("razao_leves", f"Leves ÷ passeio {ag}", "#2ca02c")):
        if cc in tv and tv[cc].notna().any():
            fig.add_trace(go.Scatter(x=x, y=tv[cc], name=nm, mode="lines", line=dict(width=1.5, color=cor)))
    fig.add_hline(y=1, line_dash="dot", line_color="gray")
    fig.update_xaxes(type="category")
    c2.plotly_chart(layout(fig, "Concessionária ÷ agência (1 = mesmo número)", h=420, pct=True), width="stretch")

    yoy = pd.DataFrame({ag: t.agencia / t.agencia.shift(4) - 1,
                        "Concessionária": t.concessionaria / t.concessionaria.shift(4) - 1}).loc[tv.index].dropna(how="all")
    if len(yoy):
        fig = go.Figure([go.Scatter(x=[_rot_tri(p) for p in yoy.index], y=yoy[cc], name=cc, mode="lines+markers",
                                    line=dict(width=3 if cc == "Concessionária" else 2)) for cc in yoy.columns])
        fig.add_hline(y=0, line_color="gray")
        fig.update_xaxes(type="category")
        st.plotly_chart(layout(fig, "Crescimento a/a por trimestre (mesmo trimestre do ano anterior) — as duas fontes",
                               h=360, pct=True), width="stretch")

    r8 = c.razao.tail(8)
    diag = [f"Últimos {len(r8)} trimestres com as duas séries: concessionária = {_p(r8.min())} a {_p(r8.max())} da {ag} "
            f"(mediana {_p(r8.median())})."]
    for cc, nm in (("razao_pesados", "pesados ÷ comercial"), ("razao_leves", "leves ÷ passeio")):
        if cc in c and c[cc].notna().any():
            rr = c[cc].dropna().tail(8)
            diag.append(f"{nm.capitalize()} da {ag}: {_p(rr.min())} a {_p(rr.max())} (mediana {_p(rr.median())}).")
    atip = meses_atipicos(comp)
    atip = atip[atip.index >= (c.index[0].to_timestamp() if len(c) else atip.index.min())]
    if len(atip):
        diag.append(f"Meses atípicos na base da {ag} (fora de 70%–140% da mediana móvel de 13 meses): "
                    + ", ".join(f"{i:%m/%Y} ({_p(v, 0)})" for i, v in atip.items())
                    + ". Os trimestres que contêm esses meses tendem a distorcer a razão: o mais provável é falha ou "
                      "lançamento no mês errado na base da agência, não diferença de metodologia.")
        q_at = sorted({_rot_tri(pd.Period(i, "Q")) for i in atip.index})
        ok = c[~c.index.isin([pd.Period(i, "Q") for i in atip.index])].razao.tail(8)
        if len(ok):
            diag.append(f"Sem esses trimestres ({', '.join(q_at)}), os últimos {len(ok)} trimestres ficam entre "
                        f"{_p(ok.min())} e {_p(ok.max())} da {ag} (mediana {_p(ok.median())}).")
    if ag == "ARTESP":
        diag.append("A ARTESP não abre por categoria nos dados usados pelo app: só a razão do total.")
    st.markdown("**Diagnóstico (cálculo próprio):**\n" + "\n".join(f"- {d}" for d in diag))

    with st.expander("Notas metodológicas: por que as duas séries diferem"):
        for nt in NOTAS_SPE.get(op, []) + NOTAS_GERAIS:
            st.markdown(f"- {nt}")
        st.caption(f"Fonte da concessionária: {tri.fonte.iloc[0]} (última coleta {tri.coletado_em.max()}); "
                   f"arquivo: {tri.url.iloc[-1]}")
    with st.expander("Tabela trimestral da conciliação"):
        out = t.drop(columns=[cc for cc in t.columns if t[cc].isna().all()]).copy()
        out.insert(0, "trimestre", [_rot_tri(p) for p in out.index])
        out = out.reset_index(drop=True)
        st.dataframe(out, hide_index=True, width="stretch",
                     column_config={**{cc: st.column_config.NumberColumn(format="percent") for cc in out
                                       if cc.startswith("razao")},
                                    **{cc: st.column_config.NumberColumn(format="%.0f") for cc in out
                                       if not cc.startswith("razao") and cc != "trimestre"}})
        baixar_botao(out, f"conciliacao_trafego_trimestral_{op}")


def resumo_todas(e_antt: pd.DataFrame, a_artesp: pd.DataFrame, nomes: dict) -> pd.DataFrame:
    """Uma linha por SPE com série da concessionária: LTM nas duas fontes e razão (cálculo próprio). SPEs só com
    planilha trimestral (Arteris) entram com LTM de 4 trimestres e razões dos últimos 8 trimestres."""
    d = ler()
    linhas = []
    for op in sorted(d.id_concessao.unique()) if not d.empty else []:
        comp = componentes_agencia(op, e_antt, a_artesp)
        if comp.empty:
            continue
        t = conciliar(comp, d[d.id_concessao == op])
        s_ag = t.agencia.dropna()
        c = t.dropna(subset=["agencia", "concessionaria"])
        if _parcial(s_ag) and len(c) and c.index[-1] == s_ag.index[-1]:
            c = c.iloc[:-1]
        if len(c) < 12:
            continue
        j = c.tail(12)
        ok12 = (j.index[-1] - j.index[0]).days < 340
        linhas.append({"SPE": nomes.get(op, op), "id": op, "Agência": comp.agencia.iloc[0],
                       "Último mês comum": c.index[-1],
                       "LTM agência": j.agencia.sum() if ok12 else np.nan,
                       "LTM concessionária": j.concessionaria.sum() if ok12 else np.nan,
                       "Concessionária ÷ agência (LTM)": j.concessionaria.sum() / j.agencia.sum() if ok12 else np.nan,
                       "Razão mín. 24m": c.razao.tail(24).min(), "Razão máx. 24m": c.razao.tail(24).max(),
                       "Free flow por trecho na agência": bool(COMP_FF_TRECHO in t and t[COMP_FF_TRECHO].fillna(0).sum() > 0),
                       "Base": "mensal"})
    tq = ler_tri()
    for op in sorted(set(tq.id_concessao) - set(d.id_concessao)) if not tq.empty else []:
        comp = componentes_agencia(op, e_antt, a_artesp)
        if comp.empty:
            continue
        t = conciliar_tri(comp, tq[tq.id_concessao == op])
        c = t.dropna(subset=["agencia", "concessionaria"])
        if len(c) < 4:
            continue
        k = _ltm_tri(c)
        linhas.append({"SPE": nomes.get(op, op), "id": op, "Agência": comp.agencia.iloc[0],
                       "Último mês comum": k["ult"].asfreq("M", "end").to_timestamp(),
                       "LTM agência": k.get("ag", np.nan), "LTM concessionária": k.get("cs", np.nan),
                       "Concessionária ÷ agência (LTM)": k.get("cs", np.nan) / k.get("ag", np.nan),
                       "Razão mín. 24m": c.razao.tail(8).min(), "Razão máx. 24m": c.razao.tail(8).max(),
                       "Free flow por trecho na agência": bool((comp.componente == COMP_FF_TRECHO).any()),
                       "Base": "trimestral"})
    return pd.DataFrame(linhas)
