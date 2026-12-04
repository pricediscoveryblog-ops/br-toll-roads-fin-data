"""Aba "Pipeline — financeiro" do BR Toll Roads Fin Data.

Dados (curadoria, fontes públicas — ver README):
- pipeline/financeiro_resumo.csv: totais publicados por projeto (capex, opex, TIR, data-base) nas páginas da ANTT,
  da SPI-SP e do Ministério dos Transportes.
- pipeline/mef_anual.csv + pipeline/mef_meta.csv: séries anuais do Modelo Econômico-Financeiro (MEF) de referência
  de cada projeto, lidas do data room público da ANTT (R$ milhões a preços da data-base do estudo; veq_milhoes =
  veículos equivalentes pedagiados no ano, em milhões, como o modelo os informa).
Cálculos (cálculo próprio): calendário dos anos de concessão, conversão para preços de hoje (IPCA) e nominal
(IPCA realizado + Focus + IPCA de longo prazo) e rateio regional pela extensão em cada UF.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px

RAIZ = Path(__file__).resolve().parent
ARQ_RESUMO = RAIZ / "pipeline" / "financeiro_resumo.csv"
ARQ_MEF = RAIZ / "pipeline" / "mef_anual.csv"
ARQ_META = RAIZ / "pipeline" / "mef_meta.csv"
ARQ_GEO = RAIZ / "geo" / "pipeline.geojson"

REGIAO_UF = {"AC": "Norte", "AM": "Norte", "AP": "Norte", "PA": "Norte", "RO": "Norte", "RR": "Norte", "TO": "Norte",
             "AL": "Nordeste", "BA": "Nordeste", "CE": "Nordeste", "MA": "Nordeste", "PB": "Nordeste", "PE": "Nordeste",
             "PI": "Nordeste", "RN": "Nordeste", "SE": "Nordeste", "DF": "Centro-Oeste", "GO": "Centro-Oeste",
             "MS": "Centro-Oeste", "MT": "Centro-Oeste", "ES": "Sudeste", "MG": "Sudeste", "RJ": "Sudeste",
             "SP": "Sudeste", "PR": "Sul", "RS": "Sul", "SC": "Sul"}
ROT_SERIE = {"capex": "Capex", "opex": "Opex", "receita": "Receita bruta (tarifária + acessória)",
             "ebitda": "EBITDA", "veq_milhoes": "Tráfego (VEQ pedagiados, milhões)"}
BASES = ["Real — preços da data-base de cada estudo", "Real — preços de hoje (IPCA)", "Nominal (IPCA realizado + projetado)"]


def carregar() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(resumo publicado, séries anuais do MEF, metadados do MEF, km por projeto e UF)."""
    ler = lambda p: pd.read_csv(p, sep=";", dtype=str, keep_default_na=False) if p.exists() else pd.DataFrame()  # noqa: E731
    res, mef, meta = ler(ARQ_RESUMO), ler(ARQ_MEF), ler(ARQ_META)
    for c in ("capex_bi", "opex_bi", "receita_tarifaria_bi", "receita_acessoria_bi", "tir"):
        if c in res:
            res[c] = pd.to_numeric(res[c], errors="coerce")
    if not mef.empty:
        mef["ano_concessao"] = mef.ano_concessao.astype(int)
        mef["valor"] = pd.to_numeric(mef.valor, errors="coerce")
    km = []
    try:
        for f in json.loads(ARQ_GEO.read_text(encoding="utf-8"))["features"]:
            p = f["properties"]
            for uf in str(p.get("uf", "")).split("/"):
                km.append({"id_pipeline": p["id_concessao"], "uf": uf.strip(),
                           "km": float(p.get("km_tracado") or 0) / max(1, len(str(p.get("uf", "")).split("/")))})
    except Exception:  # noqa: BLE001
        pass
    return res, mef, meta, pd.DataFrame(km, columns=["id_pipeline", "uf", "km"])


def pesos_uf(cad: pd.DataFrame, km: pd.DataFrame) -> pd.DataFrame:
    """Peso de cada UF no projeto: extensão do traçado em cada UF; sem traçado, partes iguais entre as UFs do cadastro."""
    linhas = []
    for r in cad.itertuples():
        k = km[km.id_pipeline == r.id_pipeline].groupby("uf").km.sum()
        k = k[k > 0]
        if k.sum() > 0:
            for uf, v in (k / k.sum()).items():
                linhas.append((r.id_pipeline, uf, v, "km do traçado"))
        else:
            ufs = [u.strip() for u in str(r.ufs).split("/") if u.strip()]
            for uf in ufs:
                linhas.append((r.id_pipeline, uf, 1 / len(ufs), "partes iguais entre as UFs"))
    p = pd.DataFrame(linhas, columns=["id_pipeline", "uf", "peso", "criterio_rateio"])
    p["regiao"] = p.uf.map(REGIAO_UF).fillna("?")
    return p


def indice_ipca(ipca: pd.DataFrame) -> pd.Series:
    """Número-índice mensal do IPCA (base arbitrária), indexado por Period('M')."""
    m = ipca.copy()
    per = pd.PeriodIndex(m["mes"].astype(str), freq="M")
    return pd.Series((1 + m["ipca_mensal"].astype(float).to_numpy() / 100).cumprod(), index=per)


def fator_hoje(idx: pd.Series, data_base: str) -> float:
    """Fator para levar valores a preços da data-base (mês) para preços do último IPCA publicado."""
    try:
        db = pd.Period(data_base, freq="M")
    except Exception:  # noqa: BLE001
        return np.nan
    # valores 'a preços de jan/25' = nível de preços de jan/25: usa o índice do próprio mês
    if db < idx.index[0]:
        return np.nan
    return float(idx.iloc[-1] / idx.get(db, idx[idx.index <= db].iloc[-1]))


def fatores_nominais(idx: pd.Series, focus: dict, ipca_lp: float, anos: range) -> dict:
    """Fator do último mês do IPCA publicado até junho de cada ano civil: mês a mês, com a mediana mais recente do
    Focus para o IPCA do ano (anos cobertos pelo Focus) e o IPCA de longo prazo depois. Anos cujo junho já passou = 1
    (o valor fica a preços do último mês publicado — aproximação)."""
    ult = idx.index[-1]
    out = {}
    for y in anos:
        alvo = pd.Period(f"{y}-06", freq="M")
        f, cur = 1.0, ult
        while cur < alvo:
            cur = cur + 1
            f *= (1 + focus.get(cur.year, ipca_lp) / 100) ** (1 / 12)
        out[y] = f
    return out


def montar(st, cad_pipe: pd.DataFrame, pasta_macro, excel_bytes) -> None:
    """Desenha a aba. `cad_pipe` = geo/pipeline_leiloes.csv já lido pelo app (com data e status_rot)."""
    res, mef, meta, km = carregar()
    if cad_pipe.empty or res.empty:
        st.info("Cadastro do pipeline indisponível.")
        return
    cad = cad_pipe.merge(res, on="id_pipeline", how="left")
    cad["agencia"] = np.where(cad.orgao.str.startswith("ANTT"), "ANTT", "ARTESP")
    cad["tipo_rot"] = cad.tipo.map({"nova": "Nova concessão", "otimizacao": "Otimização contratual"}).fillna(cad.tipo)
    cad["status_txt"] = cad.status.map({"edital": "Edital publicado", "estudo": "Em estudo"}).fillna(cad.status)
    pesos = pesos_uf(cad, km)
    cad["regioes"] = cad.id_pipeline.map(pesos.groupby("id_pipeline").regiao.apply(lambda s: ", ".join(sorted(set(s)))))

    st.caption("Pipeline de leilões de rodovias (ANTT e ARTESP) com os números dos estudos de viabilidade. Fontes: "
               "totais publicados nas páginas dos projetos (ANTT, SPI-SP, Ministério dos Transportes) e séries anuais do "
               "Modelo Econômico-Financeiro (MEF) de referência de cada projeto, lidas do data room público da ANTT. "
               "Calendário, conversões de preços e rateio por região são cálculo próprio (premissas abaixo).")
    f1, f2, f3, f4 = st.columns(4)
    ag = f1.multiselect("Agência", sorted(cad.agencia.unique()), default=sorted(cad.agencia.unique()), key="pf_ag")
    stt = f2.multiselect("Status", ["Edital publicado", "Em estudo"], default=["Edital publicado", "Em estudo"], key="pf_st")
    tp = f3.multiselect("Tipo", ["Nova concessão", "Otimização contratual"],
                        default=["Nova concessão", "Otimização contratual"], key="pf_tp")
    regs = sorted(set(pesos.regiao))
    rg = f4.multiselect("Região", regs, default=regs, key="pf_rg",
                        help="Projeto em mais de uma região entra em cada uma pela fração da extensão em cada UF "
                             "(rateio por km — cálculo próprio).")
    sel = cad[cad.agencia.isin(ag) & cad.status_txt.isin(stt) & cad.tipo_rot.isin(tp)]
    ids_reg = set(pesos[pesos.regiao.isin(rg)].id_pipeline)
    sel = sel[sel.id_pipeline.isin(ids_reg)]
    proj = st.multiselect("Projetos", list(sel.lote), default=list(sel.lote), key="pf_proj")
    sel = sel[sel.lote.isin(proj)]
    if sel.empty:
        st.warning("Nenhum projeto com esses filtros.")
        return
    w = pesos[pesos.id_pipeline.isin(sel.id_pipeline) & pesos.regiao.isin(rg)]
    peso_proj = w.groupby("id_pipeline").peso.sum()  # fração do projeto dentro das regiões filtradas

    # ---- premissas
    with st.expander("Premissas de preços e calendário (cálculo próprio)", expanded=False):
        p1, p2, p3 = st.columns(3)
        base = p1.radio("Base de preços", BASES, index=1, key="pf_base")
        ano_estudo = p2.number_input("Ano 1 presumido dos projetos em estudo", 2026, 2035, 2028, key="pf_ano1",
                                     help="Projetos com edital: ano 1 = ano seguinte ao leilão (assunção do contrato). "
                                          "Em estudo não há data: usa este ano.")
        ipca_lp = p3.number_input("IPCA de longo prazo após o horizonte do Focus (% a.a.)", 0.0, 15.0, 3.0, 0.25,
                                  key="pf_ipca", help="Padrão: centro da meta de inflação (3,0%).")
    try:
        pm = pasta_macro()
        ipca = pd.read_csv(pm / "ipca_mensal.csv")
        idx = indice_ipca(ipca)
        foc = pd.read_csv(pm / "focus_anual.csv", parse_dates=["data"])
        foc = foc[foc.indicador.eq("IPCA")]
        foc = foc[foc.data.eq(foc.data.max())]
        focus = dict(zip(foc.ano_ref.astype(int), foc.mediana.astype(float)))
        data_focus = foc.data.max()
    except Exception:  # noqa: BLE001
        idx, focus, data_focus = pd.Series(dtype=float), {}, None
    ult_ipca = idx.index[-1].strftime("%m/%Y") if len(idx) else "?"

    sel = sel.copy()
    sel["ano1"] = np.where(sel.data.notna(), sel.data.dt.year + 1, ano_estudo).astype(int)
    sel["f_hoje"] = sel.data_base.map(lambda d: fator_hoje(idx, d) if (len(idx) and d) else np.nan)

    # ---- séries anuais (MEF)
    m = mef[mef.id_pipeline.isin(sel.id_pipeline)].copy()
    if not m.empty:
        m = m.merge(meta[["id_pipeline", "data_base"]].rename(columns={"data_base": "db_mef"}), on="id_pipeline", how="left")
        m["serie_g"] = m.serie.map({"capex": "capex", "custos_operacionais": "opex", "outras_despesas": "opex",
                                     "seguros_garantias": "opex", "receita_tarifaria_bruta": "receita",
                                     "receita_nao_tarifaria_bruta": "receita", "ebitda": "ebitda", "veq_milhoes": "veq_milhoes"})
        m = m.dropna(subset=["serie_g"]).groupby(["id_pipeline", "db_mef", "ano_concessao", "serie_g"], as_index=False).valor.sum()
        m = m.merge(sel[["id_pipeline", "lote", "ano1"]], on="id_pipeline")
        m["ano"] = m.ano1 + m.ano_concessao - 1
        fh = {i: fator_hoje(idx, d) if len(idx) else np.nan for i, d in m[["id_pipeline", "db_mef"]].drop_duplicates().values}
        fn = fatores_nominais(idx, focus, ipca_lp, range(int(m.ano.min()), int(m.ano.max()) + 1)) if len(idx) else {}
        din = ~m.serie_g.eq("veq_milhoes")
        if base == BASES[1]:
            m.loc[din, "valor"] = m.loc[din, "valor"] * m.loc[din, "id_pipeline"].map(fh)
        elif base == BASES[2]:
            m.loc[din, "valor"] = m.loc[din, "valor"] * m.loc[din, "id_pipeline"].map(fh) * m.loc[din, "ano"].map(fn)
        m["valor"] = m.valor * m.id_pipeline.map(peso_proj).fillna(1)

    # ---- tabela-resumo por projeto
    tot_mef = (m[m.serie_g != "veq_milhoes"].groupby(["id_pipeline", "serie_g"]).valor.sum().unstack() / 1000
               if not m.empty else pd.DataFrame())
    t = sel[["id_pipeline", "status_txt", "tipo_rot", "agencia", "lote", "ufs", "regioes", "extensao_km", "data",
             "ano1", "data_base", "capex_bi", "opex_bi", "receita_tarifaria_bi", "receita_acessoria_bi", "tir",
             "f_hoje", "fonte_resumo", "obs"]].copy()
    t["peso"] = t.id_pipeline.map(peso_proj).fillna(1)
    conv = 1.0 if base == BASES[0] else t.f_hoje.fillna(1.0)  # sem data-base: entra como publicado
    t["capex_pub"] = t.capex_bi * t.peso * conv
    t["opex_pub"] = t.opex_bi * t.peso * conv
    t["receita_pub"] = (t.receita_tarifaria_bi.fillna(0) + t.receita_acessoria_bi.fillna(0)).replace(0, np.nan) * t.peso * conv
    for s_ in ("capex", "opex", "receita", "ebitda"):
        t[f"{s_}_mef"] = t.id_pipeline.map(tot_mef[s_]) if s_ in tot_mef else np.nan
    t["tem_mef"] = t.id_pipeline.isin(set(meta.id_pipeline))
    # números para os totais: MEF quando há; senão o número publicado (receita só no MEF ou na apresentação da SPI)
    t["capex_x"] = t.capex_mef.fillna(t.capex_pub)
    t["opex_x"] = t.opex_mef.fillna(t.opex_pub)
    t["receita_x"] = t.receita_mef.fillna(t.receita_pub)

    nota_base = {BASES[0]: "R$ bi a preços da data-base de cada estudo (bases diferentes — não somar sem cuidado)",
                 BASES[1]: f"R$ bi a preços de {ult_ipca} (IPCA)",
                 BASES[2]: "R$ bi nominais (IPCA realizado até " + ult_ipca + ", Focus de "
                           + (data_focus.strftime("%d/%m/%Y") if data_focus is not None else "?")
                           + f" e {ipca_lp:.2f}% a.a. depois)"}[base]
    k = st.columns(5)
    k[0].metric("Projetos", len(t))
    k[1].metric("Extensão (km)", f"{(pd.to_numeric(t.extensao_km, errors='coerce') * t.peso).sum():,.0f}".replace(",", "."))
    k[2].metric("Capex (R$ bi)", f"{t.capex_x.sum():,.1f}".replace(".", ","))
    k[3].metric("Opex (R$ bi)", f"{t.opex_x.sum():,.1f}".replace(".", ","))
    k[4].metric("Receita bruta (R$ bi)", f"{t.receita_x.sum():,.1f}".replace(".", ","))
    st.caption(f"Valores em {nota_base}, soma do prazo de cada concessão"
               + (", só a fração das regiões filtradas" if (t.peso < 0.999).any() else "")
               + ". Capex, opex e receita do MEF quando há o modelo; sem MEF, o número publicado na página do projeto "
                 "(receita só existe no MEF ou na apresentação da SPI). Nominal sem MEF não é calculado (falta o "
                 "cronograma anual): usa-se o número a preços de hoje. Sem data-base publicada (otimizações da Litoral "
                 "Sul, Planalto Sul e Transbrasiliana), o valor entra como publicado.")

    show = t.assign(
        Leilão=t.data.map(lambda d: f"{d:%d/%m/%Y}" if pd.notna(d) else "sem data"),
        **{"Data-base": t.data_base.replace("", "n/d"), "TIR (%)": t.tir * 100,
           "Capex pub.": t.capex_pub, "Capex MEF": t.capex_mef, "Opex pub.": t.opex_pub, "Opex MEF": t.opex_mef,
           "Receita": t.receita_x, "EBITDA MEF": t.ebitda_mef, "MEF": t.tem_mef.map({True: "sim", False: "não"})})
    show = show.rename(columns={"status_txt": "Status", "tipo_rot": "Tipo", "agencia": "Agência", "lote": "Projeto",
                                "ufs": "UF", "regioes": "Região", "ano1": "Ano 1 (premissa)", "obs": "Observação",
                                "fonte_resumo": "Fonte do resumo"})
    cols = ["Status", "Tipo", "Agência", "Projeto", "UF", "Região", "Leilão", "Ano 1 (premissa)", "Data-base", "TIR (%)",
            "Capex pub.", "Capex MEF", "Opex pub.", "Opex MEF", "Receita", "EBITDA MEF", "MEF", "Fonte do resumo", "Observação"]
    nf = {c: st.column_config.NumberColumn(format="%.2f") for c in
          ("Capex pub.", "Capex MEF", "Opex pub.", "Opex MEF", "Receita", "EBITDA MEF", "TIR (%)")}
    st.dataframe(show[cols].sort_values(["Status", "Projeto"]), hide_index=True, width="stretch", column_config=nf)
    st.caption("'pub.' = total publicado na página do projeto; 'MEF' = soma das séries anuais do modelo. Podem diferir: "
               "o MEF pode ser mais recente que a página (ex.: Rota Portuária do Sul pós-audiência, data-base jan/26) ou "
               "classificar itens de outra forma. Opex do MEF = custos e despesas operacionais (+ outras despesas e "
               "seguros/garantias, quando o modelo separa). Sem MEF público extraído: Polo Goiânia (MEF da AP 01/2024 "
               "no ParticipANTT não baixou), Circuito das Águas (data room da SPI exige cadastro) e as otimizações da "
               "Litoral Sul, Planalto Sul e Transbrasiliana (ainda em negociação no TCU).")

    # ---- séries anuais
    if m.empty:
        st.info("Nenhum projeto filtrado tem MEF com série anual.")
        return
    st.subheader("Fluxos anuais previstos nos estudos (MEF)")
    a1, a2 = st.columns([1, 1])
    visao = a1.radio("Agrupar por", ["Projeto", "Região"], horizontal=True, key="pf_vis")
    serie = a2.selectbox("Indicador", ["capex", "opex", "receita", "ebitda", "veq_milhoes"],
                         format_func=lambda s: ROT_SERIE[s], key="pf_serie")
    d = m[m.serie_g == serie]
    if visao == "Região":
        # m já está ponderado pela fração das regiões filtradas: desfaz e reparte por região
        d = d.assign(valor=d.valor / d.id_pipeline.map(peso_proj).fillna(1))
        d = d.merge(w.groupby(["id_pipeline", "regiao"], as_index=False).peso.sum(), on="id_pipeline")
        d = d.assign(valor=d.valor * d.peso, grupo=d.regiao)
    else:
        d = d.assign(grupo=d.lote)
    g = d.groupby(["ano", "grupo"], as_index=False).valor.sum()
    un = "milhões de VEQ" if serie == "veq_milhoes" else ("R$ mi " + {BASES[0]: "(preços da data-base de cada estudo)",
                                                                     BASES[1]: f"(preços de {ult_ipca})",
                                                                     BASES[2]: "(nominais)"}[base])
    if serie == "veq_milhoes":
        fig = px.line(g, x="ano", y="valor", color="grupo", markers=False, labels={"ano": "", "valor": un, "grupo": ""})
    else:
        fig = px.bar(g, x="ano", y="valor", color="grupo", labels={"ano": "", "valor": un, "grupo": ""})
        fig.update_layout(barmode="stack")
    fig.update_layout(title=f"{ROT_SERIE[serie]} por ano civil — {un}", height=430, legend=dict(orientation="h", y=-0.2))
    st.plotly_chart(fig, width="stretch")
    st.caption("Ano civil = ano 1 presumido + ano de concessão − 1 (premissa: assunção no ano seguinte ao leilão; "
               f"projetos em estudo a partir de {ano_estudo}). Nominal: nível de preços no meio de cada ano. "
               "Tráfego = veículos equivalentes pedagiados no ano conforme o modelo (soma das praças/pórticos) — "
               "conceito do próprio MEF, compare projetos com cuidado.")

    # ---- consolidado por região (todos os projetos filtrados: MEF quando há, senão o número publicado)
    st.subheader("Consolidado por região")
    base_r = t[["id_pipeline", "peso", "capex_x", "opex_x", "receita_x", "ebitda_mef"]].copy()
    for c in ("capex_x", "opex_x", "receita_x", "ebitda_mef"):
        base_r[c] = base_r[c] / base_r.peso  # volta ao projeto inteiro e reparte por região abaixo
    rr = w.groupby(["id_pipeline", "regiao"], as_index=False).peso.sum().merge(base_r.drop(columns="peso"), on="id_pipeline")
    for c in ("capex_x", "opex_x", "receita_x", "ebitda_mef"):
        rr[c] = rr[c] * rr.peso
    rr = rr.groupby("regiao").agg(projetos=("id_pipeline", "nunique"), capex=("capex_x", "sum"), opex=("opex_x", "sum"),
                                  receita=("receita_x", lambda x: x.sum(min_count=1)),
                                  ebitda=("ebitda_mef", lambda x: x.sum(min_count=1))).reset_index()
    rr.columns = ["Região", "Projetos", "Capex (R$ bi)", "Opex (R$ bi)", "Receita bruta (R$ bi)", "EBITDA MEF (R$ bi)"]
    st.dataframe(rr, hide_index=True, width="stretch",
                 column_config={c: st.column_config.NumberColumn(format="%.2f") for c in rr.columns[2:]})
    st.caption("Mesma base dos totais acima (MEF quando há; senão o número publicado), rateada por região pela extensão "
               "do traçado em cada UF (cálculo próprio). Receita e EBITDA só existem para projetos com MEF (e receita "
               "também para o Circuito das Águas, pela apresentação da SPI).")
    wide = m.pivot_table(index=["lote", "ano_concessao", "ano"], columns="serie_g", values="valor", aggfunc="sum").reset_index()
    st.download_button("Baixar (Excel)", excel_bytes({"resumo": show[cols], "anual": wide, "por_regiao": rr}),
                       "pipeline_financeiro.xlsx", key="pf_dl")
