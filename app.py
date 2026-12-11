"""BR Toll Roads Fin Data.

Fontes (todas públicas):
- Coletor pricediscoveryblog-ops/coletor-concessoes: branch `dados` (tráfego ANTT/ARTESP, praças, dados econômicos
  ANTT), branch `dados-financeiro` (DFP/ITR da CVM das SPEs, provisão de manutenção, debêntures SND/ANBIMA, acionistas
  do FRE) e `cadastro/` na main (cadastro mestre, prazos, acionistas e tráfego por curadoria — este último para as
  agências sem dados abertos de tráfego: AGEMS/MS, AGERGS/RS, AGER-MT/MT e ARSEPI/PI).
- Base de séries de juros e macro (repositório universo-setorial, saidas/ na main): ETTJ ANBIMA, macro
  (IPCA, PIB, PTAX) e, enquanto o bloco financeiro não roda, a base de debêntures como reserva.
Métricas calculadas aqui são marcadas como cálculo próprio.
"""
import io
import json
import os
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import pydeck as pdk
import requests
import streamlit as st


# --- Ajuste visual aplicado a TODOS os gráficos Plotly na hora de desenhar (st.plotly_chart / col.plotly_chart):
# (1) legenda horizontal que ficava abaixo do gráfico passa para logo acima da área do gráfico, liberando a base só para
#     os rótulos do eixo x (trimestres/LTM inclinados não ficam mais tampados);
# (2) títulos longos quebram em linhas (<br>) em vez de serem cortados; a margem superior é calculada para caber
#     título + legenda sem sobreposição.
_LIM_TIT = 50  # caracteres por linha de título (gráficos em meia largura têm ~450-550 px)


def _quebrar_titulo(txt: str, lim: int = _LIM_TIT) -> str:
    partes = []
    for bloco in str(txt).split("<br>"):
        linha, linhas = "", []
        for pal in bloco.split(" "):
            if linha and len(linha) + 1 + len(pal) > lim:
                linhas.append(linha)
                linha = pal
            else:
                linha = (linha + " " + pal) if linha else pal
        linhas.append(linha)
        partes.append("<br>".join(linhas))
    return "<br>".join(partes)


def _linhas_legenda(fig, larg: int = 420) -> int:
    """Estimativa conservadora (largura ~420 px) de quantas linhas a legenda horizontal ocupa. O Plotly alinha os itens
    em colunas de largura igual (a do maior item), então itens por linha = largura ÷ maior item."""
    vistos, itens = set(), []
    for t in fig.data:
        n = str(t.name) if t.name else ""
        if n and t.showlegend is not False and n not in vistos:
            vistos.add(n)
            itens.append(48 + 6.5 * len(n))
    if not itens:
        return 0
    por_linha = max(1, int(larg // max(itens)))
    return -(-len(itens) // por_linha)


def _ajustar_fig(fig):
    try:
        lay = fig.layout
        tit = lay.title.text if lay.title is not None else None
        if tit and len(tit) > _LIM_TIT and "<br>" not in tit:
            tit = _quebrar_titulo(tit)
            fig.update_layout(title_text=tit)
        n_tit = (tit.count("<br>") + 1) if tit else 0
        leg = lay.legend
        mover_leg = leg.orientation == "h" and leg.y is not None and leg.y < 0 and leg.yref != "container"
        if not mover_leg and n_tit <= 1:
            return fig
        n_leg = _linhas_legenda(fig) if mover_leg else 0
        h0 = lay.height or 450
        h = h0 + 21 * n_leg + 22 * max(n_tit - 1, 0)
        t_px = 8 + 22 * n_tit + 21 * n_leg + 8
        upd = dict(height=h, margin=dict(t=max(t_px, lay.margin.t or 0)))
        if n_tit:  # título centrado numa posição fixa em pixels a partir do topo (multilinha não é cortado)
            upd["title"] = dict(yref="container", y=1 - (8 + 11 * n_tit) / h, yanchor="middle", automargin=False)
        if mover_leg:
            upd["legend"] = dict(y=1.0, yanchor="bottom", x=0, xanchor="left", yref="paper")
            upd["margin"]["b"] = max(lay.margin.b or 0, 10)
        fig.update_layout(**upd)
    except Exception:
        pass
    return fig


# Instalação refeita a cada execução (o Streamlit Cloud aplica push sem reiniciar o processo): o wrapper chama sempre
# a versão mais recente de _ajustar_fig e o plotly_chart ORIGINAL do Streamlit, sem empilhar wrappers.
from streamlit.delta_generator import DeltaGenerator as _DG

if getattr(st, "_pd_pc_original", None) is None:
    _pc_atual = _DG.plotly_chart
    if getattr(_pc_atual, "__name__", "") == "_plotly_chart_ajustado":  # versão anterior já instalada no processo
        _pc_atual = _pc_atual.__globals__["_pc_original"]
    st._pd_pc_original = _pc_atual
st._pd_ajustar_fig = _ajustar_fig


def _plotly_chart_ajustado(self, figure_or_data, *args, **kwargs):
    if hasattr(figure_or_data, "update_layout") and hasattr(figure_or_data, "layout"):
        st._pd_ajustar_fig(figure_or_data)
    return st._pd_pc_original(self, figure_or_data, *args, **kwargs)


_DG.plotly_chart = _plotly_chart_ajustado
st.plotly_chart = lambda figure_or_data, *a, **k: _plotly_chart_ajustado(st._main, figure_or_data, *a, **k)
st._pd_graficos_ajustados = True

import macro_aba
import pipeline_fin
import mef_spe
import manual_aba
import resultados_aba
import trafego_divulgado
import importlib

# o Streamlit Cloud recarrega o app.py a cada commit, mas mantém em memória os módulos importados: sem o reload, um
# commit que muda app.py e um módulo ao mesmo tempo roda o app.py novo com o módulo antigo (AttributeError)
for _mod in (macro_aba, pipeline_fin, mef_spe, manual_aba, resultados_aba, trafego_divulgado):
    importlib.reload(_mod)

st.set_page_config(page_title="BR Toll Roads Fin Data", page_icon="🛣️", layout="wide")
RAW = "https://raw.githubusercontent.com/pricediscoveryblog-ops/"
BASE = os.environ.get("DADOS_BASE", RAW + "coletor-concessoes/dados/")
BASE_FIN = os.environ.get("DADOS_FIN", RAW + "coletor-concessoes/dados-financeiro/")
BASE_CAD = os.environ.get("DADOS_CAD", RAW + "coletor-concessoes/main/cadastro/")
BASE_PDS = os.environ.get("DADOS_PDS", RAW + "universo-setorial/main/saidas/")
BASE_SOB = os.environ.get("DADOS_SOB", RAW + "coletor-concessoes/dados-soberano/")
REGIOES = {"N": "Norte", "NE": "Nordeste", "CO": "Centro-Oeste", "SE": "Sudeste", "S": "Sul"}
REGIAO_POR_UF = {"AC": "N", "AM": "N", "AP": "N", "PA": "N", "RO": "N", "RR": "N", "TO": "N", "AL": "NE", "BA": "NE",
                 "CE": "NE", "MA": "NE", "PB": "NE", "PE": "NE", "PI": "NE", "RN": "NE", "SE": "NE", "DF": "CO",
                 "GO": "CO", "MS": "CO", "MT": "CO", "ES": "SE", "MG": "SE", "RJ": "SE", "SP": "SE", "PR": "S",
                 "RS": "S", "SC": "S"}
PALETA = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22",
          "#17becf", "#393b79", "#ad494a", "#637939", "#8c6d31", "#7b4173", "#3182bd"]
SEM_GRUPO = "(não identificado)"
TTL = 6 * 3600


# ================================================================== leitura
def _ler_arquivo(url: str, tipo: str, **kw) -> pd.DataFrame:
    try:
        return pd.read_parquet(url) if tipo == "parquet" else pd.read_csv(url, **kw)
    except Exception:  # noqa: BLE001
        return pd.DataFrame()


@st.cache_data(ttl=TTL, show_spinner="Carregando dados…")
def ler(nome: str) -> pd.DataFrame:
    return _ler_arquivo(BASE + nome + ".parquet", "parquet")


@st.cache_data(ttl=TTL, show_spinner="Carregando dados financeiros…")
def ler_fin(nome: str) -> pd.DataFrame:
    return _ler_arquivo(BASE_FIN + nome + ".parquet", "parquet")


@st.cache_data(ttl=TTL, show_spinner=False)
def ler_soberano() -> pd.DataFrame:
    """Taxas diárias do Tesouro Direto (NTN-B/NTN-B Principal = IPCA; LTN/NTN-F = PRÉ) desde 2004 — coletor-concessoes."""
    s = _ler_arquivo(BASE_SOB + "soberano_td.parquet", "parquet")
    if not s.empty:
        s["data"], s["vencimento"] = pd.to_datetime(s["data"]), pd.to_datetime(s["vencimento"])
    return s


@st.cache_data(ttl=TTL)
def ler_cadastro() -> pd.DataFrame:
    c = _ler_arquivo(BASE_CAD + "concessoes.csv", "csv", sep=";", dtype=str, keep_default_na=False)
    if c.empty:                         # reserva: cópia publicada pelo coletor
        c = ler("cadastro")
    for col in ("cnpj", "lat", "lon"):
        if col not in c:
            c[col] = ""
    c["regiao"] = c["uf_principal"].map(REGIAO_POR_UF).fillna("")
    c["grupo"] = c["grupo"].replace("", SEM_GRUPO)
    return c


@st.cache_data(ttl=TTL)
def ler_acionistas_curadoria() -> pd.DataFrame:
    return _ler_arquivo(BASE_CAD + "acionistas.csv", "csv", sep=";", dtype=str, keep_default_na=False)


@st.cache_data(ttl=TTL)
def ler_trafego_curadoria() -> pd.DataFrame:
    """Tráfego mensal por praça das agências estaduais sem dados abertos (AGEMS/MS e AGERGS/RS): curadoria em
    cadastro/trafego_curadoria.csv do coletor (id;praca;mes;veic_eq;veic_total;veic_pesado;fonte;obs), preenchida a
    partir dos relatórios da agência (ex.: RETOF mensal no SIA da AGERGS) ou das demonstrações das SPEs."""
    c = _ler_arquivo(BASE_CAD + "trafego_curadoria.csv", "csv", sep=";", dtype=str, keep_default_na=False)
    if c.empty or "id" not in c:
        return pd.DataFrame()
    c = c[c["id"].str.strip() != ""].copy()
    c["mes"] = pd.to_datetime(c["mes"].str.strip(), errors="coerce").dt.to_period("M").dt.to_timestamp()
    for col in ("veic_eq", "veic_total", "veic_pesado"):
        v = c[col].astype(str).str.strip() if col in c else pd.Series("", index=c.index)
        br = v.str.contains(",", regex=False)          # '1.234,5' (BR) ou '1234.5'
        v = v.where(~br, v.str.replace(".", "", regex=False).str.replace(",", ".", regex=False))
        c[col] = pd.to_numeric(v.replace("", None), errors="coerce")
    c = c[c.mes.notna() & c.veic_eq.notna()]
    if c.empty:
        return pd.DataFrame()
    c["veic_total"] = c.veic_total.fillna(c.veic_eq)
    c["veic_pesado"] = c.veic_pesado.fillna(0.0)
    c["fonte"] = c["fonte"].replace("", "curadoria")
    g = c.groupby(["id", "praca", "mes", "fonte"], as_index=False)[["veic_eq", "veic_total", "veic_pesado"]].sum()
    return g.rename(columns={"id": "id_concessao"})


@st.cache_data(ttl=TTL)
def ler_prazos() -> pd.DataFrame:
    """Prazos contratuais (curadoria em cadastro/prazos.csv do coletor: ANTT, ARTESP e Agência Minas/FRE)."""
    p = _ler_arquivo(BASE_CAD + "prazos.csv", "csv", sep=";", dtype=str, keep_default_na=False)
    if p.empty:
        return p
    for c_ in ("inicio_concessao", "inicio_prazo_vigente", "termino_contratual"):
        p[c_] = pd.to_datetime(p[c_].replace("", None), errors="coerce")
    p["prazo_anos"] = pd.to_numeric(p["prazo_anos"], errors="coerce")
    return p


@st.cache_data(ttl=TTL, show_spinner=False)
def pasta_pds(sub: str, arquivos: tuple) -> str:
    """Baixa as séries de macro/juros para uma pasta local (o módulo macro_aba lê arquivos)."""
    pasta = Path(tempfile.gettempdir()) / f"pds_{sub}"
    pasta.mkdir(parents=True, exist_ok=True)
    for a in arquivos:
        url = BASE_PDS + f"{sub}/{a}"
        try:
            if url.startswith("http"):
                r = requests.get(url, timeout=60)
                if r.status_code == 200:
                    (pasta / a).write_bytes(r.content)
            elif Path(url).exists():
                (pasta / a).write_bytes(Path(url).read_bytes())
        except Exception:  # noqa: BLE001
            pass
    return str(pasta)


def pasta_macro() -> Path:
    return Path(pasta_pds("macro", tuple(macro_aba.ARQS)))


@st.cache_data(ttl=TTL)
def carregar_juros() -> pd.DataFrame:
    p = Path(pasta_pds("juros", ("parametros.csv",)))
    return pd.read_csv(p / "parametros.csv", parse_dates=["data"]) if (p / "parametros.csv").exists() else pd.DataFrame()


URL_UF = "https://raw.githubusercontent.com/codeforgermany/click_that_hood/main/public/data/brazil-states.geojson"


@st.cache_data(ttl=7 * 24 * 3600, show_spinner=False)
def estados_geojson() -> tuple[dict | None, pd.DataFrame]:
    """Divisas estaduais (GeoJSON público dos estados do Brasil, projeto click_that_hood), simplificadas aqui
    (1 a cada 6 vértices, 3 casas decimais) para o mapa carregar rápido. Retorna o GeoJSON e o ponto do rótulo
    (sigla) de cada estado = média dos vértices do maior polígono."""
    try:
        g = requests.get(URL_UF, timeout=60).json()
    except Exception:  # noqa: BLE001
        return None, pd.DataFrame()

    def anel(r):
        pts = r[::6]
        if len(pts) < 4:
            pts = r
        pts = [[round(x, 3), round(y, 3)] for x, y in pts[:-1]] + [[round(r[0][0], 3), round(r[0][1], 3)]]
        return pts
    feats, rot = [], []
    for f in g.get("features", []):
        geo = f["geometry"]
        polys = [geo["coordinates"]] if geo["type"] == "Polygon" else geo["coordinates"]
        polys = [[anel(r) for r in p] for p in polys]
        maior = max(polys, key=lambda p: len(p[0]))[0]
        sigla = f["properties"].get("sigla", "")
        rot.append({"sigla": sigla, "lon": float(np.mean([x for x, _ in maior])), "lat": float(np.mean([y for _, y in maior]))})
        feats.append({"type": "Feature", "properties": {"sigla": sigla},
                      "geometry": {"type": "MultiPolygon", "coordinates": polys}})
    return {"type": "FeatureCollection", "features": feats}, pd.DataFrame(rot)


ARQ_TRACADOS = Path(__file__).resolve().parent / "geo" / "tracados.geojson"
# Ressalvas de traçado por SPE: aparecem no tooltip da linha e numa nota abaixo do mapa quando a SPE está no filtro
NOTA_TRACADO = {
    "M-VLIB": "Via Liberdade: BR-356 pelos km do Ministério dos Transportes; MG-262 (km 0–72,8) e MG-329 (km 100,5–134,5) "
              "atribuídas pelos nomes de local da base do DER-MG — cálculo próprio, a validar no contrato.",
    "M-TRI": "EPR Triângulo: só as BRs delegadas (BR-452 e BR-365); as estaduais do lote (MG-427, MG-190, CMG-452, "
             "CMG-462, LMG-782/798/812) ainda não têm traçado — faltam os km de cada trecho no contrato.",
}


@st.cache_data(ttl=TTL, show_spinner=False)
def tracados_oficiais(versao: tuple = ()) -> tuple[pd.DataFrame, str]:
    """Traçado de cada concessão (geo/tracados.geojson, gerado por scripts/gerar_tracados.py): federais = km dos
    trechos concedidos da ANTT cortados sobre a geometria do SNV/DNIT; SP = KMZ por lote da ARTESP; contratos
    encerrados e BRs delegadas a MG pelos critérios de geo/complementos_tracados.csv. Uma linha por polilinha."""
    try:
        g = json.loads(ARQ_TRACADOS.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return pd.DataFrame(), ""
    linhas = []
    for f in g.get("features", []):
        p = f["properties"]
        if p.get("km_ini") is not None:
            trecho = f"{p['rodovia']}/{p['uf']} km {p['km_ini']:,.1f}–{p['km_fim']:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")
        else:
            trecho = f"{p['rodovia']}/{p['uf']}"
        if p.get("preliminar"):
            trecho += " — traçado preliminar (OpenStreetMap, cálculo próprio)"
        for c in f["geometry"]["coordinates"]:
            linhas.append({"id_concessao": p["id_concessao"], "path": c, "trecho": trecho, "fonte": p.get("fonte", "")})
    return pd.DataFrame(linhas), str(g.get("snv", ""))


def _km_polilinha(c) -> float:
    """Extensão de uma polilinha [[lon, lat], ...] em km (haversine)."""
    a = np.radians(np.asarray(c, dtype=float))
    if len(a) < 2:
        return 0.0
    dlon, dlat = np.diff(a[:, 0]), np.diff(a[:, 1])
    h = np.sin(dlat / 2) ** 2 + np.cos(a[:-1, 1]) * np.cos(a[1:, 1]) * np.sin(dlon / 2) ** 2
    return float((2 * 6371.0 * np.arcsin(np.sqrt(h))).sum())


@st.cache_data(ttl=TTL, show_spinner=False)
def trechos_tracado(versao: tuple = ()) -> pd.DataFrame:
    """Uma linha por trecho (feature) de geo/tracados.geojson: rodovia, UF, km do contrato, km medido na geometria."""
    try:
        g = json.loads(ARQ_TRACADOS.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return pd.DataFrame()
    linhas = []
    for f in g.get("features", []):
        p = f["properties"]
        linhas.append({"id_concessao": p["id_concessao"], "rodovia": p.get("rodovia"), "uf": p.get("uf"),
                       "km_ini": p.get("km_ini"), "km_fim": p.get("km_fim"),
                       "km_geo": sum(_km_polilinha(c) for c in f["geometry"]["coordinates"]),
                       "fonte": p.get("fonte", "")})
    return pd.DataFrame(linhas)


# ---- pipeline de leilões de NOVAS concessões (ANTT "Novos projetos de concessão" + ARTESP/SPI-SP): cadastro em
# geo/pipeline_leiloes.csv, traçado em geo/pipeline.geojson (scripts/gerar_pipeline.py, workflow pipeline.yml)
ARQ_PIPE_GEO = Path(__file__).resolve().parent / "geo" / "pipeline.geojson"
ARQ_PIPE_CAD = Path(__file__).resolve().parent / "geo" / "pipeline_leiloes.csv"
ARQ_PIPE_MON = Path(__file__).resolve().parent / "geo" / "pipeline_monitor.json"
PIPE_STATUS = {"edital": "Pipeline edital", "estudo": "Pipeline estudo"}
# cor do miolo da linha (as duas levam contorno branco, para não confundir com as cores dos grupos)
PIPE_COR = {"Pipeline edital": "#FFD400", "Pipeline estudo": "#FF00FF"}


@st.cache_data(ttl=TTL, show_spinner=False)
def pipeline_leiloes(versao: tuple = ()) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """(cadastro dos lotes, uma linha por polilinha do traçado, leitura mais recente da página da ANTT)."""
    try:
        cad_p = pd.read_csv(ARQ_PIPE_CAD, sep=";", dtype=str, keep_default_na=False)
    except Exception:  # noqa: BLE001
        return pd.DataFrame(), pd.DataFrame(), {}
    # lote com leilão realizado sai do pipeline e fica só na aba "Resultados dos leilões" (resultados_aba)
    cad_p = cad_p[~cad_p.id_pipeline.isin(resultados_aba.ids_leiloados())].copy()
    cad_p["data"] = pd.to_datetime(cad_p.data_leilao, errors="coerce")
    cad_p["status_rot"] = cad_p.status.map(PIPE_STATUS).fillna("Pipeline estudo")
    linhas = []
    try:
        g = json.loads(ARQ_PIPE_GEO.read_text(encoding="utf-8"))
        for f in g.get("features", []):
            p = f["properties"]
            if p.get("km_ini") is not None:
                trecho = f"{p['rodovia']}/{p['uf']} km {p['km_ini']:,.1f}–{p['km_fim']:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")
            else:
                trecho = f"{p['rodovia']}/{p['uf']}"
            if p.get("preliminar"):
                trecho += " — traçado preliminar (OpenStreetMap, cálculo próprio)"
            for c in f["geometry"]["coordinates"]:
                linhas.append({"id_pipeline": p["id_concessao"], "path": c, "trecho": trecho})
    except Exception:  # noqa: BLE001
        pass
    try:
        mon = json.loads(ARQ_PIPE_MON.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        mon = {}
    return cad_p, pd.DataFrame(linhas), mon


@st.cache_data(ttl=TTL)
def trafego_mensal() -> pd.DataFrame:
    """Base única praça x mês: veículos equivalentes pagantes, total de veículos e pesados."""
    partes = []
    e = ler("trafego_equivalente")
    if not e.empty:
        e = e[e.id_concessao != ""].copy()
        tipo = e.tipo_veiculo.str.upper()
        e["veic_pesado"] = np.where(tipo.str.startswith("COMERCIAL"), e.volume, 0.0)
        g = e.groupby(["id_concessao", "praca", "mes"], as_index=False).agg(
            veic_eq=("veic_eq", "sum"), veic_total=("volume", "sum"), veic_pesado=("veic_pesado", "sum"))
        g["fonte"] = "ANTT"
        partes.append(g)
    a = ler("trafego_artesp")
    if not a.empty:
        a = a[(a.id_concessao != "") & a.pagante].copy()
        a["veic_total"] = a.veic_leve + a.veic_pesado + a.veic_moto
        g = a.groupby(["id_concessao", "praca", "mes"], as_index=False).agg(
            veic_eq=("veic_eq", "sum"), veic_total=("veic_total", "sum"), veic_pesado=("veic_pesado", "sum"))
        g["fonte"] = "ARTESP"
        partes.append(g)
    c = ler_trafego_curadoria()
    if not c.empty:
        partes.append(c)
    t = pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()
    if not t.empty:
        t["mes"] = pd.to_datetime(t["mes"])
    return t


@st.cache_data(ttl=TTL, show_spinner=False)
def ltm_por_spe(ate: str | None = None) -> pd.DataFrame:
    """Veíc. equivalentes em 12 meses acumulados: linhas = mês (calendário completo), colunas = SPE. Mês sem dado
    publicado fica vazio e derruba as somas de 12 meses que o contêm (não completa lacuna). `ate` = mês de referência
    escolhido na barra lateral (AAAA-MM-DD): meses posteriores ficam fora."""
    t = trafego_mensal()
    if ate:
        t = t[t.mes <= pd.Timestamp(ate)]
    if t.empty:
        return pd.DataFrame()
    p = t.groupby(["mes", "id_concessao"]).veic_eq.sum().unstack()
    p = p.reindex(pd.date_range(p.index.min(), p.index.max(), freq="MS"))
    return p.rolling(12, min_periods=12).sum()


@st.cache_data(ttl=TTL, show_spinner=False)
def series_trafego(ate: str | None = None) -> dict:
    """Séries mensais por SPE (colunas) dos indicadores de tráfego da aba Comparar, no calendário completo (mês sem
    dado derruba as somas de 12 meses que o contêm). `ate` = mês de referência da barra lateral."""
    t = trafego_mensal()
    if ate:
        t = t[t.mes <= pd.Timestamp(ate)]
    if t.empty:
        return {}
    p = t.groupby(["mes", "id_concessao"])[["veic_eq", "veic_total", "veic_pesado"]].sum()
    meses = pd.date_range(p.index.get_level_values(0).min(), p.index.get_level_values(0).max(), freq="MS")
    w = {c_: p[c_].unstack().reindex(meses).rolling(12, min_periods=12).sum() for c_ in ("veic_eq", "veic_total", "veic_pesado")}
    L = w["veic_eq"]
    return {"veic_eq_ltm": L,
            "cresc_ltm": L / L.shift(12).where(L.shift(12) > 0) - 1,
            "cagr_3a": (L / L.shift(36).where(L.shift(36) > 0)) ** (1 / 3) - 1,
            "pct_pesados": w["veic_pesado"] / w["veic_total"].where(w["veic_total"] > 0)}


def pracas_mensal(t: pd.DataFrame) -> pd.DataFrame:
    """Veíc. eq. por praça (colunas) e mês (calendário completo). Em mês com dado da SPE, praça sem número = 0 (ainda
    não existia ou foi desativada/renomeada); mês sem nenhum dado da SPE fica vazio."""
    p = t.groupby(["mes", "praca"]).veic_eq.sum().unstack()
    p = p.reindex(pd.date_range(p.index.min(), p.index.max(), freq="MS"))
    tem = p.notna().any(axis=1)
    p.loc[tem] = p.loc[tem].fillna(0.0)
    return p


def agrupar_pracas(p: pd.DataFrame, ordem: pd.Series, n: int) -> pd.DataFrame:
    """Mantém as n praças com maior valor em `ordem` e soma o resto em 'Outras praças'."""
    top = list(ordem.sort_values(ascending=False).index[:n])
    resto = [c_ for c_ in p.columns if c_ not in top]
    out = p[top].copy()
    if resto:
        out["Outras praças"] = p[resto].sum(axis=1, min_count=1)
    return out


MODOS_CRESC = {
    "ltm_aa": "LTM a/a (12 meses acumulados vs os 12 anteriores)",
    "ltm_bz": "LTM base zero (acumulado desde o início do prazo)",
    "mes_aa": "Mensal a/a (mês vs mesmo mês do ano anterior)",
    "mes_mm": "Mensal m/m (mês vs mês anterior)",
}


def serie_aberta(ti: pd.DataFrame, t_all: pd.DataFrame) -> bool:
    """A série da SPE vai até o último mês publicado pela fonte (ANTT/ARTESP)? Se parou antes, o contrato acabou (ou
    a SPE deixou de publicar) e o último mês costuma ser parcial."""
    if ti.empty:
        return True
    f_ = ti.fonte.iloc[0]
    return ti.mes.max() >= t_all.loc[t_all.fonte == f_, "mes"].max()


def cresc_pracas(pm: pd.DataFrame, modo: str, mesmas: bool, mes_base=None,
                 aberta: bool = True) -> tuple[pd.DataFrame, dict]:
    """Crescimento do tráfego de uma SPE a partir da matriz praça x mês (`pracas_mensal`).
    modo: ltm_aa / ltm_bz (base = `mes_base`) / mes_aa / mes_mm. Com `mesmas`, só entram as praças com tráfego nas duas
    pontas da comparação (no LTM: os 12 meses completos com tráfego nas duas janelas), de modo que praça nova, desativada
    ou renomeada não infla nem derruba o crescimento; o 1º e o último mês de cada praça (entrada e saída, quase sempre
    meses parciais) também ficam fora. `aberta` = a série da SPE continua no último mês publicado pela fonte (aí o
    último mês da série não conta como saída). Devolve (mês: nivel, cresc, n_comp, n_fora) e as partes por praça."""
    prox = pm.shift(-1) > 0
    if aberta and len(pm):
        prox.iloc[-1] = True                    # último mês publicado: ainda não dá para saber se a praça saiu
    cheio = (pm > 0) & (pm.shift(1) > 0) & prox   # nem 1º nem último mês da praça (entrada/saída costumam ser parciais)
    if modo.startswith("ltm"):
        cur = pm.rolling(12, min_periods=12).sum()
        act = cheio.astype(float).rolling(12, min_periods=12).sum().eq(12)
    else:
        cur, act = pm, cheio
    if modo == "ltm_bz":
        mb = pd.Timestamp(mes_base) if mes_base is not None else None
        if mb is None or mb not in cur.index:
            bas = pd.DataFrame(np.nan, index=cur.index, columns=cur.columns)
            act_b = pd.DataFrame(False, index=cur.index, columns=cur.columns)
        else:
            bas = pd.DataFrame(np.tile(cur.loc[mb].values, (len(cur), 1)), index=cur.index, columns=cur.columns)
            act_b = pd.DataFrame(np.tile(act.loc[mb].values, (len(cur), 1)), index=cur.index, columns=cur.columns)
    else:
        k = 1 if modo == "mes_mm" else 12
        bas, act_b = cur.shift(k), act.shift(k, fill_value=False)
    tem = cur.notna() & bas.notna()
    mask = (act & act_b & tem) if mesmas else tem
    num = cur.where(mask).sum(axis=1, min_count=1)
    den = bas.where(mask).sum(axis=1, min_count=1)
    res = pd.DataFrame({"nivel": cur.sum(axis=1, min_count=1),
                        "cresc": (num / den.where(den > 0) - 1).replace([np.inf, -np.inf], np.nan),
                        "n_comp": mask.sum(axis=1),
                        "n_fora": ((act | act_b) & tem & ~mask).sum(axis=1)})
    return res, {"cur": cur, "bas": bas, "mask": mask, "den": den}


@st.cache_data(ttl=TTL, show_spinner=False)
def cresc_por_spe(modo: str, mesmas: bool, ate: str | None = None, mes_base: str | None = None) -> pd.DataFrame:
    """Crescimento (mesma medida de `cresc_pracas`) de todas as SPEs: linhas = mês, colunas = SPE."""
    t = trafego_mensal()
    if ate:
        t = t[t.mes <= pd.Timestamp(ate)]
    out = {i: cresc_pracas(pracas_mensal(ti), modo, mesmas, mes_base, serie_aberta(ti, t))[0].cresc
           for i, ti in t.groupby("id_concessao")}
    return pd.DataFrame(out).sort_index() if out else pd.DataFrame()


def eixo_mensal(fig) -> None:
    """Eixo x de datas mensais: rótulos mm/aaaa, um rótulo por mês/trimestre/semestre/ano conforme o prazo, e corte
    do trecho inicial sem nenhum dado (ex.: primeiros 12 meses de uma comparação a/a)."""
    xs = []
    for tr in fig.data:
        if tr.x is None or tr.y is None:
            continue
        for x_, y_ in zip(tr.x, tr.y):
            if y_ is not None and not (isinstance(y_, float) and np.isnan(y_)):
                xs.append(pd.Timestamp(x_))
    if not xs:
        return
    x0, x1 = min(xs), max(xs)
    n = (x1.year - x0.year) * 12 + x1.month - x0.month + 1
    dt = "M1" if n <= 15 else "M3" if n <= 40 else "M6" if n <= 84 else "M12"
    fig.update_xaxes(type="date", tickformat="%m/%Y", hoverformat="%m/%Y", dtick=dt, tick0=f"{x0.year}-01-01",
                     range=[x0 - pd.Timedelta(days=20), x1 + pd.Timedelta(days=20)])


def nz(s):
    return s.fillna(0.0)


def div(a, b):
    a, b = pd.to_numeric(a, errors="coerce"), pd.to_numeric(b, errors="coerce")
    return (a / b.where(b > 0)).replace([np.inf, -np.inf], np.nan)


# ================================================================== financeiro (cálculo próprio)
@st.cache_data(ttl=TTL, show_spinner="Calculando métricas financeiras…")
def financeiro(cad: pd.DataFrame, traf: pd.DataFrame) -> pd.DataFrame:
    """Uma linha por SPE (id do cadastro) x período, com as métricas ajustadas de concessão.
    Receita líquida ajustada = receita líquida sem a receita de construção (feito no coletor, ICPC 01).
    EBITDA ajustado = EBITDA (EBIT + D&A, sem margem de construção) + constituição da provisão de manutenção.
    EBITDA ajustado pós-arrendamento = EBITDA ajustado − pagamentos de arrendamento (principal + juros, DFC)."""
    f = ler_fin("financeiro_spe")
    if f.empty:
        return f
    f = f.assign(id=f["ids"].astype(str).str.split("|")).explode("id")
    f = f[f["id"].isin(cad["id"])].copy()
    f["dt_fim"] = pd.to_datetime(f["dt_fim"])
    for c in ("prov_manut_constituicao", "prov_manut_avp", "prov_manut_pago_dfc", "prov_manut_saldo", "capex_manut",
              "divida_cp", "divida_lp", "pagamento_arrendamento", "ir_csll_pagos", "servico_divida_pago", "juros_pagos",
              "capex_organico", "capex_total", "clientes", "fornecedores", "cpv", "fco", "fco_reportado"):
        if c not in f:
            f[c] = np.nan
    if "capex_manut_aprox" not in f:
        f["capex_manut_aprox"] = False
    f["receita_aj"] = f["receita"]
    f["ebitda_aj"] = f["ebitda"] + nz(f["prov_manut_constituicao"])
    f["ebitda_aj_pos_arrend"] = f["ebitda_aj"] - nz(f["pagamento_arrendamento"])
    f["margem_ebitda_aj"] = div(f["ebitda_aj"], f["receita_aj"])
    f["margem_ebitda_aj_pos_arrend"] = div(f["ebitda_aj_pos_arrend"], f["receita_aj"])
    f["capex"] = f["capex_organico"]
    # FCO comparável (sem juros e dividendos pagos/recebidos classificados no FCO) menos os
    # pagamentos de arrendamento (principal + juros), para comparar com o EBITDA ajustado pós-arrendamento
    f["fco_comp_pos_arrend"] = f["fco"] - nz(f["pagamento_arrendamento"])
    f["conversao_fco"] = div(f["fco_comp_pos_arrend"], f["ebitda_aj_pos_arrend"])
    # ICSD em duas fórmulas (cálculo próprio):
    #  (1) regra geral: (EBITDA aj. pós-arrend. − IR/CS pagos − capex manut.) ÷ (juros + principal da dívida, DFC)
    #  (2) arrendamento no denominador: (EBITDA aj. − IR/CS pagos − capex manut.) ÷ (juros + principal da dívida +
    #      todos os pagamentos de arrendamento). Quando a DFC só traz uma linha que mistura dívida e arrendamento,
    #      só a fórmula (2) é calculável, com a linha mista no lugar de dívida + arrendamento.
    if "servico_div_arrend_misto" not in f:
        f["servico_div_arrend_misto"] = np.nan
    serv_ok = f["servico_divida_pago"].fillna(0) > 0
    f["icsd_base_mista"] = ~serv_ok & (f["servico_div_arrend_misto"].fillna(0) > 0)
    f["servico_icsd"] = f["servico_divida_pago"]
    f["servico_icsd_arr"] = (f["servico_divida_pago"] + nz(f["pagamento_arrendamento"])).where(
        ~f["icsd_base_mista"], f["servico_div_arrend_misto"] + nz(f["pagamento_arrendamento"]))
    f["cfads"] = f["ebitda_aj_pos_arrend"] - nz(f["ir_csll_pagos"]) - nz(f["capex_manut"])
    f["cfads_sem_manut"] = f["ebitda_aj_pos_arrend"] - nz(f["ir_csll_pagos"])
    f["cfads_arr"] = f["ebitda_aj"] - nz(f["ir_csll_pagos"]) - nz(f["capex_manut"])
    f["cfads_arr_sem_manut"] = f["ebitda_aj"] - nz(f["ir_csll_pagos"])
    f["icsd"] = div(f["cfads"], f["servico_icsd"])
    f["icsd_sem_manut"] = div(f["cfads_sem_manut"], f["servico_icsd"])
    f["icsd_arr"] = div(f["cfads_arr"], f["servico_icsd_arr"])
    f["icsd_arr_sem_manut"] = div(f["cfads_arr_sem_manut"], f["servico_icsd_arr"])
    f["divida_bruta"] = f["divida_bruta_ex_arrend"]
    f["divida_liquida"] = f["div_liq_sem_arrend"]
    f["divida_liquida_ifrs16"] = f["div_liq_com_arrend"]
    fluxo12 = f["tipo"].isin(["anual", "ltm"])
    f["dl_ebitda_aj_ifrs16"] = div(f["divida_liquida_ifrs16"], f["ebitda_aj"]).where(fluxo12)
    f["dl_ebitda_aj_pre_ifrs16"] = div(f["divida_liquida"], f["ebitda_aj_pos_arrend"]).where(fluxo12)
    dias = np.where(f["tipo"] == "trimestral", 91.25, 365.0)
    f["pmr_dias"] = div(f["clientes"], f["receita_aj"]) * dias
    f["pmp_dias"] = div(f["fornecedores"], f["cpv"]) * dias
    f["ciclo_financeiro_dias"] = f["pmr_dias"] - f["pmp_dias"]
    f["pct_divida_cp"] = div(f["divida_cp"], f["divida_cp"].fillna(0) + f["divida_lp"].fillna(0))
    # custo implícito da dívida: juros pagos em 12 meses ÷ dívida bruta média (fim e um ano antes)
    f = f.sort_values(["id", "tipo", "dt_fim"])
    ant = f[["id", "dt_fim", "divida_bruta"]].drop_duplicates(["id", "dt_fim"]).copy()
    ant["dt_fim"] = ant["dt_fim"] + pd.DateOffset(years=1)
    f = pd.merge_asof(f.sort_values("dt_fim"), ant.rename(columns={"divida_bruta": "divida_bruta_ano_ant"}).sort_values("dt_fim"),
                      on="dt_fim", by="id", tolerance=pd.Timedelta(days=20), direction="nearest")
    f["custo_implicito"] = div(f["juros_pagos"], (f["divida_bruta"] + f["divida_bruta_ano_ant"].fillna(f["divida_bruta"])) / 2).where(fluxo12)
    # tráfego do mesmo período (12 meses até a data de fim; trimestre: 3 meses)
    if not traf.empty:
        mens = traf.groupby(["id_concessao", "mes"]).veic_eq.sum()
        veq = []
        for i, d, t in zip(f["id"], f["dt_fim"], f["tipo"]):
            if i not in mens.index.get_level_values(0):
                veq.append(np.nan)
                continue
            s = mens.loc[i]
            n = 3 if t == "trimestral" else 12
            fim = pd.Timestamp(d.year, d.month, 1)
            jan = s[(s.index > fim - pd.DateOffset(months=n)) & (s.index <= fim)]
            veq.append(jan.sum() if len(jan) == n else np.nan)
        f["veic_eq"] = veq
    else:
        f["veic_eq"] = np.nan
    km = f["id"].map(pd.to_numeric(cad.set_index("id")["km_cadastro"], errors="coerce"))
    f["km"] = km
    f["tarifa_media"] = div(f["receita_aj"] * 1e6, f["veic_eq"])
    f["capex_por_veq"] = div(f["capex"] * 1e6, f["veic_eq"])
    f["capex_manut_por_veq"] = div(f["capex_manut"] * 1e6, f["veic_eq"])
    f["capex_por_km"] = div(f["capex"], km)
    f["capex_manut_por_km"] = div(f["capex_manut"], km)
    f["ebitda_aj_por_km"] = div(f["ebitda_aj"], km)
    f["receita_aj_por_km"] = div(f["receita_aj"], km)
    f["ebitda_aj_por_veq"] = div(f["ebitda_aj"] * 1e6, f["veic_eq"])
    info = cad.set_index("id")
    for c in ("nome", "grupo", "regiao", "uf_principal", "agencia"):
        f[c] = f["id"].map(info[c])
    f["regiao_nome"] = f["regiao"].map(REGIOES)
    return f.sort_values(["id", "tipo", "dt_fim"]).reset_index(drop=True)


# ================================================================== juros (ETTJ ANBIMA, Svensson)
def svensson(t, b1, b2, b3, b4, l1, l2):
    """Taxa (fração a.a., base 252) da ETTJ ANBIMA no prazo t (anos = dias úteis ÷ 252)."""
    t = np.asarray(t, dtype=float)
    a = (1 - np.exp(-l1 * t)) / (l1 * t)
    c = (1 - np.exp(-l2 * t)) / (l2 * t)
    return b1 + b2 * a + b3 * (a - np.exp(-l1 * t)) + b4 * (c - np.exp(-l2 * t))


def curva_juros(pj: pd.DataFrame, d, tipo_c: str, anos) -> np.ndarray:
    linha = {c: r for c, r in pj[pj["data"] == d].set_index("curva").iterrows()}

    def taxa(nome):
        if nome not in linha:
            return np.full(len(np.atleast_1d(anos)), np.nan)
        r = linha[nome]
        return svensson(anos, r["b1"], r["b2"], r["b3"], r["b4"], r["l1"], r["l2"])
    if tipo_c == "pre":
        return taxa("PREFIXADOS")
    if tipo_c == "ipca":
        return taxa("IPCA")
    return (1 + taxa("PREFIXADOS")) / (1 + taxa("IPCA")) - 1


def classe_indexador(ind) -> str:
    u = str(ind or "").strip().upper()
    return "CDI" if u.startswith("DI") else "IPCA" if u.startswith("IPCA") else "PRÉ" if u.startswith("PR") else "Outros"


def pct_di_para_spread(pct, cdi):
    d = (1 + cdi) ** (1 / 252) - 1
    return (1 + d * pct / 100) ** 252 / (1 + cdi) - 1


def rotulo_remuneracao(r) -> str:
    ind, pct, tx = str(r.get("indice") or "").strip(), r.get("percentual_indice"), r.get("taxa_emissao")
    if ind.upper().startswith("DI") and pd.notna(pct) and pct not in (0, 100) and (pd.isna(tx) or tx == 0):
        return f"{pct:g}% DI"
    if pd.notna(tx) and tx != 0:
        return f"{ind} + {tx:g}%".replace(".", ",")
    return ind or "-"


def soberano_na_emissao(d: pd.DataFrame, sob: pd.DataFrame | None) -> pd.DataFrame:
    """Soberano na data de emissão de cada debênture (IPCA+: taxa real das NTN-B; prefixada: LTN/NTN-F), interpolado
    linearmente no prazo original da debênture (vencimento − emissão) entre os títulos do Tesouro Direto daquele dia
    (taxa constante fora da faixa de vencimentos). Usa o último dia com taxa até a data de emissão (máx. 10 dias antes)."""
    out = pd.DataFrame({"prazo_emissao_anos": np.nan, "data_soberano_emissao": pd.NaT, "soberano_emissao": np.nan},
                       index=d.index)
    emis = pd.to_datetime(d.get("data_emissao"), errors="coerce") if "data_emissao" in d else pd.Series(pd.NaT, index=d.index)
    out["prazo_emissao_anos"] = (d["vencimento"] - emis).dt.days / 365.25
    if sob is None or sob.empty:
        return out
    for cl in ("IPCA", "PRÉ"):
        s = sob[sob["classe"] == cl]
        if s.empty:
            continue
        por_dia = {k: g for k, g in s.groupby("data")}
        dias = np.array(sorted(por_dia), dtype="datetime64[ns]")
        for i in d.index[(d["classe"] == cl) & emis.notna() & (out["prazo_emissao_anos"] > 0)]:
            de = np.datetime64(emis[i], "ns")
            j = np.searchsorted(dias, de, side="right") - 1
            if j < 0 or (de - dias[j]) > np.timedelta64(10, "D"):
                continue
            g = por_dia[pd.Timestamp(dias[j])]
            t = ((g["vencimento"] - pd.Timestamp(dias[j])).dt.days / 365.25).to_numpy(float)
            y = g["taxa"].to_numpy(float)
            o = np.argsort(t)
            out.at[i, "soberano_emissao"] = float(np.interp(out.at[i, "prazo_emissao_anos"], t[o], y[o]))
            out.at[i, "data_soberano_emissao"] = pd.Timestamp(dias[j])
    return out


def custo_debentures(dd: pd.DataFrame, pj: pd.DataFrame, sob_hist: pd.DataFrame | None = None) -> pd.DataFrame:
    """Custo contratado (emissão) e de mercado (taxa indicativa ANBIMA) de cada debênture e o soberano no mesmo
    prazo (ETTJ ANBIMA). Convenção (CDI: spread sobre o CDI; IPCA: taxa real;
    PRÉ: nominal). nominal_* = custo nominal equivalente com a curva de hoje."""
    d = dd.copy()
    d["vencimento"] = pd.to_datetime(d["vencimento"], errors="coerce")
    d["classe"] = d["indice"].map(classe_indexador)
    hoje = pd.Timestamp.today().normalize()
    venc_anos = ((d["vencimento"] - hoje).dt.days / 365.25).clip(lower=1 / 12)
    dur = pd.to_numeric(d.get("duration_anos"), errors="coerce")
    tem_dur = dur.notna() & (dur > 0)
    d["prazo_anos"] = dur.where(tem_dur, venc_anos)
    pre = real = np.full(len(d), np.nan)
    if not pj.empty and len(d):
        datas = sorted(pj["data"].unique())
        ref = pd.to_datetime(d.get("data_anbima"), errors="coerce").max() if "data_anbima" in d else pd.NaT
        cand = [x for x in datas if pd.isna(ref) or pd.Timestamp(x) <= ref]
        dt_c = pd.Timestamp(cand[-1] if cand else datas[-1])
        t = d["prazo_anos"].to_numpy(float)
        pre, real = curva_juros(pj, dt_c, "pre", t), curva_juros(pj, dt_c, "ipca", t)
    d["curva_pre"], d["curva_real"] = pre * 100, real * 100
    impl = pd.Series((1 + pre) / (1 + real) - 1, index=d.index)
    cl = d["classe"]
    pct = pd.to_numeric(d["percentual_indice"], errors="coerce")
    tx = pd.to_numeric(d["taxa_emissao"], errors="coerce")
    mkt = pd.to_numeric(d.get("taxa_indicativa"), errors="coerce")
    ic = d["indice_correcao"].fillna("").astype(str) if "indice_correcao" in d else pd.Series("", index=d.index)
    cdi = pd.Series(pre, index=d.index)
    eh_cdi = cl == "CDI"
    eh_pct = eh_cdi & pct.notna() & ~pct.isin([0, 100]) & (tx.isna() | (tx == 0))
    mkt_pct = eh_cdi & ic.str.contains(r"%\s*(?:do\s+)?DI", case=False, regex=True)
    contr = tx.where(~cl.isin(["IPCA", "PRÉ"]) | (tx != 0))
    contr = contr.where(~eh_pct, pct_di_para_spread(pct, cdi) * 100)
    merc = mkt.where(~mkt_pct, pct_di_para_spread(mkt, cdi) * 100)
    d["taxa_contratada"] = contr.where(cl != "Outros")
    d["taxa_mercado"] = merc.where(cl != "Outros")
    sob = pd.Series(np.nan, index=d.index).mask(cl == "IPCA", d["curva_real"]).mask(cl == "PRÉ", d["curva_pre"])
    d["soberano"] = sob
    d["spread_mercado"] = (d["taxa_mercado"] - sob).where(~eh_cdi, d["taxa_mercado"])
    d["spread_emissao"] = (d["taxa_contratada"] - sob).where(~eh_cdi, d["taxa_contratada"])
    d["taxa_suspeita"] = cl.isin(["IPCA", "PRÉ"]) & ((d["spread_emissao"] < -5) | (d["taxa_contratada"] < 0))
    # spread na emissão: mesma taxa da escritura contra o soberano da DATA DE EMISSÃO (Tesouro Direto), no prazo original
    se = soberano_na_emissao(d, sob_hist)
    d["prazo_emissao_anos"], d["data_soberano_emissao"], d["soberano_emissao"] = (
        se["prazo_emissao_anos"], se["data_soberano_emissao"], se["soberano_emissao"])
    d["spread_na_emissao"] = (d["taxa_contratada"] - d["soberano_emissao"]).where(~eh_cdi, d["taxa_contratada"])

    def nominal(taxa):
        s = pd.Series(np.nan, index=d.index)
        s = s.mask(eh_cdi, ((1 + cdi) * (1 + taxa / 100) - 1) * 100)
        s = s.mask(cl == "IPCA", ((1 + taxa / 100) * (1 + impl) - 1) * 100)
        return s.mask(cl == "PRÉ", taxa)
    d["nominal_emissao"] = nominal(d["taxa_contratada"]).where(~d["taxa_suspeita"])
    d["nominal_mercado"] = nominal(d["taxa_mercado"])
    d["pre_no_prazo"] = d["curva_pre"]
    d["spread_nominal_emissao"] = d["nominal_emissao"] - d["pre_no_prazo"]
    d["spread_nominal_mercado"] = d["nominal_mercado"] - d["pre_no_prazo"]
    d["remuneracao"] = d.apply(rotulo_remuneracao, axis=1)
    return d


def media_pond(v, w):
    v, w = pd.to_numeric(v, errors="coerce"), pd.to_numeric(w, errors="coerce")
    ok = v.notna() & w.notna() & (w > 0)
    return float((v[ok] * w[ok]).sum() / w[ok].sum()) if ok.any() else np.nan


def resumo_custo(d: pd.DataFrame) -> pd.DataFrame:
    linhas = []
    rot = {"CDI": "CDI+", "IPCA": "IPCA+", "PRÉ": "Prefixada", "Outros": "Outros"}
    for c in ["CDI", "IPCA", "PRÉ", "Outros", "Total"]:
        g = d if c == "Total" else d[d["classe"] == c]
        if g.empty:
            continue
        ok, m = g[~g["taxa_suspeita"]], g[g["taxa_mercado"].notna()]
        linhas.append({"Indexador": "Total (nominal equivalente)" if c == "Total" else rot[c], "Qtde": len(g),
                       "Saldo (R$ mm)": g["saldo_rs_mm"].sum(), "Prazo médio (anos)": media_pond(g["prazo_anos"], g["saldo_rs_mm"]),
                       "Emissão (% a.a., conv. do índice)": np.nan if c == "Total" else media_pond(ok["taxa_contratada"], ok["saldo_rs_mm"]),
                       "Mercado (% a.a., conv. do índice)": np.nan if c == "Total" else media_pond(m["taxa_mercado"], m["saldo_rs_mm"]),
                       "Spread emissão s/ soberano atual (p.p.)": np.nan if c == "Total" else media_pond(ok["spread_emissao"], ok["saldo_rs_mm"]),
                       "Spread emissão s/ soberano na emissão (p.p.)": np.nan if c == "Total" else media_pond(ok["spread_na_emissao"], ok["saldo_rs_mm"]),
                       "% do saldo com soberano na emissão": np.nan if c in ("Total", "CDI") else (
                           ok.loc[ok["spread_na_emissao"].notna(), "saldo_rs_mm"].sum() / ok["saldo_rs_mm"].sum()
                           if ok["saldo_rs_mm"].sum() else np.nan),
                       "Spread mercado s/ soberano (p.p.)": np.nan if c == "Total" else media_pond(m["spread_mercado"], m["saldo_rs_mm"]),
                       "Custo nominal emissão (% a.a.)": media_pond(ok["nominal_emissao"], ok["saldo_rs_mm"]),
                       "Custo nominal mercado (% a.a.)": media_pond(m["nominal_mercado"], m["saldo_rs_mm"]),
                       "Spread nominal emissão s/ pré (p.p.)": media_pond(ok["spread_nominal_emissao"], ok["saldo_rs_mm"]),
                       "Spread nominal mercado s/ pré (p.p.)": media_pond(m["spread_nominal_mercado"], m["saldo_rs_mm"]),
                       "% do saldo com preço ANBIMA": m["saldo_rs_mm"].sum() / g["saldo_rs_mm"].sum() if g["saldo_rs_mm"].sum() else np.nan})
    return pd.DataFrame(linhas)


@st.cache_data(ttl=TTL, show_spinner=False)
def debentures(cad: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    """Debêntures das SPEs: coletor (SND + ANBIMA, todas as SPEs com CNPJ) ou, na falta, a base de reserva de
    debêntures (só SPEs de grupos listados)."""
    d, fonte = ler_fin("debentures_spe"), "coletor-concessoes (SND + ANBIMA)"
    spe = ler_fin("spe_cvm")
    mapa = {}
    for tab in (spe, cad):
        if not tab.empty and "cnpj" in tab:
            for i, c in zip(tab["id"], tab["cnpj"].astype(str)):
                if c and c != "nan":
                    mapa.setdefault(c.zfill(14), set()).add(i)
    if d.empty:
        d = _ler_arquivo(BASE_PDS + "dividas/debentures.csv.gz", "csv", dtype={"cnpj_emissor": str, "cnpj_grupo": str})
        fonte = "base de reserva (SND + ANBIMA; só SPEs de grupos listados)"
        if d.empty:
            return d, ""
        d["cnpj_emissor"] = d["cnpj_emissor"].astype(str).str.zfill(14)
        d = d[d["cnpj_emissor"].isin(mapa)].copy()
        d["ids"] = d["cnpj_emissor"].map(lambda c: "|".join(sorted(mapa[c])))
    d = d.assign(id=d["ids"].astype(str).str.split("|")).explode("id")
    d = d[d["id"].isin(cad["id"])]
    return d, fonte


def motivo_sem_icsd(r) -> tuple[str, str]:
    """(motivo, detalhe do período) quando o ICSD fica vazio — diagnóstico próprio sobre os campos DFC/BP da CVM."""
    if pd.isna(r.get("ebitda")):
        return "EBITDA não calculado (DRE/DFC do período incompleta)", ""
    div_b, serv, misto = r.get("divida_bruta"), r.get("servico_divida_pago"), r.get("servico_div_arrend_misto")
    if pd.isna(serv) or serv == 0:
        if pd.isna(div_b) or div_b <= 0:
            return "SPE sem dívida no balanço, não há serviço da dívida a cobrir", ""
        if pd.notna(misto) and misto != 0:
            return ("a DFC paga dívida e arrendamento numa única linha, então a regra geral (arrendamento fora do "
                    "numerador) não é calculável; só a fórmula com arrendamento no denominador aparece"), f"linha mista {fmt_mm(misto)}, dívida {fmt_mm(div_b)}"
        return ("juros e principal pagos não aparecem na DFC: compatível com carência e juros capitalizados, ou linha "
                "com nome não reconhecido pelo coletor (conferir a DFC na CVM)"), f"dívida {fmt_mm(div_b)}"
    if serv < 0:
        return "serviço da dívida com sinal inesperado na DFC", ""
    return "dado insuficiente no período", ""


# ================================================================== estrutura societária (esquema)
def _n(s_) -> str:
    import unicodedata
    return unicodedata.normalize("NFKD", str(s_)).encode("ascii", "ignore").decode().lower()


def _rot(t: str, largura: int = 28) -> str:
    import textwrap
    return "\\n".join(textwrap.wrap(str(t).replace('"', "'"), largura)) or "?"


def esquema_societario(op: str, info, ac: pd.DataFrame, fre: pd.DataFrame, bruto: pd.DataFrame, niveis: int = 3,
                       pct_min: float = 1.0) -> tuple[str, str]:
    """DOT (graphviz) de quem investe em quem: acionistas -> SPE, em níveis quando o FRE traz a cadeia de controle.
    Fontes: Formulário de Referência (posição acionária, item 15.1; colunas de ID do acionista e do acionista
    relacionado) e a curadoria do cadastro. Linhas 'Ações Tesouraria'/'Outros' e participações zeradas ficam de fora."""
    arestas, nota = [], []
    b = pd.DataFrame()
    if not bruto.empty and "ids" not in bruto:
        cnpjs = set(fre["cnpj"]) if len(fre) else set()
        b = bruto[bruto["_cnpj"].isin(cnpjs)].copy() if "_cnpj" in bruto and cnpjs else pd.DataFrame()
    if len(b):
        col = lambda *ps, ex=(): next((c for c in b.columns if all(p in _n(c) for p in ps)  # noqa: E731
                                       and not any(x in _n(c) for x in ex)), None)
        c_nome = col("acionista", ex=("cpf", "cnpj", "tipo", "id", "controlador", "residente", "relacion", "acordo"))
        c_id = col("id", "acionista", ex=("relacion",))
        c_pai = col("relacion")
        c_pct = col("percentual", "total")
        c_ctrl = col("controlador")
        if c_nome and c_id and c_pai and c_pct:
            b["pct"] = pd.to_numeric(b[c_pct].str.replace(",", "."), errors="coerce")
            b = b[~b[c_nome].map(_n).str.contains(r"tesouraria|^outros$", regex=True) & (b["pct"].fillna(0) > 0)]
            if "ano_fre" in b:
                b = b[b["ano_fre"] == b["ano_fre"].max()]
            nomes_id = dict(zip(b[c_id].astype(str), b[c_nome]))
            pai_de = {str(i): str(p_).strip() for i, p_ in zip(b[c_id], b[c_pai])}

            def nivel(i, k=0):
                p_ = pai_de.get(i, "")
                return 1 if p_ in ("", "nan", "None") or p_ not in pai_de or k > 10 else 1 + nivel(p_, k + 1)
            b["_nv"] = [nivel(str(i)) for i in b[c_id]]
            incluidos: set[str] = set()
            for _, r in b.sort_values("_nv").iterrows():
                i = str(r[c_id])
                nv = r["_nv"]
                pai_id = pai_de.get(i, "")
                if nv > niveis or (r["pct"] < pct_min and nv > 1) or (nv > 1 and pai_id not in incluidos):
                    continue
                incluidos.add(i)
                destino = nomes_id.get(pai_id)
                arestas.append((r[c_nome], destino or info["nome"], r["pct"],
                                str(r[c_ctrl]).upper().startswith("S") if c_ctrl else False))
            nota.append("Formulário de Referência (posição acionária, cadeia de controle informada pela SPE)")
    if not arestas and len(fre):
        f2 = fre[~fre.acionista.map(_n).str.contains(r"tesouraria|^outros$", regex=True) & (fre.participacao_pct.fillna(0) > 0)]
        for _, r in f2.iterrows():
            arestas.append((r.acionista, info["nome"], r.participacao_pct, str(r.controlador).upper().startswith("S")))
        nota.append("Formulário de Referência (posição acionária; sem a ligação entre níveis, todos aparecem ligados à SPE — "
                    "inclui acionistas dos controladores)")
    if len(ac):
        for _, r in ac.iterrows():
            pct = pd.to_numeric(r.get("participacao_pct"), errors="coerce")
            if not any(_n(a_[0]) == _n(r.acionista) for a_ in arestas):
                arestas.append((r.acionista, info["nome"], pct, "control" in _n(r.get("papel", ""))))
        nota.append("curadoria do cadastro (marcados 'validar' sem documento)")
    if not arestas:
        return "", ""
    cor_g = COR_GRUPO.get(info["grupo"], "#1f77b4")
    linhas = ['digraph G {', 'rankdir=TB; bgcolor="transparent"; nodesep=0.25; ranksep=0.45;',
              'node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=10, color="#888888", '
              'fillcolor="#F4F4F4", fontcolor="#222222"];', 'edge [color="#888888", fontname="Helvetica", fontsize=9, fontcolor="#555555"];',
              f'"{_rot(info["nome"])}" [fillcolor="{cor_g}", fontcolor="white", penwidth=2, fontsize=12];']
    vistos = set()
    for orig, dest, pct, ctrl in arestas:
        o, d_ = _rot(orig), _rot(dest)
        if (o, d_) in vistos or o == d_:
            continue
        vistos.add((o, d_))
        if ctrl:
            linhas.append(f'"{o}" [color="{cor_g}", penwidth=2];')
        lab = f'{pct:.1f}%'.replace(".", ",") if pd.notna(pct) else "?"
        linhas.append(f'"{o}" -> "{d_}" [label="{lab}"{", penwidth=2" if ctrl else ""}];')
    linhas.append(f'labelloc="t"; label="Grupo: {_rot(info["grupo"], 60)}"; fontname="Helvetica"; fontsize=11;')
    linhas.append("}")
    return "\n".join(linhas), ("Fonte: " + "; ".join(nota) + ". Setas = participação no capital total; borda grossa = "
                               "controlador. Esquema montado aqui (cálculo próprio).")


# ================================================================== tráfego (cálculo próprio)
def metricas(cad: pd.DataFrame, traf: pd.DataFrame) -> pd.DataFrame:
    mens = traf.groupby(["id_concessao", "mes"], as_index=False)[["veic_eq", "veic_total", "veic_pesado"]].sum()
    linhas = []
    for idc, g in mens.groupby("id_concessao"):
        g = g.sort_values("mes").set_index("mes")
        ult = g.index.max()
        ltm = g.loc[g.index > ult - pd.DateOffset(months=12)]
        ant = g.loc[(g.index > ult - pd.DateOffset(months=24)) & (g.index <= ult - pd.DateOffset(months=12))]
        ltm3 = g.loc[(g.index > ult - pd.DateOffset(months=48)) & (g.index <= ult - pd.DateOffset(months=36))]
        completo = len(ltm) == 12
        eq = ltm.veic_eq.sum()
        cresc = eq / ant.veic_eq.sum() - 1 if completo and len(ant) == 12 and ant.veic_eq.sum() > 0 else np.nan
        cagr3 = (eq / ltm3.veic_eq.sum()) ** (1 / 3) - 1 if completo and len(ltm3) == 12 and ltm3.veic_eq.sum() > 0 else np.nan
        tp = traf[traf.id_concessao == idc]
        j1 = tp[tp.mes > ult - pd.DateOffset(months=12)]
        j0 = tp[(tp.mes > ult - pd.DateOffset(months=24)) & (tp.mes <= ult - pd.DateOffset(months=12))]
        ok1 = j1.groupby("praca").mes.nunique().loc[lambda s: s == 12].index
        ok0 = j0.groupby("praca").mes.nunique().loc[lambda s: s == 12].index
        comuns = ok1.intersection(ok0)
        base0 = j0[j0.praca.isin(comuns)].veic_eq.sum()
        cresc_mp = j1[j1.praca.isin(comuns)].veic_eq.sum() / base0 - 1 if len(comuns) and base0 > 0 else np.nan
        anual = g.veic_eq.groupby(g.index.year).agg(["sum", "count"])
        anual = anual[anual["count"] == 12]["sum"]
        pior = anual.pct_change().min() if len(anual) > 1 else np.nan
        linhas.append({"id_concessao": idc, "ultimo_mes": ult, "meses_ltm": len(ltm),
                       "veic_eq_ltm": eq if completo else np.nan, "cresc_ltm": cresc,
                       "cresc_ltm_mesmas_pracas": cresc_mp,
                       "pracas_novas_ltm": len(set(j1.praca) - set(j0.praca)) if len(j0) else np.nan,
                       "cagr_3a": cagr3,
                       "pct_pesados": ltm.veic_pesado.sum() / ltm.veic_total.sum() if ltm.veic_total.sum() else np.nan,
                       "pior_queda_anual": pior})
    m = cad.merge(pd.DataFrame(linhas), left_on="id", right_on="id_concessao", how="left")
    km = pd.to_numeric(m.km_cadastro, errors="coerce")
    m["vdm_eq_por_km"] = m.veic_eq_ltm / 365 / km
    m["regiao_nome"] = m.regiao.map(REGIOES)
    return m


def anual_antt(nome: str) -> pd.DataFrame:
    d = ler(nome)
    if d.empty:
        return d
    return d[d.id_concessao != ""].groupby(["id_concessao", "ano"], as_index=False)["valor"].sum()


# ================================================================== utilidades de tela
def excel_bytes(abas: dict) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for nome, df in abas.items():
            df.to_excel(w, sheet_name=str(nome)[:31], index=False)
    return buf.getvalue()


def baixar_botao(df: pd.DataFrame, nome: str) -> None:
    c1, c2 = st.columns(2)
    c1.download_button("Baixar CSV", df.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig"), f"{nome}.csv",
                       key=f"csv_{nome}")
    c2.download_button("Baixar XLSX", excel_bytes({"dados": df}), f"{nome}.xlsx", key=f"xlsx_{nome}")


def legenda(cores: dict, titulo: str = "Grupos") -> None:
    chips = "".join(f'<span style="display:inline-flex;align-items:center;margin:2px 12px 2px 0;font-size:0.85rem">'
                    f'<span style="width:12px;height:12px;border-radius:50%;background:{c};display:inline-block;'
                    f'margin-right:6px"></span>{g}</span>' for g, c in cores.items())
    st.markdown(f"<div><b>{titulo}:</b> {chips}</div>", unsafe_allow_html=True)


def hex_rgb(h: str) -> list[int]:
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


def fmt_mm(v) -> str:
    return "-" if pd.isna(v) else f"R$ {v:,.0f} mm".replace(",", ".")


def fmt_pct(v, casas=1) -> str:
    return "-" if pd.isna(v) else f"{v * 100:.{casas}f}%".replace(".", ",")


def fmt_anos(v) -> str:
    return "-" if v is None or pd.isna(v) else f"{v:,.1f} anos".replace(".", ",")


def fmt_data_prazo(d, precisao="dia") -> str:
    if d is None or pd.isna(d):
        return "-"
    return f"{d:%m/%Y}" if precisao == "mês" else f"{d:%d/%m/%Y}"


def tabela_prazos(cad_: pd.DataFrame, fin_: pd.DataFrame, hoje: pd.Timestamp) -> pd.DataFrame:
    """Uma linha por contrato do cadastro: datas, tempo restante (anos) e EBITDA aj. do último exercício (peso)."""
    pz = ler_prazos()
    base = cad_[["id", "nome", "grupo", "agencia", "regiao_nome"]].copy() if "regiao_nome" in cad_ else cad_[["id", "nome", "grupo", "agencia"]].copy()
    if pz.empty:
        return base.assign(situacao="", anos_restantes=np.nan, vigente=False)
    t_ = base.merge(pz, on="id", how="left")
    t_["inicio_prazo"] = t_.inicio_prazo_vigente.fillna(t_.inicio_concessao)
    t_["vigente"] = (t_.situacao == "vigente") & t_.termino_contratual.notna() & (t_.termino_contratual > hoje)
    t_["anos_restantes"] = np.where(t_.vigente, (t_.termino_contratual - hoje).dt.days / 365.25,
                                    np.where(t_.situacao.isin(["encerrado", "sucedida"]), 0.0, np.nan))
    dur = (t_.termino_contratual - t_.inicio_prazo).dt.days
    t_["pct_decorrido"] = ((hoje - t_.inicio_prazo).dt.days / dur.where(dur > 0)).clip(0, 1)
    if not fin_.empty:
        ua_ = fin_[fin_.tipo == "anual"].sort_values("exercicio").groupby("id").tail(1)[["id", "exercicio", "ebitda_aj"]]
        t_ = t_.merge(ua_.rename(columns={"exercicio": "exercicio_ebitda"}), on="id", how="left")
    else:
        t_["exercicio_ebitda"], t_["ebitda_aj"] = np.nan, np.nan
    return t_


def medias_prazo(t_: pd.DataFrame) -> dict:
    """Média simples e ponderada pelo EBITDA aj. (só EBITDA > 0) do tempo restante dos contratos vigentes em t_."""
    v = t_[t_.vigente]
    w = v.ebitda_aj.where(v.ebitda_aj > 0)
    ok = w.notna()
    return {"n": len(v), "simples": v.anos_restantes.mean() if len(v) else np.nan,
            "ponderada": float(np.average(v.anos_restantes[ok], weights=w[ok])) if ok.any() else np.nan,
            "n_pond": int(ok.sum())}


def layout(fig, titulo, h=360, pct=False, x=False):
    fig.update_layout(title=titulo, height=h, legend=dict(orientation="h", y=-0.22), margin=dict(t=45, b=10, l=10, r=10))
    if pct:
        fig.update_yaxes(tickformat=".0%")
    if x:
        fig.update_xaxes(type="category")
    return fig


def periodo_rotulo(df: pd.DataFrame) -> pd.Series:
    return np.where(df["tipo"] == "anual", df["exercicio"].astype(str), df["periodo"].astype(str))


ROT = {"veic_eq": "Veículos equivalentes", "receita_aj": "Receita líquida ajustada (R$ mm)",
       "ebitda_aj": "EBITDA ajustado (R$ mm)", "ebitda_aj_pos_arrend": "EBITDA ajustado pós-arrendamento (R$ mm)",
       "divida_bruta": "Dívida bruta (R$ mm)", "divida_liquida": "Dívida líquida (R$ mm)",
       "capex": "Capex (R$ mm)", "capex_manut": "Capex de manutenção (R$ mm)",
       "margem_ebitda_aj": "Margem EBITDA ajustada", "icsd": "ICSD (1) regra geral, com capex de manutenção",
       "icsd_arr": "ICSD (2) arrend. no denominador, com capex de manutenção",
       "icsd_arr_sem_manut": "ICSD (2) arrend. no denominador, sem provisão",
       "icsd_sem_manut": "ICSD (1) regra geral, sem provisão", "dl_ebitda_aj_ifrs16": "DL c/ arrend. ÷ EBITDA aj.",
       "dl_ebitda_aj_pre_ifrs16": "DL s/ arrend. ÷ EBITDA aj. pós-arrend.", "custo_implicito": "Custo implícito da dívida",
       "capex_por_veq": "Capex por veíc. eq. (R$)", "capex_manut_por_veq": "Capex manut. por veíc. eq. (R$)",
       "capex_por_km": "Capex por km (R$ mm)", "capex_manut_por_km": "Capex manut. por km (R$ mm)",
       "tarifa_media": "Tarifa média por veíc. eq. (R$)", "ebitda_aj_por_km": "EBITDA aj. por km (R$ mm)",
       "receita_aj_por_km": "Receita líquida aj. por km (R$ mm)",
       "ebitda_aj_por_veq": "EBITDA aj. por veíc. eq. (R$)",
       "pmr_dias": "PMR (dias)", "pmp_dias": "PMP (dias)", "ciclo_financeiro_dias": "Ciclo financeiro (dias)",
       "pct_divida_cp": "% da dívida no curto prazo", "fco_comp_pos_arrend": "FCO comparável pós-arrendamento (R$ mm)",
       "conversao_fco": "Conversão: FCO comp. pós-arrend. ÷ EBITDA aj. pós-arrend.", "veic_eq_ltm": "Veíc. eq. LTM", "cresc_ltm": "Crescimento LTM",
       "cresc_ltm_mesmas_pracas": "Crescimento LTM (mesmas praças)",
       "cresc_mes_aa_mp": "Crescimento mensal a/a (mesmas praças)", "cresc_mes_mm_mp": "Crescimento mensal m/m (mesmas praças)",
       "cagr_3a": "CAGR 3 anos", "pct_pesados": "% pesados",
       "vdm_eq_por_km": "VDM eq. por km", "pior_queda_anual": "Pior queda anual", "pracas_novas_ltm": "Praças novas LTM",
       "pct_prazo_restante": "% do prazo contratual a transcorrer", "anos_restantes": "Anos de contrato a transcorrer"}
CRESC_MP = {"cresc_mes_aa_mp": "mes_aa", "cresc_mes_mm_mp": "mes_mm"}   # crescimento mensal por mesmas praças
CRESC_H = {"cresc_ltm", "cagr_3a", *CRESC_MP}                              # séries de crescimento (sem base 100; linha no zero)
PCT = {"margem_ebitda_aj", "custo_implicito", "pct_divida_cp", "cresc_ltm", "cresc_ltm_mesmas_pracas", "cagr_3a",
       "cresc_mes_aa_mp", "cresc_mes_mm_mp",
       "pct_pesados", "pior_queda_anual", "margem_ebitda_aj_pos_arrend", "conversao_fco",
       "pct_prazo_restante"}


# ================================================================== dados
cad = ler_cadastro()
# leilão realizado: SPE provisória no grupo do vencedor (nova concessão) ou contrato vigente no grupo do vencedor
# (otimização), com aviso de homologação pendente, até o cadastro do coletor ser atualizado (resultados_aba)
cad, AVISO_LEILAO, SPE_LEILAO = resultados_aba.aplicar_no_cadastro(cad, REGIAO_POR_UF)
traf_total = trafego_mensal()
if cad.empty or traf_total.empty:
    st.error("Não foi possível carregar os dados do coletor. Tente novamente em alguns minutos.")
    st.stop()
fin = financeiro(cad, traf_total)   # tráfego casado com as datas de fim de cada DFP/ITR (independe do mês escolhido)
spe_cvm = ler_fin("spe_cvm")
nomes = dict(zip(cad.id, cad.nome))
GRUPOS = sorted(cad.grupo.unique(), key=lambda g: (g == SEM_GRUPO, g))
COR_GRUPO = {g: PALETA[i % len(PALETA)] for i, g in enumerate(GRUPOS)}
COR_GRUPO[SEM_GRUPO] = "#B0B0B0"
HOJE = pd.Timestamp.today().normalize()
PRZ = tabela_prazos(cad, fin, HOJE)

# ================================================================== barra lateral
st.sidebar.title("🛣️ BR Toll Roads Fin Data")
st.sidebar.caption(f"Tráfego até {traf_total.mes.max():%m/%Y} · {len(cad)} contratos no cadastro · "
                   + (f"financeiro CVM de {fin['id'].nunique()} SPEs (último período {fin['dt_fim'].max():%m/%Y})"
                      if not fin.empty else "financeiro CVM ainda não coletado"))
# mês de referência do tráfego: fim da janela dos últimos 12 meses (LTM) em todo o app
_meses_ref = [f"{d:%Y-%m-%d}" for d in pd.date_range(end=traf_total.mes.max(), periods=36, freq="MS")[::-1]]
_ult_por_spe = traf_total.groupby("id_concessao").mes.max()


def _rot_ref(d):
    d = pd.Timestamp(d)
    n = int((_ult_por_spe >= d).sum())
    return (f"{d:%m/%Y}" + (" · fim de trimestre" if d.month in (3, 6, 9, 12) else "")
            + f" · {n} de {len(_ult_por_spe)} SPEs com série até este mês")


REF = st.sidebar.selectbox(
    "Mês de referência do tráfego (fim dos últimos 12 meses)", _meses_ref, index=0, format_func=_rot_ref,
    key="ref_trafego",
    help="Define o último mês da janela de 12 meses (LTM) do tráfego em todas as abas; meses posteriores ficam fora. "
         "Meses fora do fim de trimestre (mar/jun/set/dez) não casam com o LTM do ITR da CVM, e nem toda fonte publica "
         "no mesmo ritmo (ANTT costuma sair antes da ARTESP). Os gráficos trimestrais seguem sempre trimestres de "
         "calendário (mar/jun/set/dez) e só mostram trimestres completos.")
REF_ATE = REF
REF = pd.Timestamp(REF)
traf = traf_total[traf_total.mes <= REF]
met = metricas(cad, traf)
_atras = met[met.ultimo_mes.notna() & (met.ultimo_mes < REF)]
if REF.month not in (3, 6, 9, 12):
    st.sidebar.caption(f"⚠️ {REF:%m/%Y} não é fim de trimestre: o LTM do tráfego não casa com o LTM do último ITR.")
st.sidebar.header("Filtros")
f_ag = st.sidebar.multiselect("Agência", sorted(cad.agencia.unique()), default=sorted(cad.agencia.unique()))
f_reg = st.sidebar.multiselect("Região", list(REGIOES.values()), default=list(REGIOES.values()))
f_gr = st.sidebar.multiselect("Grupo controlador", GRUPOS)
so_ativas = st.sidebar.checkbox("Esconder SPEs sem tráfego nos últimos 12 meses", value=True,
                                help="SPEs sem nenhuma série de tráfego publicada (ex.: Artemig, AGEMS, AGERGS) continuam na lista.")
sel = met[met.agencia.isin(f_ag) & met.regiao_nome.isin(f_reg)]
if f_gr:
    sel = sel[sel.grupo.isin(f_gr)]
if so_ativas:
    corte = REF - pd.DateOffset(months=12)
    sel = sel[(sel.ultimo_mes > corte) | sel.ultimo_mes.isna()]
st.sidebar.caption(f"{len(sel)} SPEs no filtro")
_atras_sel = _atras[_atras.id.isin(sel.id) & (_atras.ultimo_mes > REF - pd.DateOffset(months=12))]
if len(_atras_sel):
    st.sidebar.caption(f"{len(_atras_sel)} SPE(s) do filtro sem dado em {REF:%m/%Y} — nas métricas por SPE, o LTM delas "
                       "vai até o último mês publicado; nos consolidados com janela única, ficam fora: "
                       + ", ".join(f"{n} ({d:%m/%Y})" for n, d in zip(_atras_sel.nome, _atras_sel.ultimo_mes)) + ".")
st.sidebar.markdown("---")
st.sidebar.caption("Dados abertos ANTT, ARTESP, CVM, SND, ANBIMA, IBGE e BCB; cadastro e prazos de "
                   "Agência Minas/Artemig, AGEMS (MS) e AGERGS (RS) por curadoria. "
                   "Grupo marcado 'validar' vem de conhecimento prévio, ainda sem documento.")

st.title("BR Toll Roads Fin Data")
aba_mapa, aba_pipe, aba_res, aba_op, aba_comp, aba_jur, aba_mac, aba_met = st.tabs(
    ["Visão geral e mapa", "Pipeline — financeiro", "Resultados dos leilões", "Operacional por SPE", "Comparar SPEs", "Juros (ETTJ)",
     "Macro (inflação, PIB, câmbio)", "Manual do usuário"])
pj = carregar_juros()
sob_td = ler_soberano()


def fin_filtrado(ids, tipo="anual") -> pd.DataFrame:
    if fin.empty:
        return fin
    return fin[fin["id"].isin(ids) & (fin["tipo"] == tipo)]


# ================================================================== visão geral e mapa
with aba_mapa:
    c = st.columns(4)
    c[0].metric("SPEs no filtro", len(sel))
    c[1].metric("Veíc. equivalentes LTM (mi)", f"{sel.veic_eq_ltm.sum() / 1e6:,.0f}")
    c[2].metric("Grupos", sel.grupo.nunique())
    c[3].metric("Mês de referência do tráfego", REF.strftime("%m/%Y"),
                f"último publicado {traf_total.mes.max():%m/%Y}", delta_color="off")
    pr = ler("pracas_antt")
    pontos = []
    ltm_praca = traf[traf.mes > REF - pd.DateOffset(months=12)].groupby(["id_concessao", "praca"]).veic_eq.sum()
    com_praca = set()
    if not pr.empty:
        pr = pr[pr.id_concessao.isin(sel.id) & pr.latitude.notna()].merge(
            cad[["id", "nome", "grupo"]], left_on="id_concessao", right_on="id")
        pr["veic_eq_ltm"] = [ltm_praca.get((i, p), 0) for i, p in zip(pr.id_concessao, pr.praca_de_pedagio)]
        pr["local"] = pr.praca_de_pedagio + " — " + pr.rodovia.astype(str) + "/" + pr.uf.astype(str)
        com_praca = set(pr.id_concessao)
        pontos.append(pr[["nome", "grupo", "local", "latitude", "longitude", "veic_eq_ltm"]])
    # SPEs sem praça georreferenciada: ponto aproximado do cadastro (sede/centro do trecho) — só quando não há traçado
    # oficial; com traçado (ex.: lotes ARTESP), a linha já localiza a SPE e o VEQ LTM vai no tooltip da linha
    _cm1, _cm2 = st.columns([1, 2])
    tracado = _cm1.checkbox("Mostrar traçado das rodovias", value=True, key="map_tracado")
    _stp = [ARQ_PIPE_GEO.stat(), ARQ_PIPE_CAD.stat()] if ARQ_PIPE_GEO.exists() and ARQ_PIPE_CAD.exists() else []
    pipe_cad, pipe_tr, pipe_mon = pipeline_leiloes(tuple((x.st_mtime_ns, x.st_size) for x in _stp)
                                                   + resultados_aba.versao())
    pipe_ver = _cm2.multiselect("Pipeline de leilões (novas concessões ANTT e ARTESP)", list(PIPE_COR),
                                default=list(PIPE_COR), key="map_pipeline",
                                help="Pipeline edital: edital publicado, com data de leilão. Pipeline estudo: estudos "
                                     "em andamento, sem data de leilão divulgada.")
    pipe_otim = _cm2.checkbox("Incluir otimizações contratuais no pipeline do mapa (traçado = contrato vigente)",
                              value=False, key="map_pipe_otim")
    # a chave do cache inclui data/tamanho do arquivo: cada atualização do workflow aparece sem esperar o TTL
    _st = ARQ_TRACADOS.stat() if ARQ_TRACADOS.exists() else None
    tr_of, versao_snv = tracados_oficiais((_st.st_mtime_ns, _st.st_size) if _st else ())
    _tr_lei = resultados_aba.tracado_leilao(pipe_tr, SPE_LEILAO)   # SPE provisória de leilão: traçado do lote
    if len(_tr_lei):
        tr_of = pd.concat([tr_of, _tr_lei], ignore_index=True)
    ids_tracado = set(tr_of.id_concessao) if (tracado and not tr_of.empty) else set()
    sem = sel[~sel.id.isin(com_praca) & ~sel.id.isin(ids_tracado)].copy()
    sem["latitude"], sem["longitude"] = pd.to_numeric(sem.lat, errors="coerce"), pd.to_numeric(sem.lon, errors="coerce")
    sem = sem.dropna(subset=["latitude"])
    if len(sem):
        sem["local"] = "posição aproximada do trecho (sem praça georreferenciada)"
        sem["veic_eq_ltm"] = sem.veic_eq_ltm.fillna(0)
        pontos.append(sem[["nome", "grupo", "local", "latitude", "longitude", "veic_eq_ltm"]])
    if pontos:
        pt = pd.concat(pontos, ignore_index=True)
        pt["cor"] = pt.grupo.map(lambda g: hex_rgb(COR_GRUPO.get(g, "#B0B0B0")))
        pt["raio"] = 4000 + np.sqrt(pt.veic_eq_ltm.astype(float)) * 4
        pt["veic_eq_ltm_txt"] = pt.veic_eq_ltm.map(lambda v: f"{v:,.0f}".replace(",", "."))
        # .astype(str): sem praça (ex.: filtro sem ANTT) pt fica vazio e o .map() devolve float64, que não soma com texto
        pt["extra"] = "Veíc. eq. LTM: " + pt.veic_eq_ltm_txt.astype(str)
        camadas = []
        ufs_geo, ufs_rot = estados_geojson()
        if ufs_geo:
            camadas.append(pdk.Layer("GeoJsonLayer", ufs_geo, stroked=True, filled=True, get_fill_color=[128, 128, 128, 18],
                                     get_line_color=[160, 160, 160, 220], line_width_min_pixels=1, pickable=False))
            camadas.append(pdk.Layer("TextLayer", ufs_rot, get_position="[lon, lat]", get_text="sigla", get_size=12,
                                     get_color=[150, 150, 150, 230], pickable=False))
        com_tracado = set()
        if tracado:
            caminhos = []
            info_sel = sel.set_index("id")
            if not tr_of.empty:
                t_ = tr_of[tr_of.id_concessao.isin(sel.id)].copy()
                com_tracado = set(t_.id_concessao)
                for c_ in ("nome", "grupo", "veic_eq_ltm"):
                    t_[c_] = t_.id_concessao.map(info_sel[c_])
                t_["local"] = "Traçado: " + t_.trecho + t_.id_concessao.map(
                    lambda i: "\n⚠ traçado a validar (ver nota abaixo do mapa)" if i in NOTA_TRACADO else "")
                caminhos.append(t_)
            # reserva para SPE sem traçado oficial: linha ligando as praças da mesma rodovia/UF na ordem do km
            if not pr.empty:
                q = pr[~pr.id_concessao.isin(com_tracado)].assign(km=pd.to_numeric(pr["km_m"], errors="coerce")).dropna(subset=["km"])
                aprox = []
                for (_i, _rod, _uf), gq in q.groupby(["id_concessao", "rodovia", "uf"]):
                    gq = gq.drop_duplicates(["latitude", "longitude"]).sort_values("km")
                    if len(gq) >= 2:
                        aprox.append({"id_concessao": _i, "path": gq[["longitude", "latitude"]].astype(float).values.tolist(),
                                      "nome": gq.nome.iloc[0], "grupo": gq.grupo.iloc[0],
                                      "veic_eq_ltm": info_sel.veic_eq_ltm.get(_i, 0),
                                      "local": f"Aproximação (liga as praças): {_rod}/{_uf}"})
                if aprox:
                    caminhos.append(pd.DataFrame(aprox))
            if caminhos:
                cm = pd.concat(caminhos, ignore_index=True)
                cm["cor"] = cm.grupo.map(lambda g: hex_rgb(COR_GRUPO.get(g, "#B0B0B0")))
                cm["veic_eq_ltm_txt"] = pd.to_numeric(cm.veic_eq_ltm, errors="coerce").fillna(0).map(
                    lambda v: f"{v:,.0f}".replace(",", "."))
                cm["extra"] = "Veíc. eq. LTM: " + cm.veic_eq_ltm_txt.astype(str)
                camadas.append(pdk.Layer("PathLayer", cm[["path", "cor", "nome", "grupo", "local", "extra"]],
                                         get_path="path", get_color="cor", width_min_pixels=3, get_width=4,
                                         opacity=0.85, pickable=True, auto_highlight=True, joint_rounded=True,
                                         cap_rounded=True))
        # pipeline de leilões: contorno branco largo + miolo colorido (amarelo = edital, magenta = estudo), por cima
        pipe_sel = pd.DataFrame()
        if pipe_ver and not pipe_tr.empty and not pipe_cad.empty:
            pipe_sel = pipe_tr.merge(pipe_cad, on="id_pipeline")
            pipe_sel = pipe_sel[pipe_sel.status_rot.isin(pipe_ver)
                                & (pipe_sel.get("tipo", "nova").eq("nova") | pipe_otim)].copy()
        if len(pipe_sel):
            pipe_sel["nome"] = pipe_sel.lote + " — " + pipe_sel.orgao + pipe_sel.get("tipo", "nova").map(
                lambda x: " (otimização contratual)" if x == "otimizacao" else "")
            pipe_sel["grupo"] = pipe_sel.status_rot
            pipe_sel["local"] = pipe_sel.data.map(lambda d: f"Leilão previsto: {d:%d/%m/%Y}" if pd.notna(d)
                                                  else "Leilão: sem data divulgada (estudos em andamento)")
            pipe_sel["extra"] = "Trecho: " + pipe_sel.trecho
            pipe_sel["cor"] = pipe_sel.status_rot.map(lambda g: hex_rgb(PIPE_COR[g]))
            _cols_p = ["path", "cor", "nome", "grupo", "local", "extra"]
            camadas.append(pdk.Layer("PathLayer", pipe_sel[_cols_p], get_path="path", get_color=[255, 255, 255, 255],
                                     width_min_pixels=9, get_width=10, pickable=False, joint_rounded=True,
                                     cap_rounded=True))
            camadas.append(pdk.Layer("PathLayer", pipe_sel[_cols_p], get_path="path", get_color="cor",
                                     width_min_pixels=4, get_width=5, opacity=1.0, pickable=True, auto_highlight=True,
                                     joint_rounded=True, cap_rounded=True))
        st.pydeck_chart(pdk.Deck(
            map_style=None, initial_view_state=pdk.ViewState(latitude=-18, longitude=-50, zoom=3.6),
            layers=camadas + [pdk.Layer("ScatterplotLayer", pt, get_position="[longitude, latitude]", get_fill_color="cor",
                              get_radius="raio", pickable=True, opacity=0.8, stroked=True, get_line_color=[255, 255, 255],
                              line_width_min_pixels=1)],
            tooltip={"text": "{nome} ({grupo})\n{local}\n{extra}"}))
        legenda({g: COR_GRUPO[g] for g in GRUPOS if g in set(pt.grupo)})
        if len(pipe_sel):
            legenda({g: PIPE_COR[g] for g in PIPE_COR if g in set(pipe_sel.grupo)}, "Pipeline de leilões (linha com contorno branco)")
        sem_pos = sel[~sel.id.isin(set(com_praca)) & ~sel.id.isin(set(sem.id)) & ~sel.id.isin(com_tracado)]
        sem_tr = sel[~sel.id.isin(com_tracado)].nome if tracado else pd.Series(dtype=str)
        st.caption("Divisas e siglas dos estados: GeoJSON público (click_that_hood), simplificado. "
                   f"Traçado das federais: km inicial/final de cada trecho concedido (ANTT, dados abertos) cortado sobre a "
                   f"geometria do SNV {versao_snv} do DNIT (pista principal das BRs). Lotes do PR: rodovias estaduais "
                   "delegadas (PR-xxx) pelos km da ANTT sobre o Sistema Rodoviário Estadual do DER-PR (GeoServer do "
                   "Paraná/GeoDER); contornos, acessos e travessias pelos segmentos auxiliares do SNV (critério em "
                   "geo/complementos_tracados.csv). SP: malha de cada lote nos KMZ da ARTESP (dados abertos). Contratos "
                   "federais encerrados e BRs delegadas a MG: mesmo trecho da sucessora ou pelas descrições de local do SNV "
                   "(critério em geo/complementos_tracados.csv — cálculo próprio). MS: estaduais pelos km do SRE/2024 da "
                   "AGESUL e BRs delegadas pelo SNV, com os trechos de cada contrato; RS: camada 'Rodovias concedidas no RS' "
                   "do DAER-RS (IEDE-RS), que atribui cada segmento à concessionária "
                   "(critério em geo/complementos_tracados.csv — cálculo próprio). Sem traçado oficial, a linha liga as "
                   "praças na ordem do km (aproximação). Círculos = praças federais (coordenadas da ANTT), tamanho = veículos "
                   "equivalentes que passaram na praça nos últimos 12 meses. SPEs sem praça georreferenciada (SP, MG, MS e RS) "
                   "aparecem só pela linha — o VEQ LTM da SPE fica no tooltip; sem traçado, num ponto aproximado do cadastro."
                   + (f" Sem traçado: {', '.join(sem_tr)}." if len(sem_tr) else "")
                   + (f" Sem posição no mapa: {', '.join(sem_pos.nome)}." if len(sem_pos) else ""))
        notas = [NOTA_TRACADO[i] for i in NOTA_TRACADO if i in set(sel.id)]
        if tracado and notas:
            st.caption("⚠ **Traçados a validar** — " + " ".join(notas))

    # ---- pipeline de leilões de novas concessões
    if not pipe_cad.empty:
        st.subheader("Pipeline de leilões — novas concessões e otimizações (ANTT e ARTESP)")
        tp = pipe_cad.sort_values(["data", "orgao", "lote"], na_position="last").copy()
        km_tr = pipe_tr.drop_duplicates(["id_pipeline", "trecho"]).groupby("id_pipeline").size() if not pipe_tr.empty else pd.Series(dtype=int)
        tp["Traçado no mapa"] = tp.id_pipeline.map(
            lambda i: ("preliminar (OpenStreetMap)" if i.startswith("P-ARTESP") or i == "P-ANTT-POLOGO"
                       else "contrato vigente" if i in ("P-ANTT-LITSUL", "P-ANTT-PLASUL", "P-ANTT-TBRA") else "SNV/DNIT")
            if km_tr.get(i, 0) else "ainda sem traçado")
        tp["Leilão"] = tp.data.map(lambda d: f"{d:%d/%m/%Y}" if pd.notna(d) else "sem data")
        tp["Extensão (km)"] = pd.to_numeric(tp.extensao_km, errors="coerce")
        tp["Tipo"] = tp.get("tipo", "nova").map({"nova": "Nova concessão", "otimizacao": "Otimização contratual"})
        st.dataframe(tp.rename(columns={"orgao": "Órgão", "lote": "Lote", "rodovias": "Rodovias", "ufs": "UF",
                                        "status_rot": "Status", "situacao": "Situação", "url": "Fonte"})[
            ["Status", "Tipo", "Órgão", "Lote", "Rodovias", "UF", "Extensão (km)", "Leilão", "Situação", "Traçado no mapa", "Fonte"]],
            hide_index=True, width="stretch",
            column_config={"Fonte": st.column_config.LinkColumn("Fonte", display_text="abrir"),
                           "Extensão (km)": st.column_config.NumberColumn(format="%.1f")})
        st.caption("Fontes: ANTT — Rodovias > Novos projetos de concessão (grupos 'Editais' e 'Estudos em andamento') e "
                   "Reestruturação de contratos (otimizações ainda não leiloadas; as em estudo vêm da carteira do "
                   "Ministério dos Transportes), e SPI-SP — projetos qualificados do PPI-SP, eixo Rodovias "
                   "(regulação ARTESP). Datas de leilão como publicadas pelos órgãos. Traçado: federais pelos pontos "
                   "inicial e final de cada trecho na página da ANTT, cortados sobre o SNV do DNIT (quando a ANTT não "
                   "publica o km, pelas descrições de local do SNV — cálculo próprio); Polo Goiânia (rodovias estaduais "
                   "de GO) e Circuito das Águas (SP, sem km publicados) pelo OpenStreetMap, recortado na região do "
                   "projeto e, no caso de SP, sem os trechos já concedidos — traçado preliminar, cálculo próprio. "
                   "Critérios por trecho em geo/pipeline_trechos.csv. Cadastro atualizado todo dia pelas páginas da "
                   "ANTT (projeto novo entra como 'Cadastro automático — validar', ainda sem traçado nem números do "
                   "estudo até a curadoria). Lote cujo leilão já foi realizado sai desta "
                   "lista e do mapa e passa para a aba Resultados dos leilões.")
        # alerta: a página da ANTT tem projeto novo (ou que mudou de grupo) e o cadastro ainda não acompanha
        if pipe_mon.get("projetos"):
            from urllib.parse import unquote as _unq
            _cad_slug = {_unq(s_).strip(): st_ for s_, st_ in zip(pipe_cad.slug_antt, pipe_cad.status) if s_}
            _novos = [v["nome"] for k, v in pipe_mon["projetos"].items() if k not in _cad_slug]
            # leilão suspenso por curadoria ("[suspenso: ...]" na situação): fica em estudo mesmo listado em Editais na ANTT
            _susp = {_unq(s_).strip() for s_, sit_ in zip(pipe_cad.slug_antt, pipe_cad.situacao) if s_ and "[suspenso:" in sit_}
            _mud = [v["nome"] for k, v in pipe_mon["projetos"].items()
                    if k in _cad_slug and _cad_slug[k] != v["grupo"] and k not in _susp]
            _sairam = [n for k, n in zip(pipe_cad.slug_antt, pipe_cad.lote) if k and _unq(k).strip() not in pipe_mon["projetos"]]
            if _novos or _mud or _sairam:
                st.warning(f"Página da ANTT lida em {pipe_mon.get('lido_em', '?')} difere do cadastro do pipeline — "
                           + "; ".join(x for x in [
                               ("novos: " + ", ".join(_novos)) if _novos else "",
                               ("mudaram de grupo (estudo ↔ edital): " + ", ".join(_mud)) if _mud else "",
                               ("não aparecem mais em Editais/Estudos (leiloados?): " + ", ".join(_sairam)) if _sairam else ""]
                               if x) + ". Atualizar geo/pipeline_leiloes.csv.")

    # ---- prazo das concessões dos grupos selecionados
    if f_gr and "situacao" in PRZ and PRZ.situacao.ne("").any():
        st.subheader("Prazo das concessões dos grupos selecionados")
        pg = PRZ[PRZ.grupo.isin(f_gr)]
        linhas = []
        for g_ in [g_ for g_ in f_gr if g_ != SEM_GRUPO]:
            tg_ = pg[pg.grupo == g_]
            md = medias_prazo(tg_)
            vg = tg_[tg_.vigente]
            linhas.append({"Grupo": g_, "Contratos vigentes": md["n"],
                           "Tempo restante — média simples (anos)": md["simples"],
                           "Tempo restante — média ponderada pelo EBITDA (anos)": md["ponderada"],
                           "SPEs com EBITDA > 0 na ponderação": md["n_pond"],
                           "Término mais próximo": (f"{vg.termino_contratual.min():%m/%Y} ({vg.loc[vg.termino_contratual.idxmin(), 'nome']})" if len(vg) else "-"),
                           "Término mais distante": (f"{vg.termino_contratual.max():%m/%Y} ({vg.loc[vg.termino_contratual.idxmax(), 'nome']})" if len(vg) else "-"),
                           "Encerrados/sucedidos": int(tg_.situacao.isin(["encerrado", "sucedida"]).sum())})
        rg = pd.DataFrame(linhas)
        if SEM_GRUPO in f_gr:
            st.caption(f"'{SEM_GRUPO}' não é um grupo econômico: fica fora das médias (os contratos aparecem na linha do tempo).")
        if len(rg) == 1:
            r0 = rg.iloc[0]
            q = st.columns(4)
            q[0].metric("Contratos vigentes", int(r0["Contratos vigentes"]))
            q[1].metric("Tempo restante médio (simples)", fmt_anos(r0["Tempo restante — média simples (anos)"]))
            q[2].metric("Tempo restante médio (pond. EBITDA)", fmt_anos(r0["Tempo restante — média ponderada pelo EBITDA (anos)"]),
                        help="Pesos = EBITDA ajustado do último exercício (DFP) de cada SPE vigente; SPEs sem DFP ou com "
                             "EBITDA ≤ 0 ficam fora da ponderação.")
            q[3].metric("Término mais próximo", r0["Término mais próximo"].split(" (")[0],
                        help=r0["Término mais próximo"])
        if len(rg):
            st.dataframe(rg, hide_index=True, width="stretch",
                         column_config={c_: st.column_config.NumberColumn(format="%.1f") for c_ in rg.columns if "(anos)" in c_})
        tl = pg[pg.inicio_prazo.notna() & pg.termino_contratual.notna()].copy()
        if len(tl):
            tl["Situação"] = np.where(tl.vigente, "vigente", tl.situacao)
            tl["restante_txt"] = tl.anos_restantes.map(fmt_anos)
            tl = tl.sort_values(["grupo", "termino_contratual"])
            fig = px.timeline(tl, x_start="inicio_prazo", x_end="termino_contratual", y="nome", color="grupo",
                              color_discrete_map=COR_GRUPO, pattern_shape="Situação",
                              pattern_shape_map={"vigente": "", "encerrado": "/", "sucedida": "/"},
                              hover_data={"restante_txt": True, "Situação": True, "inicio_prazo": "|%d/%m/%Y",
                                          "termino_contratual": "|%d/%m/%Y"},
                              labels={"nome": "", "grupo": "Grupo", "restante_txt": "Tempo restante",
                                      "inicio_prazo": "Início do prazo", "termino_contratual": "Término"})
            fig.update_yaxes(categoryorder="array", categoryarray=tl.nome.tolist()[::-1])
            fig.add_vline(x=HOJE.timestamp() * 1000, line_dash="dot", line_color="#d62728")
            fig.add_annotation(x=HOJE, y=1, yref="paper", text="hoje", showarrow=False, font=dict(color="#d62728"),
                               yanchor="bottom")
            st.plotly_chart(layout(fig, "Linha do tempo dos contratos (início do prazo vigente → término contratual)",
                                   h=max(320, 28 * len(tl) + 120)), width="stretch")
        st.caption("Início = assinatura do termo de arrolamento e transferência de bens / assunção do sistema (ANTT: "
                   "'Início da Concessão'; ARTESP: mês de início; MG: autorização de início da operação; MS/RS: assunção do sistema "
                   "divulgada pela AGEMS/AGERGS ou pelo governo estadual). Nos contratos "
                   "modernizados por aditivo, o prazo vigente conta da data do aditivo. Término contratual = início do prazo "
                   "+ prazo (ou data informada pelo regulador/companhia quando houve prorrogação). Contratos encerrados ou "
                   "sucedidos entram com zero e ficam fora das médias. Considera todas as SPEs do grupo no cadastro, não só as "
                   "do filtro de agência/região. Fontes: ANTT, ARTESP, Agência Minas, AGEMS, AGERGS e FRE (curadoria em cadastro/prazos.csv "
                   "do coletor); médias e ponderação = cálculo próprio.")

    # ---- consolidado (gráficos)
    st.subheader("Consolidado das SPEs no filtro")
    por_spe = len(f_gr) >= 1
    cor = "nome" if por_spe else "grupo"
    base_per = st.radio("Período", ["Anos fechados", "Anos fechados + últimos 12 meses (LTM)"], index=1, horizontal=True,
                        key="map_periodo",
                        help="LTM = últimos 12 meses até o último ITR (soma dos 4 trimestres mais recentes, montada a partir "
                             "das DFP/ITR da CVM); para o tráfego, os 12 meses até o último mês publicado. Fica como a "
                             "última barra, depois dos anos fechados. Saldos (dívida) = posição na data de fim do período.")
    com_ltm = base_per.endswith("(LTM)")
    st.caption("Empilhado por " + ("SPE (grupo selecionado no filtro)" if por_spe else "grupo controlador")
               + ". Fontes: tráfego ANTT/ARTESP (e curadoria para AGEMS/AGERGS); financeiro CVM (DFP e, no LTM, ITR) das SPEs com registro. "
                 "Somas de SPEs, não o consolidado contábil da holding (sem eliminações nem dívida da holding).")

    # financeiro: anos fechados (ano da data de fim do exercício) + LTM opcional
    ft = fin_filtrado(sel.id, "anual").copy()
    rot_ltm_fin, ltm_atras = None, []
    if not ft.empty:
        ft["ano"] = ft.dt_fim.dt.year
        ft = ft.sort_values("dt_fim").drop_duplicates(["id", "ano"], keep="last")
        ft = ft[ft.ano >= ft.ano.max() - 9]
        ft["periodo_x"], ft["ordem"] = ft.ano.astype(str), ft.ano.astype(float)
        if com_ltm:
            fl = fin_filtrado(sel.id, "ltm").copy()
            if not fl.empty and fl.dt_fim.max() > ft.dt_fim.max():
                dt_ltm = fl.dt_fim.max()
                fl = fl.sort_values("dt_fim").groupby("id").tail(1)
                fl = fl[fl.dt_fim > dt_ltm - pd.DateOffset(months=12)]
                ltm_atras = [f"{n} ({d:%m/%Y})" for n, d in zip(fl.nome, fl.dt_fim) if d < dt_ltm]
                rot_ltm_fin = f"LTM {dt_ltm:%m/%Y}"
                fl["ano"], fl["periodo_x"], fl["ordem"] = np.nan, rot_ltm_fin, 9999.0
                ft = pd.concat([ft, fl], ignore_index=True)
    # tráfego: anos completos (12 meses) + LTM opcional
    tr = traf[traf.id_concessao.isin(sel.id)].copy()
    tr["ano"] = tr.mes.dt.year
    cont = tr.groupby(["id_concessao", "ano"]).mes.nunique()
    ta = tr.groupby(["id_concessao", "ano"], as_index=False).veic_eq.sum()
    ta = ta[ta.set_index(["id_concessao", "ano"]).index.map(cont) == 12]
    ta = ta[ta.ano >= ta.ano.max() - 9] if len(ta) else ta
    ta["periodo_x"], ta["ordem"] = ta.ano.astype(str), ta.ano.astype(float)
    rot_ltm_tr = None
    mes_max = REF
    if com_ltm and mes_max.month != 12:
        jan = tr[tr.mes > mes_max - pd.DateOffset(months=12)]
        nm = jan.groupby("id_concessao").mes.nunique()
        tl = jan[jan.id_concessao.map(nm) == 12].groupby("id_concessao", as_index=False).veic_eq.sum()
        rot_ltm_tr = f"LTM {mes_max:%m/%Y}"
        tl["ano"], tl["periodo_x"], tl["ordem"] = np.nan, rot_ltm_tr, 9999.0
        ta = pd.concat([ta, tl], ignore_index=True)
    ta = ta.merge(cad[["id", "nome", "grupo"]], left_on="id_concessao", right_on="id")

    def ordem_x(df_):
        return df_.drop_duplicates("periodo_x").sort_values("ordem")["periodo_x"].tolist()

    def consolidado_p(f, col, titulo):
        if f.empty or f[col].notna().sum() == 0:
            st.caption(f"{titulo}: sem dados.")
            return
        g = f.groupby(["periodo_x", cor], as_index=False)[col].sum(min_count=1)
        fig = px.bar(g, x="periodo_x", y=col, color=cor, color_discrete_map=COR_GRUPO if cor == "grupo" else None,
                     category_orders={"periodo_x": ordem_x(f)}, labels={"periodo_x": "", col: "", cor: ""})
        st.plotly_chart(layout(fig, titulo, x=True), width="stretch")

    k1, k2 = st.columns(2)
    with k1:
        consolidado_p(ta, "veic_eq", "Veículos equivalentes (anos completos" + (f" + {rot_ltm_tr})" if rot_ltm_tr else ")"))
    if ft.empty:
        k2.info("Dados financeiros da CVM ainda não coletados: rode o workflow financeiro-spes no coletor.")
    else:
        with k2:
            consolidado_p(ft, "receita_aj", "Receita líquida ajustada (sem construção, R$ mm)")
        k1, k2 = st.columns(2)
        with k1:
            consolidado_p(ft, "ebitda_aj", "EBITDA ajustado (+ D&A + provisão de manutenção, R$ mm)")
        with k2:
            consolidado_p(ft, "capex", "Capex (imobilizado + intangível + ativo de contrato, R$ mm)")
        k1, k2 = st.columns(2)
        with k1:
            consolidado_p(ft, "capex_manut", "Capex de manutenção (pagamento da provisão, R$ mm)")
        with k2:
            g = ft.groupby(["periodo_x", "ordem"], as_index=False)[["divida_bruta", "divida_liquida"]].sum(min_count=1)
            g = g.sort_values("ordem")
            fig = go.Figure([go.Bar(x=g.periodo_x, y=g.divida_bruta, name="Dívida bruta"),
                             go.Bar(x=g.periodo_x, y=g.divida_liquida, name="Dívida líquida")])
            fig = layout(fig, "Dívida bruta e líquida (ex-arrendamento, fim do período, R$ mm)", x=True)
            fig.update_xaxes(categoryorder="array", categoryarray=g.periodo_x.tolist())
            st.plotly_chart(fig, width="stretch")
        if por_spe:
            consolidado_p(ft, "divida_bruta", "Dívida bruta por SPE (R$ mm)")
        if rot_ltm_fin:
            st.caption(f"{rot_ltm_fin}: SPEs com ITR até {ft.dt_fim.max():%m/%Y}."
                       + (f" Com último ITR anterior (usado o LTM mais recente de cada uma): {', '.join(ltm_atras)}."
                          if ltm_atras else "")
                       + " SPEs sem ITR nos últimos 12 meses ficam fora da barra LTM.")

    # ---- participação: % por período, com seleção do indicador (cálculo próprio)
    st.markdown("**Participação por período** (cálculo próprio)")
    vars_part = ["veic_eq", "receita_aj", "ebitda_aj", "capex", "capex_manut", "divida_bruta", "divida_liquida"]
    var_p = st.selectbox("Indicador", vars_part, format_func=ROT.get, key="map_part_ind")
    src = ta if var_p == "veic_eq" else ft
    if src.empty or var_p not in src or src[var_p].notna().sum() == 0:
        st.caption("Sem dados para o indicador no filtro.")
    else:
        chave = ["periodo_x", "ordem", "grupo"] + (["nome"] if por_spe else [])
        g = src.groupby(chave, as_index=False)[var_p].sum(min_count=1).dropna(subset=[var_p])
        n_gr = g.grupo.nunique() if por_spe else 1
        modo_part = "grupo"
        if por_spe and n_gr > 1:
            modo_part = st.radio("Com mais de um grupo", ["Um gráfico por grupo", "Consolidar os grupos selecionados"],
                                 horizontal=True, key="map_part_modo",
                                 help="Um gráfico por grupo: % de cada SPE no total do próprio grupo. Consolidar: soma "
                                      "todas as SPEs dos grupos selecionados e mostra o % de cada SPE nesse total.")
            modo_part = "grupo" if modo_part.startswith("Um") else "todos"
        tot = g.groupby(["periodo_x", "grupo"] if por_spe and modo_part == "grupo" else ["periodo_x"])[var_p].transform("sum")
        g["part"] = g[var_p] / tot.where(tot > 0)
        g = g.dropna(subset=["part"])

        def grafico_part(d_, titulo_):
            f_ = px.bar(d_, x="periodo_x", y="part", color=cor, color_discrete_map=COR_GRUPO if cor == "grupo" else None,
                        text_auto=".0%", category_orders={"periodo_x": ordem_x(d_)},
                        labels={"periodo_x": "", "part": "", cor: "", "grupo": ""},
                        hover_data={var_p: ":,.0f", "part": ":.1%", "grupo": True})
            f_.update_traces(textposition="inside", insidetextanchor="middle", textfont_size=10)
            f_ = layout(f_, titulo_, h=420, pct=True, x=True)
            f_.update_layout(barmode="stack", uniformtext_minsize=9, uniformtext_mode="hide")
            st.plotly_chart(f_, width="stretch")

        if not por_spe:
            grafico_part(g, f"{ROT[var_p]}: participação de cada grupo no total do filtro")
        elif modo_part == "todos":
            grafico_part(g, f"{ROT[var_p]}: participação de cada SPE no total dos grupos selecionados "
                            f"({', '.join(sorted(g.grupo.unique()))})")
        else:
            for gr_ in sorted(g.grupo.unique()):
                grafico_part(g[g.grupo == gr_], f"{ROT[var_p]}: participação de cada SPE no total do grupo {gr_}")
        st.caption("Cada barra soma 100% do período (SPEs com dado no período: DFP nos anos fechados; ITR no LTM; "
                   "tráfego com 12 meses completos). Períodos em que o total é zero ou negativo (possível na dívida "
                   "líquida) ficam de fora; SPE com valor negativo aparece abaixo de zero."
                   + (" Consolidado = soma simples das SPEs dos grupos selecionados (não é o consolidado contábil)."
                      if modo_part == "todos" else ""))
        with st.expander("Tabela da participação"):
            tb = g.pivot_table(index=["grupo", "nome"] if por_spe else "grupo", columns="periodo_x", values="part")
            tb = tb[[c_ for c_ in ordem_x(g) if c_ in tb.columns]].reset_index()
            st.dataframe(tb, hide_index=True, width="stretch",
                         column_config={c_: st.column_config.NumberColumn(format="percent") for c_ in ordem_x(g)})

    # ---- custo da dívida consolidado (debêntures)
    st.subheader("Custo da dívida e spread sobre o soberano")
    deb, fonte_deb = debentures(cad)
    deb_f = deb[deb["id"].isin(sel.id)].drop_duplicates("codigo") if not deb.empty else deb
    cA, cB = st.columns([2, 1])
    if deb_f.empty:
        cA.info("Sem debêntures das SPEs no filtro na base disponível.")
    else:
        cd = custo_debentures(deb_f, pj, sob_td)
        r = resumo_custo(cd)
        cA.markdown(f"**Debêntures das SPEs** — fonte: {fonte_deb}; ponderado pelo saldo (cálculo próprio)")
        cA.dataframe(r.round(2), hide_index=True, width="stretch")
        tot = r[r["Indexador"].str.startswith("Total")].iloc[0]
        cB.metric("Custo nominal de emissão (pond.)", f"{tot['Custo nominal emissão (% a.a.)']:.2f}%")
        cB.metric("Custo nominal a mercado (pond.)", f"{tot['Custo nominal mercado (% a.a.)']:.2f}%")
        cB.metric("Spread emissão s/ pré soberano", f"{tot['Spread nominal emissão s/ pré (p.p.)']:.2f} p.p.")
        cB.metric("Spread mercado s/ pré soberano", f"{tot['Spread nominal mercado s/ pré (p.p.)']:.2f} p.p.")
    st.caption("Emissão = remuneração da escritura (custo vigente da dívida existente); mercado = taxa indicativa ANBIMA "
               "(custo de refinanciar hoje). Soberano atual = ETTJ ANBIMA de hoje no prazo (duration): real para IPCA+, pré "
               "para prefixadas; no CDI+ o spread é o próprio spread sobre o CDI. Soberano na emissão = Tesouro Direto "
               "(NTN-B; LTN/NTN-F) na data de emissão, interpolado no prazo original da debênture — mede o prêmio de crédito "
               "pago quando a dívida foi contratada. Nominal = custo equivalente com a curva de hoje.")

    cols = ["nome", "agencia", "uf_principal", "regiao_nome", "grupo", "grupo_fonte", "km_cadastro", "modalidade", "lote_obs", "obs"]
    with st.expander("Cadastro das SPEs no filtro"):
        st.dataframe(sel[cols], hide_index=True, width="stretch")

    # ---- capex a realizar (MEF ANTT identificado) por grupo; com grupo filtrado, por SPE — fim da página
    st.subheader("Capex a realizar (MEF ANTT)")
    try:
        mef_spe.box_grupos(st, sel, pasta_macro(), f_gr, COR_GRUPO)
    except Exception as e_:  # noqa: BLE001
        st.caption(f"Compromissos de capex (MEF) indisponíveis ({e_}).")

# ================================================================== operacional por SPE
with aba_op:
    op = st.selectbox("SPE", sel.id.tolist() or cad.id.tolist(),
                      format_func=lambda i: f"{nomes.get(i, i)} ({cad.set_index('id').grupo.get(i, '')})")
    info = cad.set_index("id").loc[op]
    reg = spe_cvm.set_index("id").loc[op] if (not spe_cvm.empty and op in set(spe_cvm.id)) else None
    st.subheader(f"{info['nome']} — {info['grupo']}")
    st.caption(f"{info['agencia']} · {info['uf_principal']} · {info['modalidade']} · km (cadastro): {info['km_cadastro'] or '-'}"
               + (f" · {info['lote_obs']}" if info['lote_obs'] else "") + (f" · {info['obs']}" if info['obs'] else ""))
    if op in AVISO_LEILAO:
        st.warning("⚠ " + AVISO_LEILAO[op])
    if "PPP" in str(info["modalidade"]):
        st.warning("Concessão patrocinada (PPP): contraprestação do poder concedente muda a contabilidade (ativo "
                   "financeiro/de contrato) e as métricas de receita e capex — comparar com concessões comuns com cautela.")

    # ---- contrato: início (termo de arrolamento), prazo, término e tempo restante
    st.markdown("### Contrato de concessão")
    pz_op = PRZ.set_index("id").loc[op] if ("situacao" in PRZ and op in set(PRZ.id)) else None
    if pz_op is None or not str(pz_op.get("situacao", "") or ""):
        st.caption("Prazo contratual ainda não cadastrado para esta SPE.")
    else:
        prec = pz_op.precisao_inicio or "dia"
        tem_adit = pd.notna(pz_op.inicio_prazo_vigente)
        q = st.columns(4)
        q[0].metric("Início da concessão", fmt_data_prazo(pz_op.inicio_concessao, prec),
                    help="Assinatura do termo de arrolamento e transferência de bens / assunção do sistema rodoviário.")
        q[1].metric("Prazo", (f"{int(pz_op.prazo_anos)} anos" if pd.notna(pz_op.prazo_anos) else "-"),
                    help=(f"Prazo contado do aditivo de modernização de {pz_op.inicio_prazo_vigente:%d/%m/%Y}." if tem_adit
                          else "Prazo contratual vigente (com aditivos, quando o regulador já o informa assim)."))
        q[2].metric("Término contratual", fmt_data_prazo(pz_op.termino_contratual, "dia" if prec == "dia" or pd.notna(pz_op.inicio_prazo_vigente) else "mês"))
        if pz_op.vigente:
            q[3].metric("Tempo restante", fmt_anos(pz_op.anos_restantes))
        else:
            q[3].metric("Tempo restante", {"encerrado": "Encerrado", "sucedida": "Sucedida", "a iniciar": "A iniciar"}.get(pz_op.situacao, "-"))
        if pd.notna(pz_op.pct_decorrido):
            st.progress(float(pz_op.pct_decorrido), text=f"{pz_op.pct_decorrido:.0%} do prazo"
                        + (" vigente (desde o aditivo)" if tem_adit else "") + " decorrido")
        st.caption(f"Fonte: {pz_op.fonte}." + (f" {pz_op.obs}" if pz_op.obs else "")
                   + (" Início com precisão de mês (dia 1 assumido no cálculo)." if prec == "mês" else "")
                   + " Tempo restante = término − hoje (cálculo próprio).")

    # ---- traçado concedido: mapa com zoom na SPE + trechos (mesma base do mapa da Visão geral)
    st.markdown("### Traçado concedido")
    _stt = ARQ_TRACADOS.stat() if ARQ_TRACADOS.exists() else None
    _ver_tr = (_stt.st_mtime_ns, _stt.st_size) if _stt else ()
    tr_all, _snv = tracados_oficiais(_ver_tr)
    tr_op = tr_all[tr_all.id_concessao == op] if not tr_all.empty else pd.DataFrame()
    trc_op = trechos_tracado(_ver_tr)
    trc_op = trc_op[trc_op.id_concessao == op] if not trc_op.empty else trc_op
    tr_lei = pd.DataFrame()
    if tr_op.empty and op in SPE_LEILAO.values():
        try:
            tr_lei = resultados_aba.tracado_leilao(pipe_tr, SPE_LEILAO)   # pipe_tr: lido na Visão geral
            tr_op = tr_lei[tr_lei.id_concessao == op] if not tr_lei.empty else pd.DataFrame()
        except Exception:  # noqa: BLE001
            tr_op = pd.DataFrame()
    pr_op = ler("pracas_antt")
    if not pr_op.empty:
        pr_op = pr_op[(pr_op.id_concessao == op) & pr_op.latitude.notna()].copy()
    aprox_op = False
    if tr_op.empty and not pr_op.empty:           # sem traçado oficial: liga as praças da mesma rodovia na ordem do km
        _q = pr_op.assign(km=pd.to_numeric(pr_op["km_m"], errors="coerce")).dropna(subset=["km"])
        _ap = [{"id_concessao": op, "path": gq.drop_duplicates(["latitude", "longitude"]).sort_values("km")[
                    ["longitude", "latitude"]].astype(float).values.tolist(), "trecho": f"Aproximação (liga as praças): {rod}/{uf}"}
               for (rod, uf), gq in _q.groupby(["rodovia", "uf"]) if gq[["latitude", "longitude"]].drop_duplicates().shape[0] >= 2]
        if _ap:
            tr_op, aprox_op = pd.DataFrame(_ap), True
    if tr_op.empty and pr_op.empty:
        st.caption("Traçado ainda não disponível para esta SPE (sem geometria oficial nem praças georreferenciadas).")
    else:
        cor_op = hex_rgb(COR_GRUPO.get(info["grupo"], "#B0B0B0"))
        camadas_op = []
        ufs_geo, ufs_rot = estados_geojson()
        if ufs_geo:
            camadas_op.append(pdk.Layer("GeoJsonLayer", ufs_geo, stroked=True, filled=True,
                                        get_fill_color=[128, 128, 128, 18], get_line_color=[160, 160, 160, 220],
                                        line_width_min_pixels=1, pickable=False))
            camadas_op.append(pdk.Layer("TextLayer", ufs_rot, get_position="[lon, lat]", get_text="sigla", get_size=12,
                                        get_color=[150, 150, 150, 230], pickable=False))
        pts_ = []
        if not tr_op.empty:
            _l = tr_op[["path", "trecho"]].copy()
            _l["nome"], _l["extra"] = info["nome"], "Traçado: " + _l.trecho
            camadas_op.append(pdk.Layer("PathLayer", _l, get_path="path", get_color=cor_op, width_min_pixels=4,
                                        get_width=5, opacity=0.9, pickable=True, auto_highlight=True,
                                        joint_rounded=True, cap_rounded=True))
            pts_ += [xy for c in _l.path for xy in c]
        if not pr_op.empty:
            _p = pr_op.copy()
            _p["nome"] = _p.praca_de_pedagio.astype(str)
            _p["extra"] = "Praça de pedágio — " + _p.rodovia.astype(str) + "/" + _p.uf.astype(str) + (
                " km " + _p["km_m"].astype(str) if "km_m" in _p else "")
            camadas_op.append(pdk.Layer("ScatterplotLayer", _p[["longitude", "latitude", "nome", "extra"]],
                                        get_position="[longitude, latitude]", get_fill_color=[30, 30, 30, 230],
                                        get_radius=1500, radius_min_pixels=4, radius_max_pixels=8, stroked=True,
                                        get_line_color=[255, 255, 255], line_width_min_pixels=1, pickable=True))
            pts_ += _p[["longitude", "latitude"]].astype(float).values.tolist()
        _a = np.asarray(pts_, dtype=float)
        _lon0, _lon1, _lat0, _lat1 = _a[:, 0].min(), _a[:, 0].max(), _a[:, 1].min(), _a[:, 1].max()
        _span = max(_lon1 - _lon0, (_lat1 - _lat0) * 1.4, 0.05)
        _zoom = float(np.clip(np.log2(360 / _span) - 0.9, 3.5, 11))
        mc1, mc2 = st.columns([3, 2])
        with mc1:
            st.pydeck_chart(pdk.Deck(
                map_style=None, layers=camadas_op,
                initial_view_state=pdk.ViewState(latitude=(_lat0 + _lat1) / 2, longitude=(_lon0 + _lon1) / 2, zoom=_zoom),
                tooltip={"text": "{nome}\n{extra}"}), height=420)
        with mc2:
            if not trc_op.empty:
                tb_ = trc_op.copy()
                tb_["Trecho (km do contrato)"] = [f"{a_:,.1f} – {b_:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")
                                                  if pd.notna(a_) and pd.notna(b_) else "malha do lote"
                                                  for a_, b_ in zip(tb_.km_ini, tb_.km_fim)]
                tb_["Extensão contratual (km)"] = (pd.to_numeric(tb_.km_fim, errors="coerce")
                                                   - pd.to_numeric(tb_.km_ini, errors="coerce")).abs()
                # malha inteira do lote (KMZ ARTESP etc.): a geometria soma as duas pistas, alças e acessos e
                # superestima a extensão — não é mostrada
                tb_.loc[tb_.km_ini.isna(), "km_geo"] = np.nan
                tb_ = tb_.rename(columns={"rodovia": "Rodovia", "uf": "UF", "km_geo": "Extensão no traçado (km)",
                                          "fonte": "Fonte"})
                st.dataframe(tb_[["Rodovia", "UF", "Trecho (km do contrato)", "Extensão contratual (km)",
                                  "Extensão no traçado (km)", "Fonte"]], hide_index=True, width="stretch",
                             column_config={"Extensão contratual (km)": st.column_config.NumberColumn(format="%.1f"),
                                            "Extensão no traçado (km)": st.column_config.NumberColumn(format="%.1f")})
                k1, k2 = st.columns(2)
                so_malha = tb_["Extensão no traçado (km)"].isna().all()
                k1.metric("Trechos", len(trc_op) if not so_malha else "malha do lote")
                k2.metric("Extensão no traçado", "-" if so_malha else
                          f"{tb_['Extensão no traçado (km)'].sum():,.0f} km".replace(",", "."),
                          help="Soma do comprimento da geometria dos trechos com km de contrato (cálculo próprio). Pode "
                               "diferir do km do cadastro: acessos e marginais podem ficar de fora. Malha inteira do lote "
                               "(KMZ da ARTESP) não é medida, porque soma as duas pistas, alças e acessos.")
                st.caption(f"km (cadastro): {info['km_cadastro'] or '-'}")
            elif not tr_op.empty:
                st.dataframe(pd.DataFrame({"Trecho": tr_op.trecho.unique()}), hide_index=True, width="stretch")
            if not pr_op.empty:
                st.caption(f"{len(pr_op)} praça(s) de pedágio georreferenciada(s) (pontos pretos).")
        st.caption(
            ("Traçado aproximado: sem geometria oficial, a linha liga as praças de pedágio da mesma rodovia na ordem "
             "do km (cálculo próprio). " if aprox_op else
             "Traçado do lote no pipeline de leilões (preliminar). " if not tr_lei.empty else
             f"Fonte do traçado: mesma base do mapa da Visão geral — federais = km dos trechos concedidos (ANTT) sobre "
             f"o SNV {_snv} do DNIT; SP = KMZ da ARTESP; MG/PR/MS/RS = bases estaduais e critérios de "
             f"geo/complementos_tracados.csv. ")
            + "Extensão no traçado = comprimento da geometria (cálculo próprio)."
            + (f" ⚠ {NOTA_TRACADO[op]}" if op in NOTA_TRACADO else ""))

    t_ag = traf[traf.id_concessao == op]     # série da agência (ANTT/ARTESP/curadoria)
    t = t_ag
    m = pd.DataFrame()
    pasta_m = pasta_macro()
    st.markdown("### Tráfego")
    t_div = trafego_divulgado.como_trafego(op)   # série divulgada pela concessionária ao mercado (RI), se houver
    so_tri = t_div.empty and trafego_divulgado.tem_tri(op)    # concessionária só com planilha trimestral (Arteris)
    usar_conc = False
    if not t_div.empty or so_tri:
        rot_ag = f"Agência reguladora ({t_ag.fonte.iloc[0]})" if not t_ag.empty else "Agência reguladora"
        rot_conc = trafego_divulgado.rotulo_fonte(op) if not t_div.empty else trafego_divulgado.rotulo_fonte_tri(op)
        fonte_tr = st.radio(
            "Fonte do tráfego", [rot_ag, rot_conc], horizontal=True, key=f"op_fonte_traf_{op}",
            index=1 if t_ag.empty and not so_tri else 0,
            help="A concessionária divulga ao mercado (RI) o tráfego em veículos equivalentes, só o total da SPE "
                 "(sem praças e sem veículos físicos), e em alguns grupos a abertura entre leves e pesados. A agência "
                 "publica por praça. As duas séries podem diferir — ver 'Concessionária × agência reguladora' abaixo. "
                 "Vale para os gráficos desta seção; as métricas por veíc. eq. do bloco financeiro e as abas de "
                 "comparação seguem com a agência.")
        usar_conc = fonte_tr != rot_ag
        if usar_conc and not so_tri:
            t = t_div
        elif usar_conc:
            st.info("Esta concessionária divulga o tráfego por SPE só por trimestre. Volume, distribuição por praça e "
                    "crescimento seguem com a série da agência; a abertura por categoria da concessionária aparece "
                    "abaixo de Volume (frequência Trimestral, LTM ou Anual).")
    if t.empty:
        st.info("Sem tráfego publicado para esta SPE.")
    else:
        fonte = t.fonte.iloc[0]
        m = t.groupby("mes", as_index=False)[["veic_eq", "veic_total", "veic_pesado"]].sum().sort_values("mes")
        m["ltm"] = m.veic_eq.rolling(12).sum()
        pm = pracas_mensal(t)                     # praça x mês (calendário completo)
        n_pracas = pm.shape[1]
        ult = m.mes.max()

        # ---------- volume e distribuição por praça (mesma frequência)
        st.markdown("#### Volume")
        freq = st.radio("Frequência", ["Mensal", "Trimestral", "Últimos 12 meses (LTM)", "Anual (anos completos)"],
                        horizontal=True, key="op_freq",
                        help="Vale para os dois gráficos abaixo. Trimestral = soma dos 3 meses de cada trimestre (só "
                             "trimestres completos), sem acumular. LTM = soma móvel dos últimos 12 meses, um ponto por mês "
                             "(tira a sazonalidade). Anual = só anos com 12 meses publicados.")
        if freq == "Mensal":
            fig = go.Figure([go.Bar(x=m.mes, y=m.veic_eq, name="Veíc. equivalentes"),
                             go.Bar(x=m.mes, y=m.veic_total, name="Veíc. físicos", opacity=0.5)])
            fig.update_layout(barmode="group")
            dist = pm.dropna(how="all")
            dist.index = list(dist.index)
        elif freq == "Trimestral":
            tq = m.assign(tri=m.mes.dt.to_period("Q")).groupby("tri").agg(
                veic_eq=("veic_eq", "sum"), veic_total=("veic_total", "sum"), n=("mes", "count"))
            tq = tq[tq.n == 3].reset_index()
            tq["rot"] = [f"{p.quarter}T{str(p.year)[2:]}" for p in tq.tri]
            fig = go.Figure([go.Bar(x=tq.rot, y=tq.veic_eq, name="Veíc. equivalentes"),
                             go.Bar(x=tq.rot, y=tq.veic_total, name="Veíc. físicos", opacity=0.5)])
            fig.update_layout(barmode="group")
            fig.update_xaxes(type="category", categoryorder="array", categoryarray=tq.rot.tolist())
            dist = pm.dropna(how="all").groupby(pm.dropna(how="all").index.to_period("Q")).sum()
            dist = dist.loc[dist.index.isin(tq.tri)]
            dist.index = [f"{p.quarter}T{str(p.year)[2:]}" for p in dist.index]
        elif freq.startswith("Últimos 12"):
            lt_ = m.assign(ltm_total=m.veic_total.rolling(12).sum()).dropna(subset=["ltm"])
            fig = go.Figure([go.Scatter(x=lt_.mes, y=lt_.ltm, mode="lines", name="Veíc. equivalentes (LTM)", line=dict(width=3)),
                             go.Scatter(x=lt_.mes, y=lt_.ltm_total, mode="lines", name="Veíc. físicos (LTM)",
                                        line=dict(width=2, dash="dot"))])
            dist = pm.rolling(12, min_periods=12).sum().dropna(how="all")
            dist.index = list(dist.index)
        else:
            a = m.assign(ano=m.mes.dt.year).groupby("ano").agg(veic_eq=("veic_eq", "sum"), veic_total=("veic_total", "sum"),
                                                                n=("mes", "count"))
            a = a[a.n == 12].reset_index()
            fig = go.Figure([go.Bar(x=a.ano.astype(str), y=a.veic_eq, name="Veíc. equivalentes"),
                             go.Bar(x=a.ano.astype(str), y=a.veic_total, name="Veíc. físicos", opacity=0.5)])
            fig.update_layout(barmode="group")
            dist = pm.dropna(how="all").groupby(pm.dropna(how="all").index.year).sum()
            dist = dist.loc[dist.index.isin(a.ano)]
            dist.index = [str(x_) for x_ in dist.index]
        if t.veic_total.isna().all():          # fonte sem veículos físicos (série da concessionária)
            fig.data = tuple(tr_ for tr_ in fig.data if "físicos" not in (tr_.name or ""))
        v1, v2 = st.columns(2)
        v1.plotly_chart(layout(fig, f"Volume de tráfego (fonte: {fonte})", h=400), width="stretch")
        if n_pracas < 2:
            v2.info("Só uma praça publicada para esta SPE: sem distribuição por praça.")
        elif dist.empty:
            v2.info("Sem períodos completos nesta frequência para a distribuição por praça.")
        else:
            todas_p = v2.checkbox(f"Mostrar todas as {n_pracas} praças", value=n_pracas <= 12, key=f"op_dist_todas_{op}",
                                  help="Desmarcado: as 10 praças com mais tráfego nos últimos 12 meses e o resto em 'Outras praças'.")
            peso = pm[pm.index > ult - pd.DateOffset(months=12)].sum()
            dv = dist if todas_p else agrupar_pracas(dist, peso, 10)
            dv = dv[[c_ for c_ in dv.columns if dv[c_].sum() > 0]]
            dv = dv.div(dv.sum(axis=1).replace(0, np.nan), axis=0)
            if freq.startswith("Últimos 12"):
                fig = go.Figure([go.Scatter(x=dv.index, y=dv[c_], name=str(c_), mode="lines", stackgroup="um",
                                            line=dict(width=0.5), hovertemplate="%{y:.1%}") for c_ in dv.columns])
            else:
                fig = go.Figure([go.Bar(x=dv.index, y=dv[c_], name=str(c_), hovertemplate="%{y:.1%}") for c_ in dv.columns])
                fig.update_layout(barmode="stack", bargap=0.05)
                if freq != "Mensal":
                    fig.update_xaxes(type="category")
            fig.update_yaxes(range=[0, 1])
            v2.plotly_chart(layout(fig, "Distribuição do tráfego por praça (% dos veíc. eq.)", h=400, pct=True), width="stretch")
        st.caption("Distribuição = participação de cada praça nos veículos equivalentes do período (cálculo próprio sobre "
                   f"os dados da {fonte}). Praça que some ou aparece pode ser abertura, desativação ou só troca de nome na "
                   "fonte — a ANTT, por exemplo, renomeia praças e cria pórticos de free flow.")
        # abertura por categoria: da concessionária (fonte "concessionária") ou da ANTT (fonte agência, SPE na ANTT)
        if usar_conc:
            mx, rot_mx = trafego_divulgado.mix_concessionaria(op, freq), "concessionária"
        elif not t_ag.empty and t_ag.fonte.iloc[0] == "ANTT":
            mx, rot_mx = trafego_divulgado.mix_agencia(op, freq, ler("trafego_equivalente"), t_ag.mes.max()), "ANTT"
        else:
            mx, rot_mx = None, ""
        if mx is not None:
            st.markdown(f"#### Abertura por categoria ({rot_mx})")
            if "msg" in mx:
                st.info(mx["msg"])
            elif mx["v"].empty:
                st.info("Sem períodos completos nesta frequência para a abertura por categoria.")
            else:
                r_l, r_p = mx["rot"]
                f1, f2 = trafego_divulgado.figs_mix(mx, freq)
                if mx["x_data"]:
                    eixo_mensal(f1)
                    eixo_mensal(f2)
                w1, w2 = st.columns(2)
                w1.plotly_chart(layout(f1, f"{r_l} × {r_p} (veíc. equivalentes)", h=400), width="stretch")
                w2.plotly_chart(layout(f2, f"Participação de {r_p.lower()} nos veíc. equivalentes", h=400, pct=True),
                                width="stretch")
                st.caption(trafego_divulgado.legenda_mix(mx, freq))

        # ---------- crescimento: LTM (tira a sazonalidade) ou mensal, com opção de mesmas praças
        st.markdown("#### Crescimento")
        c1, c2, c3 = st.columns([1.1, 1.5, 1.7])
        modo_k = c1.radio("Medida", list(MODOS_CRESC), format_func=MODOS_CRESC.get, key="op_cresc_modo",
                          help="LTM = 12 meses acumulados (neutraliza a sazonalidade). Mensal a/a = cada mês contra o mesmo "
                               "mês do ano anterior (também neutraliza a sazonalidade, mas é mais ruidoso: feriados, dias "
                               "úteis). Mensal m/m = cada mês contra o anterior (contém sazonalidade).")
        mesmas = c1.toggle("Apenas mesmas praças", key="op_mesmas", disabled=n_pracas < 2,
                           help="Compara só as praças com tráfego nas duas pontas de cada comparação (no LTM: os 12 meses "
                                "completos nas duas janelas). Praça que entrou (ou saiu/foi renomeada) entre um período e "
                                "outro fica fora, e o crescimento não captura a abertura. Vale também para as medianas, a "
                                "cesta e a decomposição." if n_pracas >= 2 else "Só uma praça publicada para esta SPE.")
        ltm_m = modo_k.startswith("ltm")
        aa = modo_k != "ltm_bz"
        cmp_pib = c1.checkbox("Comparar com o PIB real", key="op_pib", disabled=modo_k == "mes_mm",
                              help="Sem PIB mensal: na comparação m/m não há série equivalente." if modo_k == "mes_mm" else None)
        decomp = c1.checkbox("Decompor por praça", key="op_decomp", disabled=n_pracas < 2,
                             help="Quanto cada praça somou (ou tirou) do crescimento total." if n_pracas >= 2
                             else "Só uma praça publicada para esta SPE.")
        outras = sorted(i for i in traf.id_concessao.unique() if i != op)
        ids_gr = [] if info["grupo"] == SEM_GRUPO else [i for i in cad[cad.grupo == info["grupo"]].id if i in outras]
        ids_rg = [i for i in cad[cad.regiao == info["regiao"]].id if i in outras]
        op_med = {f"Grupo {info['grupo']} (demais SPEs, {len(ids_gr)})": ids_gr,
                  f"Região {REGIOES.get(info['regiao'], info['regiao'])} (demais SPEs, {len(ids_rg)})": ids_rg,
                  f"Todas as SPEs da base (demais, {len(outras)})": outras}
        op_med = {k_: v_ for k_, v_ in op_med.items() if v_}
        meds = c2.multiselect("Comparar com a mediana de", list(op_med), key=f"op_cmp_med_{op}")
        cesta = c3.multiselect("Cesta de SPEs", outras, key=f"op_cesta_{op}",
                               format_func=lambda i: f"{nomes.get(i, i)} ({cad.set_index('id').grupo.get(i, '')})")
        cesta_modo = c3.radio("Mostrar a cesta como", ["Mediana da cesta", "Cada SPE"], horizontal=True,
                              key="op_cesta_modo", disabled=not cesta)

        ab_ = serie_aberta(t, traf if t.fonte.iloc[0] in set(traf.fonte) else t)
        niv_tot = cresc_pracas(pm, modo_k, mesmas, pm.index[0], ab_)[0].nivel.dropna()
        teste = cresc_pracas(pm, modo_k, mesmas, niv_tot.index[0] if len(niv_tot) else None, ab_)[0]
        if len(niv_tot) < 2 or (aa and teste.cresc.notna().sum() == 0):
            st.info("Tráfego publicado insuficiente para esta medida (" + (
                "precisa de 13 meses para o LTM" if ltm_m else "precisa de 2 meses no m/m e 13 no a/a")
                    + (" e de praças em comum nas duas pontas" if mesmas else "") + ").")
        else:
            xs_t = [f"{d:%m/%Y}" for d in niv_tot.index]
            p0, p1 = st.select_slider("Prazo analisado", options=xs_t, value=(xs_t[max(0, len(xs_t) - 61)], xs_t[-1]),
                                      key=f"op_traf_prazo_{op}_{'ltm' if ltm_m else 'mes'}")
            i0, i1 = xs_t.index(p0), xs_t.index(p1)
            meses_j = niv_tot.index[i0:i1 + 1]
            mes0, mes1 = meses_j[0], meses_j[-1]
            base_s = f"{mes0:%Y-%m-%d}"
            res, partes = cresc_pracas(pm, modo_k, mesmas, mes0 if modo_k == "ltm_bz" else None, ab_)
            gj = res.reindex(meses_j)
            anos_t = max((mes1 - mes0).days / 365.25, 1e-9)
            k_m = 1 if modo_k == "mes_mm" else 12
            C = cresc_por_spe(modo_k, mesmas, REF_ATE, base_s if modo_k == "ltm_bz" else None)
            if ltm_m:                                           # acumulado p0 → p1 (LTM contra LTM)
                acum_esta = cresc_pracas(pm, "ltm_bz", mesmas, mes0, ab_)[0].cresc.get(mes1, np.nan)
                Cbz = cresc_por_spe("ltm_bz", mesmas, REF_ATE, base_s)
                acum_pares = Cbz.loc[mes1] if mes1 in Cbz.index else pd.Series(dtype=float)
            resumo_t = []

            def linha_res(nome_, n_, serie=None, acum=None):
                if ltm_m:
                    if acum is None or pd.isna(acum) or i1 <= i0:
                        return
                    resumo_t.append({"Série": nome_, "SPEs": n_, "Acumulado": acum,
                                     "Ao ano (CAGR)": (1 + acum) ** (1 / anos_t) - 1 if acum > -1 else np.nan})
                else:
                    s_ = serie.dropna() if serie is not None else pd.Series(dtype=float)
                    if len(s_):
                        resumo_t.append({"Série": nome_, "SPEs": n_, f"Em {p1}": serie.iloc[-1],
                                         "Média no prazo": s_.mean()})

            nome_esta = f"{info['nome']} (veíc. eq. {'LTM' if ltm_m else 'mensal'}" + (", mesmas praças)" if mesmas else ")")
            cd_ = np.stack([gj.n_comp.fillna(0), gj.n_fora.fillna(0)], axis=-1)
            fig = go.Figure([go.Scatter(x=meses_j, y=gj.cresc, mode="lines" if ltm_m else "lines+markers",
                                        name=nome_esta, line=dict(width=3.5, color="#1f77b4"), customdata=cd_,
                                        hovertemplate="%{y:.1%} · %{customdata[0]:.0f} praças comparadas"
                                                      + (" · %{customdata[1]:.0f} fora (sem dado nas duas pontas)" if mesmas else "")
                                                      + "<extra></extra>")])
            linha_res("Esta SPE" + (" (mesmas praças)" if mesmas else ""), 1, gj.cresc, acum_esta if ltm_m else None)

            def serie_pares(ids_):
                """Crescimento de cada SPE do conjunto no recorte (mesma medida e mesmo critério de praças)."""
                cr = C.reindex(index=meses_j, columns=ids_) if len(C) else pd.DataFrame(index=meses_j, columns=ids_)
                ac = acum_pares.reindex(ids_).dropna() if ltm_m else pd.Series(dtype=float)
                return cr.astype(float), ac

            def add_med(nome_, ids_, cor, traco):
                cr, ac = serie_pares(ids_)
                n_ = cr.notna().sum(axis=1)
                y_ = cr.median(axis=1).where(n_ > 0)
                if y_.notna().any():
                    fig.add_trace(go.Scatter(x=meses_j, y=y_, mode="lines", name=nome_, line=dict(color=cor, dash=traco, width=2.5),
                                             customdata=n_, hovertemplate="%{y:.1%} · mediana de %{customdata} SPEs"))
                if ltm_m:
                    if len(ac):
                        linha_res(nome_, len(ac), acum=ac.median())
                else:
                    linha_res(nome_, int(n_.iloc[-1]) if len(n_) else 0, y_)

            cores_med = ["#ff7f0e", "#17becf", "#7f7f7f"]
            for (k_, ids_), cor_ in zip(op_med.items(), cores_med):
                if k_ in meds:
                    add_med("Mediana — " + k_.split(" (")[0], ids_, cor_, "dash")
            if cesta:
                if cesta_modo == "Mediana da cesta":
                    add_med(f"Mediana — cesta ({len(cesta)} SPEs)", cesta, "#d62728", "dashdot")
                else:
                    cr, ac = serie_pares(cesta)
                    for j_, i_ in enumerate(cesta):
                        fig.add_trace(go.Scatter(x=meses_j, y=cr[i_], mode="lines", name=nomes.get(i_, i_),
                                                 line=dict(width=1.6, color=PALETA[(j_ + 3) % len(PALETA)])))
                        linha_res(nomes.get(i_, i_), 1, cr[i_], ac.get(i_, np.nan) if ltm_m else None)
            if cmp_pib and modo_k != "mes_mm":
                pv = pd.read_csv(pasta_m / "pib_volume_trimestral.csv") if (pasta_m / "pib_volume_trimestral.csv").exists() else pd.DataFrame()
                if len(pv):
                    pv["data"] = [pd.Timestamp(a, 3 * q, 1) for a, q in zip(pv.ano, pv.tri)]
                    if ltm_m:
                        pv["acum4"] = pv.indice_volume.rolling(4).sum()
                        pv = pv.dropna(subset=["acum4"])
                        pv["cresc"] = pv.acum4.pct_change(4)
                    else:                                      # trimestre contra o mesmo trimestre do ano anterior
                        pv["acum4"] = pv.indice_volume
                        pv["cresc"] = pv.indice_volume.pct_change(4)
                    pv = pv[(pv.data >= mes0 - pd.DateOffset(months=2)) & (pv.data <= mes1)].copy()
                    if len(pv):
                        if not aa:
                            pv["cresc"] = pv.acum4 / pv.acum4.iloc[0] - 1
                        fig.add_trace(go.Scatter(x=pv.data, y=pv.cresc, mode="lines+markers",
                                                 name="PIB real (4 tri acum.)" if ltm_m else "PIB real (tri vs tri do ano anterior)",
                                                 line=dict(color="#2CA02C", dash="dot", width=2.5)))
                        if ltm_m and len(pv) > 1 and pv.acum4.iloc[0] > 0:
                            r_ = pv.acum4.iloc[-1] / pv.acum4.iloc[0]
                            anos_p = max((pv.data.iloc[-1] - pv.data.iloc[0]).days / 365.25, 1e-9)
                            resumo_t.append({"Série": f"PIB real ({pv.data.iloc[0]:%m/%Y} → {pv.data.iloc[-1]:%m/%Y})", "SPEs": np.nan,
                                             "Acumulado": r_ - 1, "Ao ano (CAGR)": r_ ** (1 / anos_p) - 1})
                        elif not ltm_m:
                            resumo_t.append({"Série": f"PIB real (último tri: {pv.data.iloc[-1]:%m/%Y})", "SPEs": np.nan,
                                             f"Em {p1}": pv.cresc.iloc[-1], "Média no prazo": pv.cresc.mean()})
            fig.add_hline(y=0, line_dash="dot", line_color="gray")
            eixo_mensal(fig)
            tit_med = {"ltm_aa": "a/a, 12 meses acumulados", "ltm_bz": "acumulado desde o início do prazo",
                       "mes_aa": "mensal, mês vs mesmo mês do ano anterior", "mes_mm": "mensal, mês vs mês anterior"}[modo_k]
            c_t1, c_t2 = st.columns([1.1, 2.4])
            c_t2.plotly_chart(layout(fig, f"Crescimento do tráfego {p0} → {p1} — {tit_med}"
                                     + (" — mesmas praças" if mesmas else ""), h=420, pct=True), width="stretch")
            if resumo_t:
                c_t1.markdown(f"**{p0} → {p1}** ({anos_t:.1f} anos)" + (" · mesmas praças" if mesmas else ""))
                cols_r = (["Acumulado", "Ao ano (CAGR)"] if ltm_m else [f"Em {p1}", "Média no prazo"])
                c_t1.dataframe(pd.DataFrame(resumo_t), hide_index=True, width="stretch",
                               column_config={"Série": st.column_config.TextColumn(width="medium"),
                                              "SPEs": st.column_config.NumberColumn(format="%d"),
                                              **{c_: st.column_config.NumberColumn(format="percent") for c_ in cols_r}})
                if not ltm_m:
                    c_t1.caption(f"'Em {p1}' = crescimento do último mês do prazo; 'Média no prazo' = média simples dos "
                                 "crescimentos mensais do recorte (medianas: média da linha da mediana).")
            st.caption("Escolha início e fim na barra 'Prazo analisado'. LTM = 12 meses acumulados (neutraliza a "
                       "sazonalidade); mês sem dado publicado derruba as somas de 12 meses que o contêm. Mensal a/a compara "
                       "cada mês com o mesmo mês do ano anterior; m/m, com o mês anterior (tem sazonalidade). "
                       "'Apenas mesmas praças' (cálculo próprio): em cada comparação, só entram as praças com tráfego nas "
                       "duas pontas (no LTM, os 12 meses completos nas duas janelas); praça que entrou, saiu ou foi "
                       "renomeada fica fora, e o 1º e o último mês de cada praça também (costumam ser parciais: início e fim de contrato, praça transferida) — o número de praças comparadas e de praças fora aparece ao passar o mouse. "
                       "Medianas (cálculo próprio, mesma medida e mesmo critério de praças): a cada mês, mediana das SPEs do "
                       "conjunto com dado nas duas pontas, sem contar esta SPE; o número de SPEs muda ao longo do tempo. "
                       "PIB real: IBGE (SIDRA 1620, índice de volume).")

            # decomposição do crescimento por praça
            if decomp and n_pracas >= 2:
                contrib = (partes["cur"] - partes["bas"]).where(partes["mask"]).div(partes["den"], axis=0).reindex(meses_j)
                contrib = contrib.loc[:, contrib.abs().sum() > 0]
                if contrib.empty:
                    st.info("Sem variação por praça no prazo escolhido.")
                else:
                    cg = agrupar_pracas(contrib, contrib.abs().mean(), 8)
                    fig = go.Figure([go.Bar(x=cg.index, y=cg[c_], name=str(c_), hovertemplate="%{y:+.1%}") for c_ in cg.columns])
                    fig.add_trace(go.Scatter(x=meses_j, y=gj.cresc.values, name="Crescimento total", mode="lines",
                                             line=dict(color="black", width=2.5)))
                    fig.update_layout(barmode="relative", bargap=0.1)
                    fig.add_hline(y=0, line_dash="dot", line_color="gray")
                    eixo_mensal(fig)
                    d1, d2 = st.columns([2.4, 1.1])
                    d1.plotly_chart(layout(fig, "Contribuição de cada praça ao crescimento — " + tit_med
                                           + (" — mesmas praças" if mesmas else ""), h=420, pct=True), width="stretch")
                    # tabela: LTM → LTM p0 vs LTM p1; mensal → p1 vs mês de comparação
                    if ltm_m:
                        pt = cresc_pracas(pm, "ltm_bz", mesmas, mes0, ab_)[1]
                        r0, r1 = f"LTM {p0}", f"LTM {p1}"
                        tit_tb = f"**{p0} → {p1}, por praça (LTM)**"
                    else:
                        pt = partes
                        mb_ = mes1 - pd.DateOffset(months=k_m)
                        r0, r1 = f"{mb_:%m/%Y}", f"{p1}"
                        tit_tb = f"**{r0} → {r1}, por praça (mês)**"
                    b0 = pt["bas"].loc[mes1].fillna(0)
                    b1 = pt["cur"].loc[mes1].fillna(0)
                    mk = pt["mask"].loc[mes1]
                    den_ = b0[mk].sum()
                    tb = pd.DataFrame({"Praça": b0.index, r0: b0.values, r1: b1.values})
                    tb["Variação"] = np.where(b0.values > 0, b1.values / np.where(b0.values > 0, b0.values, 1) - 1, np.nan)
                    tb["Contribuição (p.p. do total)"] = np.where(mk.values, (b1.values - b0.values) / den_ if den_ > 0 else np.nan, np.nan)
                    sit = np.where(b0.values <= 0, "nova", np.where(b1.values <= 0, "saiu", ""))
                    if mesmas:
                        sit = np.array([s_ if m_ else "fora da comparação" + (f" ({s_})" if s_ else (" (sem 12 meses completos)" if ltm_m else ""))
                                        for s_, m_ in zip(sit, mk.values)])
                    tb["Situação"] = sit
                    tb = tb[(tb[r0] > 0) | (tb[r1] > 0)]
                    tb = tb.reindex(tb["Contribuição (p.p. do total)"].abs().fillna(-1).sort_values(ascending=False).index)
                    d2.markdown(tit_tb)
                    d2.dataframe(tb, hide_index=True, width="stretch", height=380,
                                 column_config={r0: st.column_config.NumberColumn(format="localized"),
                                                r1: st.column_config.NumberColumn(format="localized"),
                                                "Variação": st.column_config.NumberColumn(format="percent"),
                                                "Contribuição (p.p. do total)": st.column_config.NumberColumn(format="percent")})
                    st.caption("Contribuição (cálculo próprio) = variação da praça ÷ tráfego total da base comparável "
                               "(12 meses antes no a/a, mês anterior no m/m, início do prazo na base zero). A soma das barras "
                               "dá o crescimento total (linha preta). Sem 'mesmas praças', praça nova entra com contribuição "
                               "igual a todo o seu volume (e, se for só renomeação, a praça com o nome antigo aparece com "
                               "contribuição negativa equivalente); com 'mesmas praças', as duas ficam fora.")

        pp = t[t.mes > ult - pd.DateOffset(months=12)].groupby("praca", as_index=False)[["veic_eq", "veic_total", "veic_pesado"]].sum()
        pp["pct_pesados"] = pp.veic_pesado / pp.veic_total
        with st.expander("Praças — últimos 12 meses"):
            st.dataframe(pp.sort_values("veic_eq", ascending=False), hide_index=True, width="stretch")

    # ---- tráfego divulgado pela concessionária x agência (conciliação e diferenças metodológicas)
    if not t_ag.empty and (not t_div.empty or so_tri):
        if not t_div.empty:
            trafego_divulgado.secao_comparativo(op, info["nome"], ler("trafego_equivalente"), ler("trafego_artesp"),
                                                layout, eixo_mensal, baixar_botao)
        else:
            trafego_divulgado.secao_comparativo_tri(op, info["nome"], ler("trafego_equivalente"),
                                                    ler("trafego_artesp"), layout, baixar_botao)
        with st.expander("Todas as SPEs com tráfego divulgado pela concessionária — LTM nas duas fontes"):
            rs_ = trafego_divulgado.resumo_todas(ler("trafego_equivalente"), ler("trafego_artesp"), nomes)
            if rs_.empty:
                st.info("Sem SPEs com as duas séries.")
            else:
                st.dataframe(rs_, hide_index=True, width="stretch",
                             column_config={"Último mês comum": st.column_config.DateColumn(format="MM/YYYY"),
                                            "LTM agência": st.column_config.NumberColumn(format="%.0f"),
                                            "LTM concessionária": st.column_config.NumberColumn(format="%.0f"),
                                            **{c_: st.column_config.NumberColumn(format="percent")
                                               for c_ in ("Concessionária ÷ agência (LTM)", "Razão mín. 24m", "Razão máx. 24m")}})
                st.caption("Cálculo próprio. LTM = 12 meses até o último mês com as duas séries (mês provavelmente "
                           "incompleto na agência fica fora). ARTESP: só pagantes. Base 'trimestral' (Arteris): LTM = "
                           "4 trimestres até o último trimestre com as duas séries, e as razões mín./máx. são dos "
                           "últimos 8 trimestres.")

    # ---- financeiro CVM
    st.markdown("### Financeiro (CVM)")
    fo = fin[fin["id"] == op] if not fin.empty else pd.DataFrame()
    if fo.empty:
        if reg is not None and not bool(reg["registro_cvm"]):
            st.warning("SPE sem registro na CVM: sem demonstrações financeiras públicas estruturadas.")
        elif fin.empty:
            st.info("Dados financeiros da CVM ainda não coletados (workflow financeiro-spes no coletor).")
        else:
            st.warning("Sem DFP/ITR estruturada desta SPE na CVM (sem registro ou sem CNPJ casado no cadastro).")
    else:
        per = st.radio("Periodicidade", ["Anual", "LTM (trimestral móvel)"], horizontal=True, key="op_per")
        d = fo[fo.tipo == ("anual" if per == "Anual" else "ltm")].sort_values("dt_fim").copy()
        d["x"] = periodo_rotulo(d)
        if d.empty:
            st.info("Sem períodos nesta periodicidade.")
        else:
            # ---------- painel de comparação: vale para todos os gráficos da seção
            tipo_f = d.tipo.iloc[0]
            base_f = fin[(fin.tipo == tipo_f) & (fin.id != op)].copy()
            base_f["ebitda_aj_por_veq"] = div(base_f.ebitda_aj * 1e6, base_f.veic_eq)
            d["ebitda_aj_por_veq"] = div(d.ebitda_aj * 1e6, d.veic_eq)
            ids_f = sorted(set(base_f.id), key=lambda i: nomes.get(i, i))
            ids_f_gr = [] if info["grupo"] == SEM_GRUPO else [i for i in ids_f if cad.set_index("id").grupo.get(i) == info["grupo"]]
            ids_f_rg = [i for i in ids_f if cad.set_index("id").regiao.get(i) == info["regiao"]]
            st.markdown("**Comparação** — vale para todos os gráficos abaixo")
            f1, f2 = st.columns([1.3, 1.7])
            op_med_f = {f"Grupo {info['grupo']} (demais SPEs, {len(ids_f_gr)})": ("Grupo " + str(info["grupo"]), ids_f_gr, "#ff7f0e"),
                        f"Região {REGIOES.get(info['regiao'], info['regiao'])} (demais SPEs, {len(ids_f_rg)})":
                            ("Região " + REGIOES.get(info["regiao"], str(info["regiao"])), ids_f_rg, "#17becf"),
                        f"Todas as SPEs com CVM (demais, {len(ids_f)})": ("Todas as SPEs", ids_f, "#7f7f7f")}
            op_med_f = {k_: v_ for k_, v_ in op_med_f.items() if v_[1]}
            meds_f = f1.multiselect("Comparar com a mediana de", list(op_med_f), key=f"op_fin_med_{op}",
                                    default=[k_ for k_ in op_med_f if not k_.startswith("Região")])
            cesta_f = f2.multiselect("Cesta de SPEs", ids_f, key=f"op_fin_cesta_{op}",
                                     format_func=lambda i: f"{nomes.get(i, i)} ({cad.set_index('id').grupo.get(i, '')})")
            cesta_modo_f = f2.radio("Mostrar a cesta como", ["Mediana da cesta", "Cada SPE"], horizontal=True,
                                    key="op_fin_cesta_modo", disabled=not cesta_f)
            conj_f = [(f"Mediana — {op_med_f[k_][0]}", op_med_f[k_][1], op_med_f[k_][2], "dash") for k_ in meds_f]
            if cesta_f:
                if cesta_modo_f == "Mediana da cesta":
                    conj_f.append((f"Mediana — cesta ({len(cesta_f)} SPEs)", cesta_f, "#d62728", "dashdot"))
                else:
                    conj_f += [(nomes.get(i_, i_), [i_], PALETA[(j_ + 3) % len(PALETA)], "dot") for j_, i_ in enumerate(cesta_f)]
            st.caption("Medianas (cálculo próprio) das SPEs com DFP/ITR na CVM no mesmo período e periodicidade, sem contar esta "
                       "SPE; o número de SPEs em cada ponto aparece ao passar o mouse. Gráficos em R$ mm não recebem mediana "
                       "(SPEs de tamanhos muito diferentes): a comparação deles é feita pelas versões normalizadas — margens, "
                       "por veículo equivalente, por km, conversão em caixa e % da dívida no curto prazo.")

            def add_comp(fig_, col, pct_=False, yaxis=None, sufixo=""):
                """Acrescenta ao gráfico a mediana de `col` em cada conjunto escolhido no painel (ou cada SPE da cesta)."""
                fmt_ = ".1%" if pct_ else ",.2f"
                for nome_, ids_, cor_, traco_ in conj_f:
                    gb_ = base_f[base_f.id.isin(ids_)].groupby("dt_fim")[col]
                    y_ = d.dt_fim.map(gb_.median())
                    n_ = d.dt_fim.map(gb_.count()).fillna(0).astype(int)
                    if y_.notna().any():
                        fig_.add_trace(go.Scatter(x=d.x, y=y_, name=nome_ + sufixo, mode="lines+markers", yaxis=yaxis,
                                                  line=dict(color=cor_, dash=traco_, width=2), marker=dict(size=5),
                                                  customdata=n_, hovertemplate=f"%{{y:{fmt_}}} · %{{customdata}} SPE(s)"))

            ROT_F = {**ROT, "margem_ebitda_aj": "Margem EBITDA aj.", "margem_ebitda_aj_pos_arrend": "Margem EBITDA aj. pós-arrend.",
                     "ebitda_aj_por_veq": "EBITDA aj. por veíc. eq. (R$)"}
            k1, k2 = st.columns(2)
            fig = go.Figure([go.Bar(x=d.x, y=d.receita_aj, name="Receita líquida ajustada"),
                             go.Bar(x=d.x, y=d.ebitda_aj, name="EBITDA ajustado"),
                             go.Bar(x=d.x, y=d.ebitda_aj_pos_arrend, name="EBITDA aj. pós-arrendamento")])
            k1.plotly_chart(layout(fig, "Receita e EBITDA ajustados (R$ mm)", x=True), width="stretch")
            v_mg = k2.selectbox("Margem comparada", ["margem_ebitda_aj", "margem_ebitda_aj_pos_arrend"],
                                format_func=lambda k: ROT_F[k], key="op_fin_cmp_mg")
            fig = go.Figure([go.Scatter(x=d.x, y=d.margem_ebitda_aj, name="Margem EBITDA aj.", mode="lines+markers", line=dict(width=3)),
                             go.Scatter(x=d.x, y=d.margem_ebitda_aj_pos_arrend, name="Margem pós-arrend.", mode="lines+markers", line=dict(width=3))])
            add_comp(fig, v_mg, pct_=True)
            k2.plotly_chart(layout(fig, f"Margens — medianas: {ROT_F[v_mg].lower()}", pct=True, x=True), width="stretch")
            if "receita_construcao_estimada" in d and d["receita_construcao_estimada"].fillna(False).astype(bool).any():
                est_ = d[d["receita_construcao_estimada"].fillna(False).astype(bool)]
                st.warning("Receita de construção **estimada** (não identificada na DRE/DVA/DFC desta SPE) em: "
                           + ", ".join(est_["x"].astype(str)) + ". Estimativa própria = capex da DFC × fator histórico "
                           "(mediana de receita de construção ÷ capex nas SPEs em que ela é identificada).")
            if "receita_construcao_diferenca" in d and d["receita_construcao_diferenca"].fillna(False).astype(bool).any():
                dif_ = d[d["receita_construcao_diferenca"].fillna(False).astype(bool)]
                st.info("Receita de construção **pelo ano fechado** (o ITR não trouxe a linha, mas a DFP do ano trouxe) em: "
                        + ", ".join(dif_["x"].astype(str)) + ". Cálculo próprio: construção do ano (DFP) − trimestres "
                        "identificados; com mais de um trimestre sem a linha, o restante é rateado pelo capex desses "
                        "trimestres. No LTM, soma dos 4 trimestres.")
            if "fonte_construcao" in d and d["fonte_construcao"].fillna("").str.contains("não estimada").any():
                ne_ = d[d["fonte_construcao"].fillna("").str.contains("não estimada")]
                st.caption("Sem construção identificada e sem estimativa (construção estimada ≥ 90% da receita, típico de "
                           "pré-operação) — a receita pode conter construção em: " + ", ".join(ne_["x"].astype(str)) + ".")
            st.caption("Receita líquida ajustada = receita líquida sem receita de construção (ICPC 01; identificada na DRE, "
                       "DVA ou DFC; trimestre sem a linha = ano fechado (DFP) − trimestres identificados; sem DFP que a "
                       "identifique, estimada pelo capex). EBITDA ajustado = EBIT + D&A − margem de construção + constituição da provisão de "
                       "manutenção (ajuste não caixa da DFC; atualização monetária/AVP pura fica de fora por ser financeira). "
                       "Pós-arrendamento = − pagamentos de arrendamento (principal + juros) da DFC.")
            # receita e EBITDA normalizados (comparáveis entre SPEs de tamanhos diferentes)
            n1, n2 = st.columns([1, 2.4])
            un_nm = n1.radio("Receita/EBITDA por unidade", ["Por veículo equivalente", "Por km de rodovia"], horizontal=True,
                             key="op_fin_cmp_unid")
            opc_nm = (["tarifa_media", "ebitda_aj_por_veq"] if un_nm.startswith("Por veículo")
                      else ["receita_aj_por_km", "ebitda_aj_por_km"])
            v_nm = n1.selectbox("Indicador", opc_nm, format_func=lambda k: ROT_F[k], key=f"op_fin_cmp_norm_{opc_nm[0]}")
            if un_nm.startswith("Por km") and pd.isna(pd.to_numeric(info["km_cadastro"], errors="coerce")):
                n1.caption("⚠ Extensão (km) não cadastrada para esta SPE: sem valor por km.")
            n1.caption("Tarifa média = receita líquida ajustada ÷ veículos equivalentes do mesmo período; EBITDA por veíc. eq. "
                       "idem. Por km = valor do período ÷ extensão concedida no cadastro (km). Cálculo próprio.")
            fig = go.Figure([go.Bar(x=d.x, y=d[v_nm], name="Esta SPE", marker_color="#1f77b4", opacity=0.85)])
            add_comp(fig, v_nm)
            n2.plotly_chart(layout(fig, f"{ROT_F[v_nm]} — SPE vs. comparação", h=360, x=True), width="stretch")
            # crescimento vs macro
            st.markdown("**Crescimento vs. PIB nominal, IPCA e dólar**")
            g1, g2 = st.columns([1, 2])
            modo_f = g1.radio("Medida", ["a/a", "Base 100"], horizontal=True, key="op_fin_modo")
            vars_c = g1.multiselect("Variáveis", ["receita_aj", "ebitda_aj", "ebitda_aj_pos_arrend"],
                                    default=["receita_aj", "ebitda_aj"], format_func=lambda k: ROT[k], key="op_fin_vars")
            macro_sel = g1.multiselect("Macro", macro_aba.OPCOES_MACRO, default=["PIB nominal", "IPCA"], key="op_fin_macro")
            v_cr = g1.selectbox("Variável comparada com as medianas", ["receita_aj", "ebitda_aj", "ebitda_aj_pos_arrend"],
                                format_func=lambda k: ROT[k], key="op_fin_cmp_cr", disabled=not conj_f)
            xs = list(d.x)
            if len(xs) > 1:
                p0, p1 = g1.select_slider("Prazo analisado", options=xs, value=(xs[max(0, len(xs) - 6)] if per == "Anual" else xs[max(0, len(xs) - 21)], xs[-1]),
                                          key=f"op_fin_prazo_{op}_{per}")
            else:
                p0 = p1 = xs[0]
            i0, i1 = xs.index(p0), xs.index(p1)
            janela = xs[i0:i1 + 1]
            fins = pd.Series(d.dt_fim.to_numpy(), index=d.x.to_numpy())
            fig = go.Figure()
            resumo = []
            anos_j = max((d.dt_fim.iloc[i1] - d.dt_fim.iloc[i0]).days / 365.25, 1e-9)
            for v in vars_c:
                s = pd.Series(d[v].to_numpy(), index=d.x.to_numpy())
                if modo_f == "a/a":           # a/a calculado na série inteira e depois recortado (o 1º período da janela tem variação)
                    y = (s.pct_change() if per == "Anual" else s / s.shift(4) - 1).loc[janela]
                else:
                    sj = s.loc[janela]
                    b0 = sj.first_valid_index()
                    y = 100 * sj / sj[b0] if b0 is not None and sj[b0] > 0 else sj * np.nan
                fig.add_trace(go.Scatter(x=y.index, y=y.values, mode="lines+markers", name=ROT[v]))
                a_, b_ = s.loc[p0], s.loc[p1]
                ok_ = pd.notna(a_) and pd.notna(b_) and a_ > 0 and b_ > 0
                resumo.append({"Série": ROT[v], "Acumulado": b_ / a_ - 1 if ok_ else np.nan,
                               "Ao ano (CAGR)": (b_ / a_) ** (1 / anos_j) - 1 if ok_ and i1 > i0 else np.nan})
            if macro_sel:
                try:
                    niv = macro_aba.niveis_macro(fins, 12, False, pasta_m)
                    if modo_f == "a/a":
                        ant = macro_aba.niveis_macro(fins - pd.DateOffset(years=1), 12, False, pasta_m)
                    for nome in macro_sel:
                        if modo_f == "a/a":
                            y = (niv[nome] / ant[nome] - 1).loc[janela]
                        else:
                            nj = niv[nome].loc[janela]
                            b0 = nj.first_valid_index()
                            y = 100 * nj / nj[b0] if b0 is not None else nj
                        fig.add_trace(macro_aba.go_scatter(list(y.index), y.values, nome))
                        a_, b_ = niv[nome].loc[p0], niv[nome].loc[p1]
                        ok_ = pd.notna(a_) and pd.notna(b_) and a_ > 0
                        resumo.append({"Série": nome, "Acumulado": b_ / a_ - 1 if ok_ else np.nan,
                                       "Ao ano (CAGR)": (b_ / a_) ** (1 / anos_j) - 1 if ok_ and i1 > i0 else np.nan})
                except Exception as e:  # noqa: BLE001
                    st.caption(f"Macro indisponível: {e}")
            # medianas do crescimento: crescimento de cada SPE primeiro, mediana depois
            if conj_f:
                bv = base_f[["id", "dt_fim", v_cr]].rename(columns={v_cr: "v"})
                dts_j = [fins[x_] for x_ in janela]
                if modo_f == "a/a":
                    ant_ = bv.assign(dt_fim=bv.dt_fim + pd.DateOffset(years=1)).rename(columns={"v": "v0"})
                    cr_ = bv.merge(ant_, on=["id", "dt_fim"], how="inner")
                    cr_["y"] = np.where(cr_.v0 > 0, cr_.v / cr_.v0.where(cr_.v0 > 0) - 1, np.nan)
                else:
                    b0_ = bv[bv.dt_fim == fins[p0]].set_index("id").v
                    cr_ = bv.assign(v0=bv.id.map(b0_))
                    cr_["y"] = np.where(cr_.v0 > 0, 100 * cr_.v / cr_.v0.where(cr_.v0 > 0), np.nan)
                cr_ = cr_[cr_.dt_fim.isin(dts_j)]
                v_p0 = bv[bv.dt_fim == fins[p0]].set_index("id").v
                v_p1 = bv[bv.dt_fim == fins[p1]].set_index("id").v
                ac_ = (v_p1 / v_p0.where(v_p0 > 0) - 1).where(v_p1 > 0).dropna()
                rotulo_v = ROT[v_cr].split(" (")[0]
                for nome_, ids_, cor_, traco_ in conj_f:
                    gb_ = cr_[cr_.id.isin(ids_)].groupby("dt_fim").y
                    y_ = pd.Series([gb_.median().get(t_, np.nan) for t_ in dts_j], index=janela)
                    n_ = [int(gb_.count().get(t_, 0)) for t_ in dts_j]
                    if y_.notna().any():
                        fig.add_trace(go.Scatter(x=janela, y=y_.values, mode="lines+markers", name=f"{nome_} ({rotulo_v})",
                                                 line=dict(color=cor_, dash=traco_, width=2), marker=dict(size=5), customdata=n_,
                                                 hovertemplate=("%{y:.1%}" if modo_f == "a/a" else "%{y:.1f}") + " · %{customdata} SPE(s)"))
                    a_ids = ac_[ac_.index.isin(ids_)]
                    if len(a_ids) and i1 > i0:
                        med_ = a_ids.median()
                        resumo.append({"Série": f"{nome_} ({rotulo_v})" + (f" · {len(a_ids)} SPEs" if len(ids_) > 1 else ""),
                                       "Acumulado": med_, "Ao ano (CAGR)": (1 + med_) ** (1 / anos_j) - 1 if med_ > -1 else np.nan})
            if modo_f == "a/a":
                fig.add_hline(y=0, line_dash="dot", line_color="gray")
            g2.plotly_chart(layout(fig, f"Crescimento {p0} → {p1} — " + ("contra o mesmo período do ano anterior" if modo_f == "a/a" else "acumulado (base 100 no início)"),
                                   pct=modo_f == "a/a", x=True), width="stretch")
            if resumo and i1 > i0:
                g1.markdown(f"**{p0} → {p1}** ({anos_j:.1f} anos)")
                g1.dataframe(pd.DataFrame(resumo), hide_index=True, width="stretch",
                             column_config={"Série": st.column_config.TextColumn(width="large"),
                                            "Acumulado": st.column_config.NumberColumn(format="percent"),
                                            "Ao ano (CAGR)": st.column_config.NumberColumn(format="percent")})
            g2.caption("Escolha o início e o fim na barra 'Prazo analisado'. Acumulado e CAGR comparam o nível do fim com o do "
                       "início (cálculo próprio). Medianas: crescimento de cada SPE primeiro (a/a contra o mesmo período do ano "
                       "anterior; base 100 no início do prazo), mediana depois; só entram SPEs com valor positivo na base. Na "
                       "tabela, mediana dos acumulados das SPEs com dado positivo nas duas pontas. Macro no mesmo recorte (12 meses até a data de fim): IPCA e R\\$/US\\$ pela média "
                       "do período; PIB nominal = volume (IBGE) × nível médio de preços (IPCA). R\\$/US\\$ positivo = real se "
                       "desvalorizou. Fonte macro: IBGE e BCB.")

            # conversão do EBITDA ajustado em FCO
            st.markdown("**Conversão do EBITDA ajustado em caixa (FCO)**")
            k1, k2 = st.columns(2)
            fig = go.Figure([go.Bar(x=d.x, y=d.ebitda_aj, name="EBITDA ajustado", opacity=0.5),
                             go.Bar(x=d.x, y=d.ebitda_aj_pos_arrend, name="EBITDA aj. pós-arrendamento", opacity=0.75),
                             go.Bar(x=d.x, y=d.fco_comp_pos_arrend, name="FCO comparável pós-arrendamento", opacity=0.95)])
            k1.plotly_chart(layout(fig, "EBITDA ajustado e FCO (R$ mm)", h=380, x=True), width="stretch")
            fig = go.Figure([go.Scatter(x=d.x, y=d.conversao_fco, name="Esta SPE", mode="lines+markers", line=dict(width=3))])
            add_comp(fig, "conversao_fco", pct_=True)
            fig.add_hline(y=1, line_dash="dot", line_color="gray")
            k2.plotly_chart(layout(fig, "Conversão: FCO comp. pós-arrend. ÷ EBITDA aj. pós-arrend.", h=380, pct=True, x=True),
                            width="stretch")
            st.caption("Parte do EBITDA ajustado de rodovia. FCO comparável = FCO "
                       "reportado sem juros e dividendos pagos/recebidos que a empresa classifica no operacional; aqui também "
                       "sem os pagamentos de arrendamento (principal + juros), para ficar na mesma base do EBITDA ajustado "
                       "pós-arrendamento. Abaixo de 100%: parte do EBITDA ficou em capital de giro, IR/CS pagos e no pagamento "
                       "da provisão de manutenção (que está no FCO, mas foi somada de volta ao EBITDA ajustado). Vazio com "
                       "EBITDA ≤ 0. Cálculo próprio.")

            # prazos, ciclo e perfil da dívida
            st.markdown("**Prazos, ciclo financeiro e perfil de vencimentos**")
            k1, k2 = st.columns(2)
            v_pz = k1.selectbox("Prazo comparado", ["ciclo_financeiro_dias", "pmr_dias", "pmp_dias"],
                                format_func=lambda k: ROT[k], key="op_fin_cmp_pz")
            fig = go.Figure()
            for c_, cor_ in (("pmr_dias", "#1f77b4"), ("pmp_dias", "#9467bd"), ("ciclo_financeiro_dias", "#2ca02c")):
                fig.add_trace(go.Scatter(x=d.x, y=d[c_], name=ROT[c_], mode="lines+markers", line=dict(color=cor_, width=3)))
            add_comp(fig, v_pz, sufixo=f" ({ROT[v_pz].split(' (')[0]})")
            k1.plotly_chart(layout(fig, f"Prazos médios e ciclo financeiro (dias) — medianas: {ROT[v_pz].split(' (')[0]}", h=400, x=True),
                            width="stretch")
            k2.markdown("&nbsp;")
            k2.caption("Linha (eixo da direita): % da dívida no curto prazo, com as medianas da comparação.")
            fig = go.Figure([go.Bar(x=d.x, y=d.divida_cp, name="Curto prazo (BP 2.01.04)"),
                             go.Bar(x=d.x, y=d.divida_lp, name="Longo prazo (BP 2.02.01)"),
                             go.Scatter(x=d.x, y=d.pct_divida_cp, name="% no curto prazo (esta SPE)", yaxis="y2", mode="lines+markers",
                                        line=dict(color="#d4a017", width=3))])
            add_comp(fig, "pct_divida_cp", pct_=True, yaxis="y2", sufixo=" (% CP)")
            fig.update_layout(barmode="stack", yaxis2=dict(overlaying="y", side="right", tickformat=".0%", showgrid=False,
                                                           rangemode="tozero"))
            k2.plotly_chart(layout(fig, "Empréstimos e financiamentos: curto x longo prazo (R$ mm) e % no curto prazo", h=400, x=True),
                            width="stretch")
            st.caption("PMR = clientes ÷ receita líquida ajustada × dias; PMP = fornecedores ÷ custo (sem construção) × dias; "
                       "ciclo financeiro = PMR − PMP (concessão não tem estoque relevante). Tracejados: medianas da comparação "
                       "escolhida no painel, para o prazo selecionado. Cálculo próprio sobre a CVM.")
            deb_o = deb[deb["id"] == op] if not deb.empty else pd.DataFrame()
            if len(deb_o):
                cdo = custo_debentures(deb_o, pj, sob_td)
                cdo["ano_venc"] = cdo.vencimento.dt.year
                k1, k2 = st.columns([1, 1.4])
                v = cdo.groupby("ano_venc", as_index=False).saldo_rs_mm.sum()
                k1.plotly_chart(layout(px.bar(v, x="ano_venc", y="saldo_rs_mm", labels={"ano_venc": "", "saldo_rs_mm": "R$ mm"}),
                                       "Debêntures: saldo por ano de vencimento final", x=True), width="stretch")
                _cols_deb = ["codigo", "remuneracao", "data_emissao", "vencimento", "saldo_rs_mm", "prazo_anos", "taxa_contratada",
                             "taxa_mercado", "spread_emissao", "soberano_emissao", "spread_na_emissao", "spread_mercado",
                             "nominal_emissao", "nominal_mercado"]
                _num_deb = [c_ for c_ in _cols_deb if c_ not in ("codigo", "remuneracao", "data_emissao", "vencimento")]
                _tb_deb = cdo[[c_ for c_ in _cols_deb if c_ in cdo]].copy()
                for c_ in ("data_emissao", "vencimento"):
                    if c_ in _tb_deb:
                        _tb_deb[c_] = pd.to_datetime(_tb_deb[c_], errors="coerce").dt.date
                k2.dataframe(_tb_deb.sort_values("vencimento").round({c_: 2 for c_ in _num_deb}), hide_index=True, width="stretch",
                             column_config={
                                 "data_emissao": "Emissão", "vencimento": "Vencimento", "saldo_rs_mm": "Saldo (R$ mm)",
                                 "prazo_anos": "Prazo atual (anos)", "taxa_contratada": "Taxa emissão",
                                 "taxa_mercado": "Taxa mercado", "spread_emissao": "Spread emissão s/ soberano atual",
                                 "soberano_emissao": "Soberano na emissão", "spread_na_emissao": "Spread emissão s/ soberano na emissão",
                                 "spread_mercado": "Spread mercado s/ soberano atual", "nominal_emissao": "Nominal emissão",
                                 "nominal_mercado": "Nominal mercado"})
                k2.caption(f"Fonte: {fonte_deb}. Vencimento final (sem a curva de amortização da escritura). Spreads em p.p. "
                           "(CDI+: spread sobre o CDI, igual nas duas versões). **Soberano atual** = ETTJ ANBIMA de hoje na "
                           "duration atual. **Soberano na emissão** = taxa do Tesouro Direto (NTN-B para IPCA+; LTN/NTN-F para "
                           "prefixadas) na data de emissão da escritura, interpolada no prazo original (vencimento − emissão); "
                           "vazio antes de 2005 (início da série). Cálculo próprio.")
                # comparação: esta SPE x demais SPEs do grupo x universo de concessionárias de rodovias
                cd_all = custo_debentures(deb.drop_duplicates("codigo"), pj, sob_td)
                cd_all["grupo"] = cd_all["id"].map(cad.set_index("id").grupo)
                cods = set(deb_o.codigo)
                # conjuntos do painel de comparação (sem esta SPE); aqui ponderado pelo saldo, não mediana
                ids_deb = {}
                for k_ in meds_f:
                    rot_c, _ids, _cor = op_med_f[k_]
                    ids_deb[rot_c] = (set(cad[cad.grupo == info["grupo"]].id) if rot_c.startswith("Grupo")
                                      else set(cad[cad.regiao == info["regiao"]].id) if rot_c.startswith("Região")
                                      else set(cad.id), _cor)
                if cesta_f:
                    if cesta_modo_f == "Mediana da cesta":
                        ids_deb[f"Cesta ({len(cesta_f)} SPEs)"] = (set(cesta_f), "#d62728")
                    else:
                        for j_, i_ in enumerate(cesta_f):
                            ids_deb[nomes.get(i_, i_)] = ({i_}, PALETA[(j_ + 3) % len(PALETA)])
                conjuntos = {"Esta SPE": (cd_all[cd_all.codigo.isin(cods)], "#1f77b4")}
                for rot_c, (ids_c, cor_c) in ids_deb.items():
                    conjuntos[rot_c] = (cd_all[cd_all["id"].isin(ids_c) & ~cd_all.codigo.isin(cods)], cor_c)
                tabs_c, cores_c = [], []
                for nome_c, (dfc, cor_c) in conjuntos.items():
                    if len(dfc):
                        r_c = resumo_custo(dfc)
                        r_c.insert(0, "Conjunto", nome_c + (f" · {dfc['id'].nunique()} SPEs" if nome_c != "Esta SPE" else ""))
                        tabs_c.append(r_c)
                        cores_c.append(cor_c)
                if tabs_c:
                    comp_d = pd.concat(tabs_c, ignore_index=True)
                    st.markdown("**Remuneração da dívida: esta SPE vs. conjuntos do painel de comparação** (debêntures, ponderado pelo saldo)")
                    q1, q2 = st.columns([1, 1.6])
                    med_d = q1.radio("Medida", ["Spread mercado s/ soberano (p.p.)", "Spread emissão s/ soberano atual (p.p.)",
                                                "Spread emissão s/ soberano na emissão (p.p.)",
                                                "Custo nominal mercado (% a.a.)", "Custo nominal emissão (% a.a.)",
                                                "Spread nominal mercado s/ pré (p.p.)", "Spread nominal emissão s/ pré (p.p.)"],
                                     key="op_deb_med")
                    g_d = comp_d[comp_d.Indexador != "Outros"].copy()
                    g_d["Indexador"] = g_d.Indexador.str.replace(" (nominal equivalente)", "", regex=False)
                    fig = px.bar(g_d, x="Indexador", y=med_d, color="Conjunto", barmode="group", text_auto=".2f",
                                 color_discrete_sequence=cores_c,
                                 labels={"Indexador": "", med_d: ""})
                    q2.plotly_chart(layout(fig, med_d, h=380), width="stretch")
                    q1.caption("Spreads por indexador: CDI+ = spread sobre o CDI; IPCA+ e prefixada = taxa − ETTJ ANBIMA no "
                               "mesmo prazo ('na emissão': taxa − Tesouro Direto na data de emissão, prazo original). 'Total' usa o custo nominal equivalente (todas as classes na curva de hoje). "
                               f"Conjuntos = debêntures das demais SPEs de cada conjunto do painel (base: {cd_all.codigo.nunique()} "
                               "papéis de SPEs com CNPJ); como as taxas dependem do saldo, aqui vale a média ponderada pelo saldo, "
                               "não a mediana. Cálculo próprio.")
                    with st.expander("Tabela da comparação"):
                        st.dataframe(comp_d.round(2), hide_index=True, width="stretch")

            # capex
            st.markdown("**Capex e capex de manutenção**")
            k1, k2 = st.columns(2)
            fig = go.Figure([go.Bar(x=d.x, y=d.capex, name="Capex"), go.Bar(x=d.x, y=d.capex_manut, name="Capex de manutenção")])
            k1.plotly_chart(layout(fig, "Capex (R$ mm)", x=True), width="stretch")
            aprox = d[d.capex_manut_aprox.astype(bool)].x.tolist()
            k1.caption("Capex = aquisições de imobilizado, intangível e ativo de contrato (DFC). Capex de manutenção = "
                       "pagamento/utilização da provisão de manutenção na DFC."
                       + (f" **Aproximado** (pagamento não identificado na DFC; saldo inicial + ajuste da DFC − saldo final) em: "
                          f"{', '.join(aprox)}." if aprox else ""))
            # benchmark capex por VEQ e por km — todos os períodos
            metr_b = k2.selectbox("Indicador de capex", ["capex_por_veq", "capex_manut_por_veq", "capex_por_km", "capex_manut_por_km"],
                                  format_func=lambda k: ROT[k], key="op_bench")
            fig = go.Figure([go.Bar(x=d.x, y=d[metr_b], name="Esta SPE", marker_color="#1f77b4", opacity=0.85)])
            add_comp(fig, metr_b)
            k2.plotly_chart(layout(fig, f"{ROT[metr_b]} — SPE vs. comparação", h=380, x=True), width="stretch")
            k2.caption("Medianas/cesta do painel de comparação. Por veículo equivalente usa o tráfego do mesmo período; por "
                       "km, a extensão do cadastro. Cálculo próprio.")

            # ICSD e alavancagem
            st.markdown("**ICSD e alavancagem**")
            k1, k2 = st.columns(2)
            v_ic = k1.selectbox("ICSD comparado", ["icsd", "icsd_sem_manut", "icsd_arr", "icsd_arr_sem_manut"],
                                format_func=lambda k: ROT[k], key="op_fin_cmp_icsd")
            v_dl = k2.selectbox("Alavancagem comparada", ["dl_ebitda_aj_ifrs16", "dl_ebitda_aj_pre_ifrs16"],
                                format_func=lambda k: ROT[k], key="op_fin_cmp_dl")
            AZ, LJ = "#2E6FBA", "#E69F00"
            fig = go.Figure([
                go.Scatter(x=d.x, y=d.icsd, mode="lines+markers", name="(1) Regra geral — com capex de manutenção",
                           line=dict(width=3, color=AZ)),
                go.Scatter(x=d.x, y=d.icsd_sem_manut, mode="lines+markers", name="(1) Regra geral — sem pagamento da provisão",
                           line=dict(dash="dash", color=AZ)),
                go.Scatter(x=d.x, y=d.icsd_arr, mode="lines+markers", name="(2) Arrend. no denominador — com capex de manutenção",
                           line=dict(width=3, color=LJ)),
                go.Scatter(x=d.x, y=d.icsd_arr_sem_manut, mode="lines+markers", name="(2) Arrend. no denominador — sem pagamento da provisão",
                           line=dict(dash="dash", color=LJ))])
            for nivel, corl in ((1.0, "#C0504D"), (1.2, "#8C8C8C"), (1.3, "#4D4D4D")):
                fig.add_hline(y=nivel, line_dash="dot", line_color=corl, annotation_text=f"ICSD {nivel:.1f}x".replace(".", ","), annotation_position="top left", annotation_font_size=11)
            mx_ = d[d.icsd_base_mista.fillna(False).astype(bool) & d.icsd_arr.notna()]
            if len(mx_):
                fig.add_trace(go.Scatter(x=mx_.x, y=mx_.icsd_arr, mode="markers", name="(2) com linha mista dívida + arrendamento",
                                         marker=dict(symbol="diamond-open", size=9, color="#C0504D", line=dict(width=1.5))))
            add_comp(fig, v_ic, sufixo=" (" + ROT[v_ic].split(",")[0].replace("ICSD ", "") + ")")
            k1.plotly_chart(layout(fig, "ICSD (x)", x=True), width="stretch")
            k1.caption("(1) Regra geral = (EBITDA aj. − arrendamento − IR/CS pagos − capex de manutenção) ÷ (juros + principal da "
                       "dívida). (2) = (EBITDA aj. − IR/CS pagos − capex de manutenção) ÷ (juros + principal + arrendamento). "
                       "Com ICSD acima de 1x, (2) fica abaixo de (1); a distância cresce com o peso do arrendamento. Tracejado: "
                       "ignora o pagamento da provisão de manutenção. Cálculo próprio com dados da DFC (CVM).")
            if len(mx_):
                k1.caption("◇ Períodos em que a DFC paga dívida e arrendamento numa única linha (" + ", ".join(mx_.x.astype(str)) +
                           "): só a fórmula (2) é calculável, com a linha mista no denominador.")
                baixo_ = mx_[(mx_.servico_icsd_arr / mx_.divida_bruta) < 0.04]
                if len(baixo_):
                    k1.warning("Atenção em " + ", ".join(baixo_.x.astype(str)) + ": o serviço considerado é menor que 4% da "
                               "dívida bruta, abaixo do que só os juros custariam. Os juros provavelmente estão capitalizados ou "
                               "em outra linha, e o ICSD desses períodos tende a estar superestimado (avaliação própria).")
            sem_icsd = d[d.icsd.isna()]
            if len(sem_icsd):
                mot = [(motivo_sem_icsd(r), x) for x, r in zip(sem_icsd.x, sem_icsd.to_dict("records"))]
                partes = []
                for m_ in dict.fromkeys(m for (m, _), _x in mot):
                    det = ", ".join(f"{x}" + (f" [{dt}]" if dt else "") for (mm, dt), x in mot if mm == m_)
                    partes.append(f"**{m_}** — {det}")
                todos = d.icsd.isna().all() and d.icsd_arr.isna().all()
                (k1.warning if todos else k1.caption)(
                    ("ICSD vazio em todos os períodos. " if todos else "Períodos sem ICSD (1) regra geral: ") + "; ".join(partes) +
                    ". (Diagnóstico próprio a partir das linhas da DFC/BP na CVM.)")
            fig = go.Figure([go.Scatter(x=d.x, y=d.dl_ebitda_aj_ifrs16, mode="lines+markers", name="DL c/ arrend. ÷ EBITDA aj. (IFRS 16)"),
                             go.Scatter(x=d.x, y=d.dl_ebitda_aj_pre_ifrs16, mode="lines+markers", name="DL s/ arrend. ÷ EBITDA aj. pós-arrend. (pré-IFRS 16)")])
            add_comp(fig, v_dl, sufixo=" (" + ("IFRS 16" if v_dl.endswith("ifrs16") and "pre" not in v_dl else "pré-IFRS 16") + ")")
            k2.plotly_chart(layout(fig, "Dívida líquida ÷ EBITDA ajustado (x)", x=True), width="stretch")
            st.caption("Alavancagem: com arrendamento (IFRS 16) contra EBITDA ajustado; sem arrendamento contra EBITDA "
                       "ajustado pós-arrendamento.")
            u_ = d.assign(_ok=d.icsd.notna() | d.icsd_arr.notna()).query("_ok").dropna(subset=["veic_eq", "receita_aj"]).tail(1)
            if len(u_):
                r_ = u_.iloc[0]
                tar = r_.receita_aj / r_.veic_eq
                be = []
                for alvo_ in (1.0, 1.2, 1.3):
                    lin = {"ICSD alvo": f"{alvo_:.1f}x"}
                    for rot_, cf_, sv_ in (("(1)", "cfads", "servico_icsd"), ("(2)", "cfads_arr", "servico_icsd_arr")):
                        if pd.notna(r_[sv_]) and r_[sv_] > 0:
                            veq_be = r_.veic_eq - (r_[cf_] - alvo_ * r_[sv_]) / tar
                            lin[f"{rot_} Veíc. eq. de equilíbrio (mi)"] = veq_be / 1e6
                            lin[f"{rot_} Variação tolerada do tráfego"] = veq_be / r_.veic_eq - 1
                    be.append(lin)
                st.markdown(f"**Tráfego de equilíbrio — {r_.x}** (hipótese própria: receita proporcional ao tráfego, "
                            f"custos, IR, arrendamento e capex de manutenção fixos; tráfego atual {r_.veic_eq / 1e6:,.1f} mi veíc. eq.)")
                st.dataframe(pd.DataFrame(be), hide_index=True, width="content",
                             column_config={**{f"{k_} Veíc. eq. de equilíbrio (mi)": st.column_config.NumberColumn(format="%.1f") for k_ in ("(1)", "(2)")},
                                            **{f"{k_} Variação tolerada do tráfego": st.column_config.NumberColumn(format="percent") for k_ in ("(1)", "(2)")}})
                st.caption("IR fixo é conservador (com menos receita o IR cairia). Variação negativa = queda de tráfego que a "
                           "SPE suporta até o ICSD alvo; positiva = já está abaixo do alvo.")

            # estrutura societária (esquema) e peso no grupo
            st.markdown("**Estrutura societária — quem investe em quem**")
            ac = ler_acionistas_curadoria()
            ac = ac[ac.id == op] if not ac.empty else ac
            fre = ler_fin("acionistas_fre")
            if not fre.empty:
                fre = fre.assign(id=fre["ids"].astype(str).str.split("|")).explode("id")
                fre = fre[fre.id == op]
            bruto_fre = ler_fin("acionistas_fre_bruto")
            e1, e2 = st.columns(2)
            niv_e = e1.slider("Níveis acima da SPE", 1, 6, 3, key="op_niveis")
            pmin_e = e2.slider("Participação mínima exibida (%)", 0.0, 50.0, 5.0, 0.5, key="op_pmin",
                               help="Vale do 2º nível para cima; os acionistas diretos da SPE aparecem sempre.")
            dot, nota_dot = esquema_societario(op, info, ac, fre, bruto_fre, niv_e, pmin_e)
            if dot:
                st.graphviz_chart(dot, width="stretch")
                st.caption(nota_dot)
            else:
                st.caption("Sem estrutura societária na base (FRE não entregue/coletado e sem curadoria).")
            if len(ac) or len(fre):
                with st.expander("Tabelas de origem (curadoria e Formulário de Referência)"):
                    if len(ac):
                        st.dataframe(ac.drop(columns="id"), hide_index=True, width="stretch")
                    if len(fre):
                        st.dataframe(fre[["acionista", "participacao_pct", "controlador", "data_referencia"]], hide_index=True,
                                     width="stretch")

            ua = fo[fo.tipo == "anual"]
            if len(ua) and info["grupo"] != SEM_GRUPO:
                st.markdown(f"**Peso da SPE no grupo {info['grupo']}**")
                vars_g = ["receita_aj", "ebitda_aj", "capex", "capex_manut", "divida_bruta", "veic_eq"]
                ga = fin[(fin.tipo == "anual") & (fin.grupo == info["grupo"])]
                ex = int(ua.exercicio.max())
                gr = ga[ga.exercicio == ex]
                k1, k2 = st.columns(2)
                tot = gr[vars_g].sum(min_count=1)
                eu = ua[ua.exercicio == ex][vars_g].iloc[0]
                pesos = pd.DataFrame({"Variável": [ROT[k_].split(" (")[0] for k_ in vars_g], "pct": (eu / tot).values,
                                      "SPE": eu.values, "Grupo": tot.values})
                fig = px.bar(pesos, x="pct", y="Variável", orientation="h", text_auto=".0%",
                             color_discrete_sequence=[COR_GRUPO.get(info["grupo"], "#1f77b4")],
                             hover_data={"SPE": ":.1f", "Grupo": ":.1f", "pct": ":.1%"}, labels={"pct": "", "Variável": ""})
                fig.update_xaxes(tickformat=".0%", range=[0, 1])
                k1.plotly_chart(layout(fig, f"% do grupo — exercício {ex} ({gr.id.nunique()} SPEs do grupo com DFP)", h=360),
                                width="stretch")
                comp_g = gr.melt(id_vars=["nome"], value_vars=vars_g, var_name="var", value_name="valor").dropna()
                comp_g["Variável"] = comp_g["var"].map(lambda k_: ROT[k_].split(" (")[0])
                cores_spe = {n_: ("#d62728" if n_ == info["nome"] else c_) for n_, c_ in
                             zip(sorted(gr.nome.unique()), px.colors.qualitative.Pastel * 5)}
                fig = px.bar(comp_g, x="valor", y="Variável", color="nome", orientation="h", color_discrete_map=cores_spe,
                             labels={"valor": "", "Variável": "", "nome": "SPE"})
                fig.update_layout(barnorm="percent", barmode="stack")
                fig.update_xaxes(ticksuffix="%")
                k2.plotly_chart(layout(fig, f"Composição do grupo por SPE — {ex} (em vermelho: {info['nome']})", h=360),
                                width="stretch")
                var_t = st.selectbox("Peso no grupo ao longo do tempo", vars_g, format_func=lambda k_: ROT[k_], key="op_peso_t")
                tg = ga.groupby("exercicio")[var_t].sum(min_count=1)
                ts = ua.set_index("exercicio")[var_t]
                serie_p = (ts / tg.reindex(ts.index)).dropna()
                fig = go.Figure([go.Bar(x=serie_p.index.astype(str), y=serie_p.values, marker_color=COR_GRUPO.get(info["grupo"], "#1f77b4"),
                                        text=[f"{v:.0%}" for v in serie_p.values], textposition="outside")])
                fig.update_yaxes(tickformat=".0%")
                st.plotly_chart(layout(fig, f"{ROT[var_t]}: participação da SPE no grupo por exercício", h=320, x=True),
                                width="stretch")
                st.caption("Grupo = soma das SPEs do grupo com DFP no exercício (o número de SPEs muda ao longo do tempo com "
                           "entradas e saídas de concessões). Não é o consolidado da holding. Cálculo próprio.")
            with st.expander("Tabela financeira completa"):
                cols_f = ["x", "fonte", "receita_aj", "receita_construcao", "ebitda", "prov_manut_constituicao", "ebitda_aj",
                          "pagamento_arrendamento", "ebitda_aj_pos_arrend", "ir_csll_pagos", "capex", "capex_manut",
                          "capex_manut_aprox", "prov_manut_saldo", "cfads", "juros_pagos", "principal_pago",
                          "servico_divida_pago", "servico_div_arrend_misto", "servico_icsd_arr", "icsd_base_mista", "icsd", "icsd_sem_manut", "icsd_arr", "icsd_arr_sem_manut", "divida_bruta", "caixa", "divida_liquida",
                          "passivo_arrendamento", "dl_ebitda_aj_ifrs16", "dl_ebitda_aj_pre_ifrs16", "custo_implicito",
                          "pmr_dias", "pmp_dias", "ciclo_financeiro_dias", "veic_eq", "tarifa_media", "notas"]
                tab_f = d[[c_ for c_ in cols_f if c_ in d.columns]]
                st.dataframe(tab_f, hide_index=True, width="stretch")
                baixar_botao(tab_f, f"financeiro_{op}_{d.tipo.iloc[0]}")

    # ---- realizado (CVM) x estudo (MEF do leilão)
    if not fin.empty:
        try:
            mef_spe.secao(st, op, nomes.get(op, op), fin, pasta_macro(), baixar_botao, traf_total)
        except Exception as e_:  # noqa: BLE001
            st.caption(f"Comparação com o MEF indisponível ({e_}).")
    try:   # compromisso de capex desta SPE x total identificado do grupo (MEF ANTT)
        mef_spe.participacao_grupo(st, op, cad, pasta_macro())
    except Exception as e_:  # noqa: BLE001
        st.caption(f"Compromisso de capex no grupo indisponível ({e_}).")

    # ---- tempo restante da SPE x demais SPEs do grupo (média simples e ponderada pelo EBITDA)
    if pz_op is not None and str(pz_op.get("situacao", "") or "") and info["grupo"] != SEM_GRUPO:
        st.markdown(f"**Tempo restante da concessão x grupo {info['grupo']}**")
        tg_ = PRZ[PRZ.grupo == info["grupo"]]
        dem = tg_[tg_.id != op]
        md_d, md_g = medias_prazo(dem), medias_prazo(tg_)
        if md_d["n"] == 0:
            st.caption("O grupo não tem outro contrato vigente com prazo cadastrado para comparar.")
        else:
            esta = pz_op.anos_restantes if pz_op.vigente else np.nan
            q = st.columns(4)
            st_txt = {"encerrado": "Encerrado", "sucedida": "Sucedida", "a iniciar": "A iniciar"}.get(pz_op.situacao, "-")
            q[0].metric("Esta SPE", fmt_anos(esta) if pz_op.vigente else st_txt)
            dl = (lambda ref: None if pd.isna(esta) or pd.isna(ref) else f"{esta - ref:+.1f} anos (SPE − média)".replace(".", ","))
            q[1].metric(f"Média simples — demais ({md_d['n']})", fmt_anos(md_d["simples"]), delta=dl(md_d["simples"]),
                        delta_color="off")
            q[2].metric(f"Média pond. EBITDA — demais ({md_d['n_pond']})", fmt_anos(md_d["ponderada"]),
                        delta=dl(md_d["ponderada"]), delta_color="off")
            q[3].metric(f"Média pond. EBITDA — grupo todo ({md_g['n_pond']})", fmt_anos(md_g["ponderada"]),
                        delta=dl(md_g["ponderada"]), delta_color="off",
                        help="Inclui esta SPE: é a 'duration' contratual do portfólio do grupo ponderada pela geração de caixa.")
            vg = tg_[tg_.vigente].sort_values("anos_restantes")
            if len(vg):
                cores_v = ["#d62728" if i_ == op else COR_GRUPO.get(info["grupo"], "#1f77b4") for i_ in vg.id]
                fig = go.Figure(go.Bar(x=vg.anos_restantes, y=vg.nome, orientation="h", marker_color=cores_v,
                                       text=vg.anos_restantes.map(lambda v: f"{v:.1f}".replace(".", ",")), textposition="outside",
                                       customdata=np.stack([vg.termino_contratual.dt.strftime("%d/%m/%Y"),
                                                            vg.ebitda_aj.map(lambda v: "-" if pd.isna(v) else f"{v:,.0f}")], axis=-1),
                                       hovertemplate="%{y}<br>Restante: %{x:.1f} anos<br>Término: %{customdata[0]}"
                                                     "<br>EBITDA aj. último exercício (R$ mm): %{customdata[1]}<extra></extra>"))
                for nm_, v_, cor_, tr_ in (("Média simples (demais)", md_d["simples"], "#7f7f7f", "dot"),
                                           ("Média pond. EBITDA (demais)", md_d["ponderada"], "#2ca02c", "dash")):
                    if pd.notna(v_):
                        fig.add_vline(x=v_, line_dash=tr_, line_color=cor_)
                        fig.add_trace(go.Scatter(x=[v_, v_], y=[None, None], mode="lines", name=f"{nm_}: {v_:.1f} anos".replace(".", ","),
                                                 line=dict(color=cor_, dash=tr_)))
                fig.update_layout(showlegend=True)
                st.plotly_chart(layout(fig, f"Tempo restante dos contratos vigentes do grupo (anos; em vermelho: {info['nome']})",
                                       h=max(300, 32 * len(vg) + 120)), width="stretch")
            st.caption("Demais = contratos vigentes do grupo no cadastro, exceto esta SPE. Pesos da média ponderada = EBITDA "
                       "ajustado do último exercício (DFP) de cada SPE; SPEs sem registro na CVM/sem DFP ou com EBITDA ≤ 0 ficam "
                       "fora da ponderação (entram na média simples). Contratos encerrados, sucedidos ou a iniciar ficam fora "
                       "das médias. Cálculo próprio sobre prazos da ANTT/ARTESP/Agência Minas/AGEMS/AGERGS.")
            with st.expander("Prazos das SPEs do grupo"):
                tb_ = tg_[["nome", "situacao", "inicio_concessao", "prazo_anos", "inicio_prazo_vigente", "termino_contratual",
                           "anos_restantes", "ebitda_aj", "exercicio_ebitda", "fonte"]].sort_values("termino_contratual")
                st.dataframe(tb_, hide_index=True, width="stretch",
                             column_config={"inicio_concessao": st.column_config.DateColumn("Início", format="DD/MM/YYYY"),
                                            "inicio_prazo_vigente": st.column_config.DateColumn("Início do prazo (aditivo)", format="DD/MM/YYYY"),
                                            "termino_contratual": st.column_config.DateColumn("Término", format="DD/MM/YYYY"),
                                            "anos_restantes": st.column_config.NumberColumn("Restante (anos)", format="%.1f"),
                                            "ebitda_aj": st.column_config.NumberColumn("EBITDA aj. (R$ mm)", format="%.1f"),
                                            "exercicio_ebitda": st.column_config.NumberColumn("Exercício", format="%d")})

    # ---- dados econômicos ANTT (reportados ao regulador)
    if not t_ag.empty and t_ag.fonte.iloc[0] == "ANTT":
        rec, cus, inv = anual_antt("receita_pedagio"), anual_antt("custos_operacionais"), anual_antt("investimentos")
        fa = rec[rec.id_concessao == op].rename(columns={"valor": "receita_pedagio"}) if not rec.empty else pd.DataFrame()
        for nome, dd in (("custos_operacionais", cus), ("investimentos", inv)):
            if len(fa) and not dd.empty:
                fa = fa.merge(dd[dd.id_concessao == op].rename(columns={"valor": nome}), on=["id_concessao", "ano"], how="outer")
        if len(fa):
            with st.expander("Dados econômicos reportados à ANTT (R$, anual)"):
                eq_ano = t_ag.groupby(t_ag.mes.dt.year).veic_eq.sum()
                fa["tarifa_media_por_veic_eq"] = fa.receita_pedagio / fa.ano.map(eq_ano)
                st.plotly_chart(px.bar(fa.sort_values("ano"), x="ano", y=[c_ for c_ in ("receita_pedagio", "custos_operacionais", "investimentos") if c_ in fa],
                                       barmode="group", labels={"value": "R$", "ano": ""}), width="stretch")
                st.dataframe(fa.sort_values("ano"), hide_index=True, width="stretch")
    if len(m):
        baixar_botao(m, f"trafego_{op}")

# ================================================================== comparar
with aba_comp:
    st.markdown(f"Métricas de tráfego calculadas sobre ANTT/ARTESP (LTM = 12 meses até {REF:%m/%Y}, mês de referência "
                "da barra lateral, ou até o último mês com dado da SPE, se anterior) e "
                "financeiras sobre a CVM (último período escolhido). Crescimento mensal a/a e m/m (mesmas praças): último "
                "mês com dado da SPE até o mês de referência, só praças com tráfego nos dois meses comparados e sem o 1º e o "
                "último mês de cada praça (costumam ser parciais). No mês mais recente ainda não dá para saber se uma "
                "praça saiu: queda brusca ali pode ser transferência de praças em curso. Cálculo próprio.")
    per_c = st.radio("Financeiro", ["Último LTM", "Último exercício"], horizontal=True, key="cmp_per")
    num_t = ["veic_eq_ltm", "cresc_ltm", "cresc_ltm_mesmas_pracas", "pracas_novas_ltm", "cagr_3a", "pct_pesados",
             "vdm_eq_por_km", "pior_queda_anual"]
    ATR = ["id", "nome", "grupo", "regiao_nome", "uf_principal", "agencia"]
    # universo completo (base das medianas); `comp` = SPEs do filtro da barra lateral
    base_all = met[ATR + ["ultimo_mes"] + num_t].copy()
    ser_mp = {k_: cresc_por_spe(md_, True, REF_ATE) for k_, md_ in CRESC_MP.items()}
    for k_, C_ in ser_mp.items():   # valor do último mês com dado de cada SPE
        base_all[k_] = [C_.at[u_, i_] if (len(C_) and i_ in C_.columns and pd.notna(u_) and u_ in C_.index) else np.nan
                        for i_, u_ in zip(base_all.id, base_all.ultimo_mes)]
    num_t = num_t[:3] + list(CRESC_MP) + num_t[3:]
    num_f = ["receita_aj", "ebitda_aj", "margem_ebitda_aj", "ebitda_aj_pos_arrend", "capex", "capex_manut", "icsd",
             "icsd_sem_manut", "icsd_arr", "icsd_arr_sem_manut", "dl_ebitda_aj_ifrs16", "dl_ebitda_aj_pre_ifrs16", "divida_bruta", "divida_liquida",
             "custo_implicito", "tarifa_media", "ebitda_aj_por_veq", "capex_por_veq", "capex_manut_por_veq", "capex_por_km", "capex_manut_por_km",
             "receita_aj_por_km", "ebitda_aj_por_km", "pmr_dias", "pmp_dias", "ciclo_financeiro_dias", "pct_divida_cp", "fco_comp_pos_arrend",
             "conversao_fco"]
    tp = "ltm" if per_c == "Último LTM" else "anual"
    if not fin.empty:
        uf_ = fin[fin.tipo == tp].sort_values("dt_fim").groupby("id").tail(1).set_index("id")
        uf_["periodo_fin"] = periodo_rotulo(uf_)
        base_all["periodo_fin"] = base_all.id.map(uf_["periodo_fin"])
        for c_ in num_f:
            base_all[c_] = base_all.id.map(uf_[c_])

    # ---------- coorte por prazo contratual relativo a transcorrer (% do prazo vigente que ainda falta)
    prz_c = PRZ.drop_duplicates("id").set_index("id")
    vig_c = prz_c.vigente.astype(bool)
    pct_rest = (1 - prz_c.pct_decorrido).where(vig_c)
    anos_rest = prz_c.anos_restantes.where(vig_c)
    base_all["pct_prazo_restante"] = base_all.id.map(pct_rest)
    base_all["anos_restantes"] = base_all.id.map(anos_rest)
    with st.container(border=True):
        st.markdown("**Prazo contratual a transcorrer** — restringe toda a aba (ranking, medianas, evolução e percentis)")
        pz1, pz2, pz3 = st.columns([1.5, 1.2, 1.6])
        modo_pz = pz1.radio("Comparar", ["Todas as SPEs", "Mesma faixa de prazo a transcorrer", "Prazo parecido com uma SPE"],
                            key="cmp_pz_modo")
        base_pz = pz2.radio("Medida", ["% do prazo total", "Anos restantes"], key="cmp_pz_base",
                            disabled=modo_pz == "Todas as SPEs",
                            help="% do prazo total = (término − hoje) ÷ (término − início do prazo vigente). Anos restantes "
                                 "= término − hoje. Só contratos vigentes com prazo cadastrado.")
        col_pz = "pct_prazo_restante" if base_pz.startswith("%") else "anos_restantes"
        ids_pz = None
        if modo_pz == "Mesma faixa de prazo a transcorrer":
            if col_pz == "pct_prazo_restante":
                a_, b_ = pz3.slider("Faixa (% do prazo a transcorrer)", 0, 100, (40, 70), step=5, key="cmp_pz_faixa_pct")
                a_, b_ = a_ / 100, b_ / 100
            else:
                mx_ = int(np.ceil(np.nanmax([base_all.anos_restantes.max(), 1])))
                a_, b_ = pz3.slider("Faixa (anos a transcorrer)", 0, mx_, (min(10, mx_), min(20, mx_)), key="cmp_pz_faixa_anos")
            ids_pz = base_all.loc[base_all[col_pz].between(a_, b_), "id"]
        elif modo_pz == "Prazo parecido com uma SPE":
            cand_ = base_all.dropna(subset=[col_pz]).sort_values("nome")
            ref_pz = pz3.selectbox("SPE de referência", list(cand_.id), key="cmp_pz_ref",
                                   format_func=lambda i: (f"{nomes.get(i, i)} — " + (
                                       f"{cand_.set_index('id').at[i, 'pct_prazo_restante']:.0%} a transcorrer"
                                       if col_pz == "pct_prazo_restante" else
                                       f"{cand_.set_index('id').at[i, 'anos_restantes']:.1f} anos".replace(".", ","))))
            if col_pz == "pct_prazo_restante":
                tol_ = pz3.number_input("Tolerância (± pontos percentuais)", 1, 50, 10, step=1, key="cmp_pz_tol_pct") / 100
            else:
                tol_ = pz3.number_input("Tolerância (± anos)", 0.5, 20.0, 3.0, step=0.5, key="cmp_pz_tol_anos")
            if ref_pz is not None:
                v_ref = cand_.set_index("id").at[ref_pz, col_pz]
                ids_pz = base_all.loc[(base_all[col_pz] - v_ref).abs() <= tol_ + 1e-9, "id"]
                a_, b_ = v_ref - tol_, v_ref + tol_
        if ids_pz is not None:
            n_sem = int(base_all[col_pz].isna().sum())
            base_all = base_all[base_all.id.isin(ids_pz)].copy()
            fx_ = (f"{max(a_, 0):.0%} a {min(b_, 1):.0%} do prazo" if col_pz == "pct_prazo_restante"
                   else f"{max(a_, 0):.1f} a {b_:.1f} anos".replace(".", ","))
            st.caption(f"Coorte: {len(base_all)} SPEs com {fx_} a transcorrer (hoje, {HOJE:%d/%m/%Y}). "
                       f"{n_sem} contratos ficam fora por estarem encerrados ou sem prazo cadastrado. As medianas de "
                       "referência e os percentis passam a ser calculados só dentro desta coorte. Cálculo próprio sobre "
                       "datas da curadoria (ANTT, ARTESP, Agência Minas, AGEMS, AGERGS e FRE).")
            if base_all.empty:
                st.warning("Nenhuma SPE nessa faixa de prazo — amplie a faixa ou a tolerância.")
    # seleção individual guardada que saiu da coorte: limpa antes de desenhar o widget
    if "cmp_spes" in st.session_state:
        st.session_state["cmp_spes"] = [i_ for i_ in st.session_state["cmp_spes"] if i_ in set(base_all.id)]
    comp = base_all[base_all.id.isin(sel.id)].copy()
    num = num_t + ([c_ for c_ in num_f if c_ in comp] if not fin.empty else [])
    num += ["pct_prazo_restante", "anos_restantes"]
    CHAVES = {"grupo": "Grupo controlador", "regiao_nome": "Região", "uf_principal": "UF", "agencia": "Agência",
              "(todas)": "Todas as SPEs"}
    ids_ord = sorted(base_all.id, key=lambda i: nomes.get(i, i))
    CURTO = {"grupo": "grupo", "regiao_nome": "região", "uf_principal": "UF", "agencia": "agência"}

    st.subheader("Comparação por indicador")
    r1, r2, r3, r4 = st.columns([2, 1.1, 1, 1.1])
    ind = r1.selectbox("Indicador", num, index=num.index("icsd") if "icsd" in num else 0, format_func=lambda k: ROT.get(k, k),
                       key="cmp_ind", help="Vale para a comparação por indicador e para a evolução no tempo, logo abaixo.")
    ordem = r2.radio("Ordem", ["Maior primeiro", "Menor primeiro"], horizontal=True, key="cmp_ordem")
    topn = r3.number_input("Mostrar (0 = todas)", 0, 200, 0, key="cmp_topn", help="Vale para as SPEs, não para as medianas.")
    cor_k = r4.selectbox("Cor das barras", ["grupo", "regiao_nome", "uf_principal", "agencia"], format_func=CHAVES.get,
                         key="cmp_cor")
    s1, s2 = st.columns([1.6, 1.4])
    escolha_c = s1.multiselect("SPEs (seleção individual — vazio = todas as SPEs do filtro)", ids_ord, key="cmp_spes",
                               format_func=lambda i: f"{nomes.get(i, i)} ({cad.set_index('id').grupo.get(i, '')})")
    refs = s2.multiselect("Medianas de referência", list(CHAVES), default=["grupo", "regiao_nome"], format_func=CHAVES.get,
                          key="cmp_refs")
    spe_rows = base_all[base_all.id.isin(escolha_c)] if escolha_c else comp

    def medianas_ref(df_vals: pd.DataFrame, col: str, cats_de: pd.DataFrame) -> list[dict]:
        """Mediana de `col` em cada categoria das chaves de referência presentes em `cats_de` (universo completo)."""
        out = []
        for k_ in refs:
            if k_ == "(todas)":
                v_ = df_vals[col].dropna()
                if len(v_):
                    out.append({"chave": k_, "cat": "todas", "rotulo": f"Mediana — todas as SPEs (n={len(v_)})", "valor": v_.median()})
                continue
            for cat in sorted(cats_de[k_].dropna().unique(), key=str):
                if cat in ("", SEM_GRUPO):
                    continue
                v_ = df_vals.loc[df_vals[k_] == cat, col].dropna()
                if len(v_):
                    out.append({"chave": k_, "cat": cat, "rotulo": f"Mediana — {CURTO[k_]} {cat} (n={len(v_)})",
                                "valor": v_.median()})
        return out

    rk = spe_rows.dropna(subset=[ind]).sort_values(ind, ascending=ordem == "Menor primeiro")
    if topn:
        rk = rk.head(int(topn))
    rk["posição"] = range(1, len(rk) + 1)
    meds_rk = pd.DataFrame(medianas_ref(base_all, ind, rk if len(rk) else spe_rows))
    if len(rk) or len(meds_rk):
        barras = pd.concat([rk.assign(rotulo=rk.nome, valor=rk[ind], tipo="SPE"),
                            meds_rk.assign(tipo="Mediana") if len(meds_rk) else pd.DataFrame()], ignore_index=True)
        barras = barras.sort_values("valor", ascending=ordem == "Menor primeiro")
        fig = go.Figure()
        cats_cor = [c_ for c_ in dict.fromkeys(barras.loc[barras.tipo == "SPE", cor_k])]
        for j_, cat in enumerate(cats_cor):
            b_ = barras[(barras.tipo == "SPE") & (barras[cor_k] == cat)]
            cor_ = COR_GRUPO.get(cat, PALETA[j_ % len(PALETA)]) if cor_k == "grupo" else PALETA[j_ % len(PALETA)]
            fig.add_trace(go.Bar(x=b_.valor, y=b_.rotulo, orientation="h", name=str(cat), marker_color=cor_,
                                 customdata=b_[["grupo", "regiao_nome", "uf_principal", "agencia"]].values,
                                 hovertemplate="%{y}: %{x}<br>%{customdata[0]} · %{customdata[1]} · %{customdata[2]} · %{customdata[3]}<extra></extra>"))
        bm = barras[barras.tipo == "Mediana"]
        if len(bm):
            fig.add_trace(go.Bar(x=bm.valor, y=bm.rotulo, orientation="h", name="Medianas de referência",
                                 marker=dict(color="rgba(160,160,160,0.55)", pattern_shape="/", line=dict(color="#7f7f7f", width=1)),
                                 hovertemplate="%{y}: %{x}<extra></extra>"))
        fig.update_yaxes(categoryorder="array", categoryarray=list(barras.rotulo)[::-1])
        if ind in PCT:
            fig.update_xaxes(tickformat=".0%")
        # valores extremos (ex.: ICSD com serviço da dívida quase zero) espremem o gráfico: eixo nos valores típicos
        fora = pd.DataFrame()
        vv = barras.valor.dropna()
        if len(vv) >= 5:
            q1_, q3_ = vv.quantile(0.25), vv.quantile(0.75)
            lo_, hi_ = q1_ - 3 * (q3_ - q1_), q3_ + 3 * (q3_ - q1_)
            fora = barras[(barras.valor < lo_) | (barras.valor > hi_)]
            if len(fora) and st.checkbox(f"Limitar o eixo aos valores típicos ({len(fora)} fora da escala)", value=True,
                                         key="cmp_eixo"):
                dentro = vv[(vv >= lo_) & (vv <= hi_)]
                pad_ = 0.08 * (dentro.max() - dentro.min() or 1)
                fig.update_xaxes(range=[min(0, dentro.min() - pad_), max(0, dentro.max() + pad_)])
            else:
                fora = pd.DataFrame()
        st.plotly_chart(layout(fig, f"{ROT.get(ind, ind)} — {len(rk)} SPEs" + (f" e {len(bm)} medianas" if len(bm) else ""),
                               h=max(360, 22 * len(barras) + 140)), width="stretch")
        st.caption("Barras cheias = SPEs (cor pela chave escolhida); barras cinza hachuradas = medianas de referência, "
                   "calculadas sobre todas as SPEs da base com dado (não só as do filtro), para cada grupo/região/UF/agência "
                   "das SPEs mostradas. n = número de SPEs na mediana. Cálculo próprio.")
        if len(fora):
            st.caption("Fora da escala (barra cortada na borda): " + "; ".join(
                f"{r_.rotulo}: {r_.valor:,.2f}" for r_ in fora.itertuples()) +
                ". Critério próprio: além de 3 intervalos interquartis dos quartis.")
        with st.expander("Tabela do gráfico"):
            st.dataframe(rk[["posição", "nome", "grupo", "regiao_nome", "uf_principal", "agencia", ind] +
                            (["ultimo_mes"] if ind in CRESC_MP else []) +
                            (["periodo_fin"] if "periodo_fin" in rk else [])], hide_index=True, width="stretch")
            if len(meds_rk):
                st.dataframe(meds_rk.rename(columns={"rotulo": "Mediana", "valor": ind})[["Mediana", ind]], hide_index=True,
                             width="stretch")
    else:
        st.info("Nenhuma SPE com dado para este indicador.")

    # ---------- evolução no tempo, horizonte selecionável
    st.subheader("Evolução no tempo")
    ser_t = series_trafego(REF_ATE)
    ser_t = {**ser_t, **ser_mp}
    num_h = [c_ for c_ in ["veic_eq_ltm", "cresc_ltm", *CRESC_MP, "cagr_3a", "pct_pesados", "vdm_eq_por_km"]
             if c_ in ser_t or c_ == "vdm_eq_por_km"] + \
            ([c_ for c_ in num_f if c_ in fin] if not fin.empty else [])
    h1, h2, h3 = st.columns([2, 1.3, 1.2])
    ind_h = ind   # indicador único: o mesmo escolhido em "Comparação por indicador"
    h1.markdown(f"**Indicador:** {ROT.get(ind_h, ind_h)}  \n*(troque no seletor da comparação por indicador, acima)*")
    tem_hist = ind_h in num_h
    eh_traf = ind_h in num_t
    h2.caption(("Tráfego: crescimento mês a mês, só mesmas praças." if ind_h in CRESC_MP else
                "Tráfego: série mensal (12 meses acumulados)." if eh_traf else
                f"Financeiro: {'LTM trimestral' if tp == 'ltm' else 'exercícios anuais'} (troque em 'Financeiro' no topo da aba)."))
    modo_h = h3.radio("Mostrar", ["Nível", "Base 100 no início"], horizontal=True, key="cmp_hist_modo",
                      disabled=ind_h in PCT or ind_h in CRESC_H)
    if not tem_hist:
        longo = pd.DataFrame(columns=["data", "id", "v"])
    elif eh_traf:
        w_ = (ser_t["veic_eq_ltm"] / 365).div(pd.to_numeric(cad.set_index("id").km_cadastro, errors="coerce"), axis=1) \
            if ind_h == "vdm_eq_por_km" else ser_t[ind_h]
        longo = w_.stack().rename("v").reset_index()
        longo.columns = ["data", "id", "v"]
    else:
        longo = fin[fin.tipo == tp][["dt_fim", "id", ind_h]].rename(columns={"dt_fim": "data", ind_h: "v"})
    longo = longo.dropna(subset=["v"]).merge(base_all[ATR], on="id", how="left" if ids_pz is None else "inner")
    datas = sorted(longo.data.unique())
    if len(datas) < 2:
        st.info("Sem série histórica para este indicador (ele só existe no último período)." if not tem_hist
                else "Sem histórico suficiente para este indicador.")
    else:
        rot_d = [pd.Timestamp(x_).strftime("%m/%Y") for x_ in datas]
        ini_pad = max(0, len(datas) - (121 if eh_traf else (41 if tp == "ltm" else 11)))
        d0, d1 = st.select_slider("Horizonte", options=rot_d, value=(rot_d[ini_pad], rot_d[-1]), key=f"cmp_hist_hz_{ind_h}_{tp}",
                                  help="Padrão: últimos 10 anos. Arraste as pontas para ampliar até o início da série.")
        t0, t1 = datas[rot_d.index(d0)], datas[rot_d.index(d1)]
        lj = longo[(longo.data >= t0) & (longo.data <= t1)].copy()
        base100 = modo_h.startswith("Base") and not (ind_h in PCT or ind_h in CRESC_H)
        fig = go.Figure()
        ids_rk = list(rk.id) if len(rk) else []
        linhas_h = st.radio("SPEs no gráfico", ["Mesmas do gráfico acima", "Nenhuma (só medianas)"],
                            horizontal=True, key="cmp_hist_spes",
                            help=f"Hoje: {len(ids_rk)} SPEs. Mesmas SPEs do ranking por indicador: respeitam o filtro da barra lateral, o prazo "
                                 "contratual a transcorrer, a seleção individual e o 'Mostrar (0 = todas)'.")
        spes_h = ids_rk if linhas_h.startswith("Mesmas") else []
        larg_h = 3 if len(spes_h) <= 8 else (2 if len(spes_h) <= 20 else 1.4)
        for j_, i_ in enumerate(spes_h):
            s_ = lj[lj.id == i_].sort_values("data")
            if base100 and len(s_):
                b0 = s_.v.iloc[0]
                s_ = s_.assign(v=100 * s_.v / b0) if b0 > 0 else s_.iloc[0:0]
            if len(s_):
                fig.add_trace(go.Scatter(x=s_.data, y=s_.v, mode="lines" if eh_traf else "lines+markers", name=nomes.get(i_, i_),
                                         line=dict(width=larg_h, color=PALETA[j_ % len(PALETA)])))
        cats_h = base_all[base_all.id.isin(spes_h)] if spes_h else comp
        tracos = ["dash", "dot", "dashdot", "longdash", "longdashdot"]
        for kk, k_ in enumerate(refs):
            if k_ == "(todas)":
                grupos_h = [("todas as SPEs", lj)]
            else:
                grupos_h = [(f"{CURTO[k_]} {c_}", lj[lj[k_] == c_])
                            for c_ in sorted(cats_h[k_].dropna().unique(), key=str) if c_ not in ("", SEM_GRUPO)]
            for jj, (nome_c, g_) in enumerate(grupos_h):
                if g_.empty:
                    continue
                if base100:       # base 100 de cada SPE primeiro, mediana depois
                    prim = g_.sort_values("data").groupby("id").v.transform("first")
                    g_ = g_.assign(v=np.where(prim > 0, 100 * g_.v / prim, np.nan))
                med_ = g_.groupby("data").v.agg(["median", "count"]).reset_index()
                fig.add_trace(go.Scatter(x=med_.data, y=med_["median"], mode="lines", name=f"Mediana — {nome_c}",
                                         line=dict(width=2, dash=tracos[kk % len(tracos)],
                                                   color=PALETA[(jj + 3 * kk + len(spes_h)) % len(PALETA)]),
                                         customdata=med_["count"], hovertemplate="%{y:,.3g} · %{customdata} SPEs<extra></extra>"))
        if not fig.data:
            st.info("Nenhuma SPE com histórico e nenhuma mediana de referência escolhida — ajuste as seleções acima.")
        else:
            if ind_h in PCT or ind_h in CRESC_H:
                fig.update_yaxes(tickformat=".0%")
            if ind_h in CRESC_H:
                fig.add_hline(y=0, line_dash="dot", line_color="gray")
            st.plotly_chart(layout(fig, f"{ROT.get(ind_h, ind_h)} — {d0} a {d1}" + (" (base 100 no início)" if base100 else ""),
                                   h=440), width="stretch")
        st.caption("Linhas cheias = as mesmas SPEs do gráfico por indicador acima (seleção individual, ou todas as do filtro e da "
                   "faixa de prazo, limitadas pelo 'Mostrar'); tracejadas = medianas de referência (todas as SPEs da "
                   "base com dado em cada data; sem SPE escolhida, usa as categorias das SPEs do filtro). O número de SPEs "
                   "na mediana muda com o tempo (contratos que entram e saem) — passe o mouse. Base 100: cada SPE é "
                   "rebaseada no primeiro dado dentro do horizonte e a mediana vem depois. Cálculo próprio.")

    st.subheader("Tabela e percentis")
    chave = st.selectbox("Percentil dentro de", ["regiao_nome", "uf_principal", "agencia", "grupo", "(todas)"],
                         format_func=CHAVES.get, key="cmp_chave",
                         help="Percentil de cada SPE entre todas as SPEs da base na mesma categoria (1 = maior valor).")
    pct_base = base_all.copy()
    for c_ in num:
        pct_base[f"pctl_{c_}"] = (pct_base.groupby(chave)[c_].rank(pct=True) if chave != "(todas)" else pct_base[c_].rank(pct=True))
    comp = comp.merge(pct_base[["id"] + [f"pctl_{c_}" for c_ in num]], on="id", how="left")
    st.dataframe(comp.drop(columns="id"), hide_index=True, width="stretch")
    baixar_botao(comp.drop(columns="id"), "comparacao_spes")

    c1, c2, c3 = st.columns(3)
    x = c1.selectbox("Eixo X", num, index=num.index("cresc_ltm_mesmas_pracas"), format_func=lambda k: ROT.get(k, k))
    y = c2.selectbox("Eixo Y", num, index=num.index("vdm_eq_por_km"), format_func=lambda k: ROT.get(k, k))
    cor_s = c3.selectbox("Cor", ["grupo", "regiao_nome", "agencia", "uf_principal"])
    st.plotly_chart(px.scatter(comp, x=x, y=y, color=cor_s, hover_name="nome", size=comp.veic_eq_ltm.fillna(0).clip(lower=1),
                               color_discrete_map=COR_GRUPO if cor_s == "grupo" else None,
                               labels={x: ROT.get(x, x), y: ROT.get(y, y)}), width="stretch")

# ================================================================== juros
# ================================================================== pipeline — financeiro dos leilões
with aba_pipe:
    _stp2 = [ARQ_PIPE_GEO.stat(), ARQ_PIPE_CAD.stat()] if ARQ_PIPE_GEO.exists() and ARQ_PIPE_CAD.exists() else []
    _pcad, _, _ = pipeline_leiloes(tuple((x.st_mtime_ns, x.st_size) for x in _stp2) + resultados_aba.versao())
    try:
        pipeline_fin.montar(st, _pcad, pasta_macro, excel_bytes)
    except Exception as _e:  # noqa: BLE001
        st.error(f"Não foi possível montar a aba do pipeline: {_e}")

# ================================================================== resultados dos leilões do pipeline
with aba_res:
    try:
        resultados_aba.render(st, baixar_botao, GRUPOS, dict(zip(cad.id, cad.grupo)))
    except Exception as _e:  # noqa: BLE001
        st.error(f"Não foi possível montar a aba de resultados dos leilões: {_e}")

with aba_jur:
    if pj.empty:
        st.info("Curvas de juros indisponíveis no momento. Tente novamente mais tarde.")
    else:
        datas_j = sorted(pj["data"].unique())
        st.caption(f"Fonte: ANBIMA, Estrutura a Termo das Taxas de Juros (modelo Svensson), {len(datas_j)} datas de "
                   f"{pd.Timestamp(datas_j[0]).date()} a {pd.Timestamp(datas_j[-1]).date()}. "
                   "Taxas % a.a., base 252. A ANBIMA libera gratuitamente só os últimos 5 dias úteis: o histórico cresce com a coleta diária.")
        tipos_c = {"Prefixada": "pre", "Real (IPCA)": "ipca", "Inflação implícita": "implicita"}
        j1, j2, j3 = st.columns([1.3, 1.2, 2])
        tc_rot = j1.radio("Curva", list(tipos_c), key="jur_curva")
        tc = tipos_c[tc_rot]
        base_j = j2.selectbox("Data", datas_j[::-1], format_func=lambda d: pd.Timestamp(d).strftime("%d/%m/%Y"), key="jur_data")
        prazos_cmp = {"1 semana antes": 7, "1 mês antes": 30, "3 meses antes": 91, "6 meses antes": 182, "1 ano antes": 365}
        sel_cmp = j3.multiselect("Comparar com", list(prazos_cmp), default=["1 mês antes", "1 ano antes"], key="jur_cmp")
        extra = j3.multiselect("Outras datas", [d for d in datas_j[::-1] if d != base_j],
                               format_func=lambda d: pd.Timestamp(d).strftime("%d/%m/%Y"), key="jur_extra")
        max_anos = st.slider("Prazo máximo (anos)", 2, 30, 10, key="jur_max",
                             help="A ANBIMA publica vértices prefixados até 10 anos; além disso a curva é extrapolação do Svensson.")
        anos = np.linspace(0.25, max_anos, 120)
        datas_plot, faltam = [(pd.Timestamp(base_j), "Data escolhida")], []
        for nome in sel_cmp:
            alvo = pd.Timestamp(base_j) - pd.Timedelta(days=prazos_cmp[nome])
            cand = [d for d in datas_j if pd.Timestamp(d) <= alvo]
            if cand:
                datas_plot.append((pd.Timestamp(cand[-1]), nome))
            else:
                faltam.append(nome)
        datas_plot += [(pd.Timestamp(d), "") for d in extra]
        fig = go.Figure()
        for d, rot in datas_plot:
            fig.add_trace(go.Scatter(x=anos, y=curva_juros(pj, d, tc, anos), mode="lines",
                                     name=f"{d.strftime('%d/%m/%Y')} {rot}".strip(), line=dict(width=4 if rot == "Data escolhida" else 2)))
        fig.update_layout(title=f"Curva {tc_rot.lower()} (% a.a.)", height=460, yaxis_tickformat=".2%", xaxis_title="Prazo (anos)",
                          legend=dict(orientation="h", y=-0.2), margin=dict(t=40, b=20, l=10, r=10))
        st.plotly_chart(fig, width="stretch")
        if faltam:
            st.caption("Sem histórico suficiente para: " + ", ".join(faltam) + ".")
        vert = [v for v in (0.5, 1, 2, 3, 5, 10, 15, 20, 30) if v <= max_anos]
        tab_j = pd.DataFrame({f"{d.strftime('%d/%m/%Y')} {rot}".strip(): curva_juros(pj, d, tc, vert) * 100 for d, rot in datas_plot},
                             index=[f"{v:g} ano(s)" for v in vert])
        base_col = tab_j.columns[0]
        for c_ in list(tab_j.columns[1:]):
            tab_j[f"Δ vs {c_} (bps)"] = (tab_j[base_col] - tab_j[c_]) * 100
        st.dataframe(tab_j.round(2), width="stretch")
        st.subheader("Histórico de vértices")
        v_hist = st.multiselect("Vértices (anos)", [0.5, 1, 2, 3, 5, 10, 15, 20, 30], default=[1, 2, 5, 10], key="jur_vert")
        if v_hist:
            hist = pd.DataFrame({"data": [pd.Timestamp(d) for d in datas_j]})
            for v in v_hist:
                hist[f"{v:g}a"] = [curva_juros(pj, d, tc, [v])[0] for d in datas_j]
            fig = go.Figure([go.Scatter(x=hist["data"], y=hist[f"{v:g}a"], mode="lines+markers", name=f"{v:g} ano(s)") for v in v_hist])
            fig.update_layout(title=f"{tc_rot}: vértices ao longo do tempo (% a.a.)", height=400, yaxis_tickformat=".2%",
                              legend=dict(orientation="h", y=-0.2), margin=dict(t=40, b=20, l=10, r=10))
            st.plotly_chart(fig, width="stretch")
            st.download_button("⬇️ Histórico (CSV)", hist.assign(data=hist["data"].dt.date).to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig"),
                               file_name=f"ettj_{tc}_historico.csv", mime="text/csv", key="jur_csv")
        st.caption("Curvas reconstruídas pelos parâmetros Svensson divulgados pela ANBIMA. Inflação implícita = (1 + prefixada) ÷ (1 + real) − 1.")

# ================================================================== macro
with aba_mac:
    macro_aba.render(pasta_macro(), excel_bytes)

# ================================================================== manual do usuário e metodologia
with aba_met:
    manual_aba.render(st)
