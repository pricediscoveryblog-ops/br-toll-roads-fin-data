"""Realizado (CVM/ANTT) × estudo (MEF do leilão) por SPE — seção da aba 'Operacional por SPE'.

Dados (pipeline/):
- mef_spe_meta.csv  id;inicio_contrato;assinatura;inicio_modelo;data_base;desagio;tir_mef;prazo_anos;leilao;fonte;fonte_veq
- mef_spe_anual.csv id;ano_concessao;serie;valor  (R$ mi a preços da data-base do MEF; VEQ em veículos equivalentes/ano)
  séries: receita_tarifaria_bruta, receita_nao_tarifaria_bruta, deducoes, custos_operacionais, ebitda, capex, veq

Método (cálculo próprio):
1. Deságio do leilão sobre a receita tarifária do MEF (o MEF de referência usa a tarifa-teto); as deduções
   (ISS/PIS/COFINS) acompanham na mesma proporção da receita bruta; o EBITDA perde o mesmo valor líquido.
2. Ano de concessão → ano civil: o ano de concessão k vai de [início + (k−1) anos] a [início + k anos − 1 dia], com
   início = data de assunção da ficha da ANTT. Cada ano de concessão é dividido em 12 meses iguais (1/12 do valor
   por mês, sem sazonalidade) e cada mês cai no ano civil em que começa.
3. Preços: cada mês do MEF é levado da data-base ao nível de preços daquele mês pelo IPCA realizado (IBGE).
4. Realizado: CVM (DFP anual) e tráfego ANTT (VEQ mensal somado no ano civil, só anos com 12 meses).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go

PASTA = Path(__file__).resolve().parent / "pipeline"
CORES = {"MEF": "#7FB3D5", "REAL": "#E4007C"}
ROT = {"rec": "Receita líquida (sem construção)", "ebitda": "EBITDA ajustado", "capex": "Capex (inclui manutenção)",
       "veq": "Tráfego (veículos equivalentes)"}
UNID = {"rec": "R$ mi", "ebitda": "R$ mi", "capex": "R$ mi", "veq": "mi veíc. eq."}
MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]


def carregar() -> tuple[pd.DataFrame, pd.DataFrame]:
    try:
        meta = pd.read_csv(PASTA / "mef_spe_meta.csv", sep=";", dtype={"data_base": str})
        ser = pd.read_csv(PASTA / "mef_spe_anual.csv", sep=";")
    except Exception:  # noqa: BLE001
        return pd.DataFrame(), pd.DataFrame()
    return meta, ser


def indice(pasta_m: Path) -> pd.Series:
    ip = pd.read_csv(Path(pasta_m) / "ipca_mensal.csv")
    per = pd.PeriodIndex(ip["mes"].astype(str), freq="M")
    return pd.Series((1 + ip["ipca_mensal"].astype(float).to_numpy() / 100).cumprod(), index=per)


def meses_concessao(inicio: str, n_anos: int) -> pd.DataFrame:
    """Uma linha por mês de concessão: ano de concessão, mês 1–12 dentro dele, data e ano civil."""
    t0 = pd.Timestamp(inicio)
    lin = [(k, mm + 1, t0 + pd.DateOffset(years=k - 1, months=mm)) for k in range(1, n_anos + 1) for mm in range(12)]
    d = pd.DataFrame(lin, columns=["ano_concessao", "mes_no_ano", "data"])
    d["ano"] = d["data"].dt.year
    return d


def mef_civil(meta_r: pd.Series, ser: pd.DataFrame, idx: pd.Series) -> pd.DataFrame:
    """MEF ajustado pelo deságio, por ano civil: nominal (IPCA realizado; NaN sem IPCA), preços da data-base e VEQ."""
    s = ser[ser["id"] == meta_r["id"]].pivot_table(index="ano_concessao", columns="serie", values="valor").sort_index()
    cols = ["receita_tarifaria_bruta", "receita_nao_tarifaria_bruta", "deducoes", "ebitda", "capex", "veq"]
    s = s.reindex(columns=cols).fillna(0.0)
    d = float(meta_r["desagio"])
    bruta = s["receita_tarifaria_bruta"] + s["receita_nao_tarifaria_bruta"]
    taxa = (s["deducoes"] / bruta.where(bruta > 0)).fillna(0.0)
    corte = s["receita_tarifaria_bruta"] * d * (1 - taxa)
    anual = pd.DataFrame({"rec": (s["receita_tarifaria_bruta"] * (1 - d) + s["receita_nao_tarifaria_bruta"]) * (1 - taxa),
                          "ebitda": s["ebitda"] - corte, "capex": s["capex"],
                          # sem cobrança no modelo (receita tarifária zero) não há VEQ pedagiado a comparar
                          "veq": s["veq"].where(s["receita_tarifaria_bruta"] > 0, 0.0)})
    M = meses_concessao(meta_r["inicio_contrato"], int(s.index.max()))
    M = M.join(anual / 12, on="ano_concessao")
    base = idx.get(pd.Period(meta_r["data_base"], "M"), np.nan)
    M["f"] = [idx.get(p, np.nan) / base for p in M["data"].dt.to_period("M")]
    for c in ("rec", "ebitda", "capex"):
        M[c + "_nom"] = M[c] * M["f"]
    g = M.groupby("ano").agg(meses=("f", "size"), meses_ipca=("f", "count"),
                             **{c: (c, "sum") for c in ("rec", "ebitda", "capex", "veq")},
                             **{c + "_nom": (c + "_nom", lambda x: x.sum(min_count=len(x))) for c in ("rec", "ebitda", "capex")})
    return g


def veq_real(traf: pd.DataFrame | None, op: str) -> pd.Series:
    """VEQ realizado (ANTT) por ano civil, só anos com 12 meses publicados."""
    if traf is None or traf.empty:
        return pd.Series(dtype=float)
    t = traf[traf["id_concessao"] == op]
    if t.empty:
        return pd.Series(dtype=float)
    m = t.groupby("mes")["veic_eq"].sum()
    m.index = pd.to_datetime(m.index)
    g = m.groupby(m.index.year).agg(["sum", "count"])
    return g.loc[g["count"] == 12, "sum"]


def comparar(meta_r: pd.Series, ser: pd.DataFrame, fin_anual: pd.DataFrame, idx: pd.Series,
             traf: pd.DataFrame | None = None) -> pd.DataFrame:
    """Uma linha por ano civil com MEF e realizado (anos com DFP ou com tráfego completo e IPCA do ano inteiro)."""
    g = mef_civil(meta_r, ser, idx)
    f = fin_anual.copy()
    f["ano"] = pd.to_datetime(f["dt_fim"]).dt.year
    f["capex_cmp"] = f["capex"].fillna(0) + f["capex_manut"].fillna(0)
    f = f.groupby("ano").agg(real_rec=("receita_aj", "sum"), real_ebitda=("ebitda_aj", "sum"), real_capex=("capex_cmp", "sum"))
    v = veq_real(traf, meta_r["id"]).rename("real_veq")
    j = g.join(f, how="left").join(v, how="left")
    j = j[(j["real_rec"].notna() | j["real_veq"].notna()) & (j["meses_ipca"] == j["meses"])]
    out = pd.DataFrame({"mef_rec": j["rec_nom"], "real_rec": j["real_rec"], "mef_ebitda": j["ebitda_nom"],
                        "real_ebitda": j["real_ebitda"], "mef_capex": j["capex_nom"], "real_capex": j["real_capex"],
                        "mef_veq": j["veq"] / 1e6, "real_veq": j["real_veq"] / 1e6, "meses_contrato": j["meses"]})
    med = idx.groupby(idx.index.year).mean()
    out["defl"] = med.reindex(out.index).to_numpy() / float(idx.iloc[-1])
    return out


def mapa_anos(inicio: str, anos: list[int]) -> pd.DataFrame:
    """Para cada ano civil, quais anos de concessão o compõem e com quantos meses (regra do rateio)."""
    M = meses_concessao(inicio, 60)
    M = M[M["ano"].isin(anos)]
    lin = []
    for a, g in M.groupby("ano"):
        partes = []
        for k, gk in g.groupby("ano_concessao"):
            d0, d1 = gk["data"].min(), gk["data"].max()
            per = MESES[d0.month - 1] if len(gk) == 1 else f"{MESES[d0.month - 1]}–{MESES[d1.month - 1]}"
            partes.append(f"ano {k} ({len(gk)}/12: {per})")
        lin.append({"Ano civil": str(a), "Meses de contrato": len(g), "Composição (anos de concessão do MEF)": " + ".join(partes)})
    return pd.DataFrame(lin)


def capex_futuro(meta_r: pd.Series, ser: pd.DataFrame, idx: pd.Series, ano_ini: int, n: int = 5) -> tuple[pd.DataFrame, float, float]:
    """Capex do MEF a partir de ano_ini, a preços do último IPCA: n anos + total restante até o fim do prazo."""
    g = mef_civil(meta_r, ser, idx)
    base = idx.get(pd.Period(meta_r["data_base"], "M"), np.nan)
    k = float(idx.iloc[-1]) / base
    fut = g[g.index >= ano_ini]["capex"] * k
    return fut.head(n), float(fut.sum()), float(fut.head(n).sum())


def carregar_focus(pasta_m: Path) -> tuple[dict, pd.Timestamp | None]:
    """Mediana mais recente do Focus para o IPCA de cada ano ({ano: % a.a.}) e a data da pesquisa."""
    try:
        foc = pd.read_csv(Path(pasta_m) / "focus_anual.csv", parse_dates=["data"])
        foc = foc[foc["indicador"].eq("IPCA")]
        foc = foc[foc["data"].eq(foc["data"].max())]
        return dict(zip(foc["ano_ref"].astype(int), foc["mediana"].astype(float))), foc["data"].max()
    except Exception:  # noqa: BLE001
        return {}, None


def capex_futuro_nominal(meta_r: pd.Series, ser: pd.DataFrame, idx: pd.Series, ano_ini: int, focus: dict,
                         ipca_lp: float) -> pd.Series:
    """Capex do MEF por ano civil a partir de ano_ini em R$ nominais: cada mês sai da data-base para o nível de preços
    daquele mês — IPCA realizado até o último mês publicado e, depois, a mediana do Focus para o ano (IPCA de longo
    prazo após o horizonte do Focus), aplicada mês a mês."""
    s = ser[ser["id"] == meta_r["id"]].pivot_table(index="ano_concessao", columns="serie", values="valor").sort_index()
    cap = s.reindex(columns=["capex"]).fillna(0.0)["capex"]
    M = meses_concessao(meta_r["inicio_contrato"], int(cap.index.max()))
    M["capex"] = M["ano_concessao"].map(cap / 12).fillna(0.0)
    ult = idx.index[-1]
    niv, f, cur = {}, 1.0, ult
    for per in sorted(set(M["data"].dt.to_period("M"))):
        if per <= ult:
            niv[per] = float(idx.get(per, idx[idx.index <= per].iloc[-1] if (idx.index <= per).any() else idx.iloc[0]))
            continue
        while cur < per:
            cur = cur + 1
            f *= (1 + focus.get(cur.year, ipca_lp) / 100) ** (1 / 12)
        niv[per] = float(idx.iloc[-1]) * f
    base = float(idx.get(pd.Period(meta_r["data_base"], "M"), np.nan))
    M["nom"] = M["capex"] * M["data"].dt.to_period("M").map(niv) / base
    g = M.groupby("ano")["nom"].sum()
    return g[g.index >= ano_ini]


def _fmt(x: float, nd: int = 0) -> str:
    return "—" if pd.isna(x) else f"{x:,.{nd}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _ok(x) -> bool:
    return isinstance(x, str) and x.strip() != "" and x.lower() != "nan"


def _txt_assin(m) -> str:
    return f" (contrato assinado em {pd.Timestamp(m['assinatura']):%d/%m/%Y})" if _ok(m.get("assinatura")) else ""


def _txt_ini_modelo(m) -> str:
    if not _ok(m.get("inicio_modelo")):
        return ""
    return (f" O próprio modelo do leilão supunha início em {pd.Timestamp(m['inicio_modelo']):%m/%Y}; "
            "a comparação usa a data real.")


def secao(st, op: str, nome: str, fin: pd.DataFrame, pasta_m: Path, baixar=None, traf: pd.DataFrame | None = None) -> None:
    meta, ser = carregar()
    st.markdown("### Realizado × estudo (MEF do leilão)")
    if meta.empty or op not in set(meta["id"]):
        lista = ", ".join(meta["id"]) if not meta.empty else "nenhuma"
        st.caption(f"Sem MEF extraído para esta SPE. SPEs com comparação disponível: {lista}.")
        return
    m = meta.set_index("id").loc[op].copy()
    m["id"] = op
    try:
        idx = indice(pasta_m)
    except Exception:  # noqa: BLE001
        st.info("IPCA indisponível: comparação não calculada.")
        return
    ult_ipca = idx.index[-1].strftime("%m/%Y")
    db_txt = pd.Period(m["data_base"], "M").strftime("%m/%Y")
    ini = pd.Timestamp(m["inicio_contrato"])
    fa = fin[(fin["id"] == op) & (fin["tipo"] == "anual")]
    c = comparar(m, ser, fa, idx, traf)
    otim = "otimizado" in str(m["leilao"]).lower()
    orig_ini = "data do termo aditivo de otimização (ficha da ANTT)" if otim else "data de assunção, ficha da ANTT"
    st.caption(f"MEF de referência a preços de {db_txt} · {m['leilao']}. Ano 1 de concessão a partir de "
               f"{ini:%d/%m/%Y} ({orig_ini}).")

    # ---------- box: capex esperado (MEF) para os próximos anos
    ult_dfp = int(pd.to_datetime(fa["dt_fim"]).dt.year.max()) if not fa.empty else idx.index[-1].year - 1
    ano_ini = idx.index[-1].year   # mesmo corte da visão por grupo: ano do último IPCA publicado
    fut, resto, _ = capex_futuro(m, ser, idx, ano_ini, n=99)
    acum = c[c["real_capex"].notna() & c["mef_capex"].notna()]
    # diferença acumulada levada a preços de hoje (cada ano deflacionado pela média do IPCA do ano)
    gap = float(((acum["mef_capex"] - acum["real_capex"]) / acum["defl"]).sum()) if not acum.empty else np.nan
    with st.container(border=True):
        st.markdown(f"**Capex esperado pelo MEF a partir de {ano_ini}** — R$ mi, em termos reais (preços de "
                    f"{ult_ipca}) ou nominais")
        if fut.empty:
            st.caption("O prazo do MEF termina antes deste período.")
        else:
            b1, b2 = st.columns([1, 3])
            termo_c = b1.radio("Valores em R$", ["Real", "Nominal"], horizontal=True, key=f"mef_capex_termo_{op}",
                               help=f"Real: todos os anos a preços de {ult_ipca} (IPCA). Nominal: valores correntes de "
                                    "cada ano — IPCA realizado até o último mês publicado, mediana mais recente do Focus "
                                    "para os anos que ele cobre e o IPCA de longo prazo escolhido depois.")
            nominal = termo_c == "Nominal"
            rot_termo = f"a preços de {ult_ipca}"
            if nominal:
                focus, data_focus = carregar_focus(pasta_m)
                ipca_lp = b1.number_input("IPCA após o horizonte do Focus (% a.a.)", 0.0, 15.0, 3.0, 0.25,
                                          key=f"mef_capex_lp_{op}", help="Padrão: centro da meta de inflação (3,0%).")
                fut = capex_futuro_nominal(m, ser, idx, ano_ini, focus, ipca_lp)
                resto = float(fut.sum())
                rot_termo = ("nominais (IPCA até " + ult_ipca + ", Focus de "
                             + (f"{data_focus:%d/%m/%Y}" if data_focus is not None else "— indisponível")
                             + f" e {_fmt(ipca_lp, 2)}% a.a. depois)")
            opcoes = {f"próximos {h} anos": h for h in (5, 10, 15) if h < len(fut)}
            opcoes["até o fim do prazo"] = len(fut)
            h = opcoes[b1.selectbox("Horizonte", list(opcoes), key=f"mef_capex_h_{op}")]
            f_h = fut.iloc[:h]
            b1.metric(f"{f_h.index.min()}–{f_h.index.max()}", f"R$ {_fmt(f_h.sum() / 1e3, 2)} bi",
                      help=f"R$ {rot_termo}.")
            b1.metric("Até o fim do prazo", f"R$ {_fmt(resto / 1e3, 2)} bi", help=f"R$ {rot_termo}.")
            if pd.notna(gap):
                b1.metric(f"MEF − realizado até {ult_dfp}", f"R$ {_fmt(gap)} mi",
                          help="Capex acumulado do MEF (ajustado) menos o capex realizado (CVM) nos anos comparados, "
                               f"tudo a preços de {ult_ipca} (sempre em termos reais, mesmo no modo nominal). Positivo = obras do cronograma de referência ainda não "
                               "executadas (atraso, reprogramação ou economia), que podem se somar aos próximos anos; "
                               "negativo = execução acima do MEF (antecipação, obra nova ou custo).")
            ac = f_h.cumsum() / resto
            fig = go.Figure([go.Bar(x=f_h.index.astype(str), y=f_h.values, name="Capex previsto (MEF)",
                                    marker_color=CORES["MEF"], text=[_fmt(x) for x in f_h.values], textposition="outside"),
                             go.Scatter(x=f_h.index.astype(str), y=ac.values, name="% acumulado do capex restante",
                                        yaxis="y2", mode="lines+markers", line=dict(color=CORES["REAL"], width=2))])
            fig.update_layout(height=320, margin=dict(l=10, r=10, t=30, b=10), legend=dict(orientation="h", y=1.15),
                              yaxis=dict(title="R$ mi nominais" if nominal else f"R$ mi de {ult_ipca}"),
                              yaxis2=dict(overlaying="y", side="right", range=[0, 1.05], autorange=False,
                                          tickformat=".0%", showgrid=False))
            b2.plotly_chart(fig, width="stretch")
            st.caption("Cronograma do MEF de referência (investimentos do estudo, inclui manutenção periódica), sem "
                       "deságio — o capex não muda com a tarifa ofertada. Convertido de ano de concessão para ano civil "
                       "pela regra explicada abaixo. Real: levado da data-base ao último IPCA publicado, sem inflação "
                       "futura. Nominal: cada mês corrigido pelo IPCA realizado e, no futuro, pelo Focus e pelo IPCA de "
                       f"longo prazo. Valores {rot_termo}. Não inclui aditivos/reequilíbrios posteriores ao leilão (ou "
                       "ao processo competitivo, no caso de otimização). É o cronograma do estudo, não o plano da "
                       "concessionária. Cálculo próprio.")
            if baixar:
                col_v = "capex_mef_rs_mi_nominal" if nominal else "capex_mef_rs_mi_" + ult_ipca.replace("/", "_")
                baixar(pd.DataFrame({"ano": f_h.index, col_v: f_h.round(1).values}), f"capex_previsto_mef_{op}")

    if c.empty:
        st.info("Sem anos civis com DFP ou tráfego completo e IPCA do ano inteiro dentro do prazo do MEF.")
        return
    a1, _ = st.columns([1, 2])
    termos = a1.radio("Valores em R$", ["Nominal", f"Real (preços de {ult_ipca})"], horizontal=True, key=f"mef_termos_{op}")
    real = termos.startswith("Real")
    v = c.copy()
    if real:
        for col in ("mef_rec", "real_rec", "mef_ebitda", "real_ebitda", "mef_capex", "real_capex"):
            v[col] = c[col] / c["defl"]
    x = v.index.astype(str)
    tem_veq = bool(v["mef_veq"].fillna(0).abs().sum() > 0)
    linhas = [("rec", "ebitda"), ("capex", "veq") if tem_veq else ("capex",)]
    for par in linhas:
        cols = st.columns(2)
        for i, ind in enumerate(par):
            ok = v[f"real_{ind}"].notna() & v[f"mef_{ind}"].notna()
            fig = go.Figure([go.Bar(x=x, y=v[f"mef_{ind}"], name="MEF ajustado" if ind != "veq" else "MEF (projetado)",
                                    marker_color=CORES["MEF"]),
                             go.Bar(x=x, y=v[f"real_{ind}"], name="Realizado (CVM)" if ind != "veq" else "Realizado (ANTT)",
                                    marker_color=CORES["REAL"])])
            sm, sr = v.loc[ok, f"mef_{ind}"].sum(), v.loc[ok, f"real_{ind}"].sum()
            dif = sr / sm - 1 if sm else np.nan
            sub = f"acumulado dos anos com dado: realizado {dif:+.0%} vs MEF" if pd.notna(dif) else "sem realizado"
            fig.update_layout(barmode="group", height=330, margin=dict(l=10, r=10, t=70, b=10),
                              title=dict(text=f"{ROT[ind]} ({UNID[ind]})<br><sup>{sub}</sup>", font=dict(size=14)),
                              legend=dict(orientation="h", yanchor="bottom", y=-0.25, x=0))
            cols[i].plotly_chart(fig, width="stretch")
    tab = pd.DataFrame({"Ano civil": v.index.astype(str), "Meses de contrato": v["meses_contrato"].astype(int)})
    for ind, rot in (("rec", "Receita"), ("ebitda", "EBITDA"), ("capex", "Capex"), ("veq", "VEQ (mi)"))[:4 if tem_veq else 3]:
        tab[f"{rot} MEF"] = v[f"mef_{ind}"].round(1).to_numpy()
        tab[f"{rot} real."] = v[f"real_{ind}"].round(1).to_numpy()
        base_ = v[f"mef_{ind}"].where(v[f"mef_{ind}"] >= 1)   # Δ% só com MEF positivo e relevante
        tab[f"{rot} Δ%"] = ((v[f"real_{ind}"] / base_ - 1) * 100).round(1).to_numpy()
    tab = tab.reset_index(drop=True)
    st.dataframe(tab, hide_index=True, width="stretch")
    if baixar:
        baixar(tab, f"mef_x_realizado_{op}")

    with st.expander("Como o ano de concessão do edital vira ano civil", expanded=False):
        st.markdown(
            f"- O MEF projeta tudo por **ano de concessão** (ano 1, ano 2, …). Aqui o ano 1 começa em **{ini:%d/%m/%Y}**, a "
            f"{orig_ini}{_txt_assin(m)}.{_txt_ini_modelo(m)}\n"
            "- Cada ano de concessão é dividido em **12 meses iguais** (1/12 do valor anual por mês, sem sazonalidade). "
            "Cada mês entra no **ano civil** em que começa. Um ano civil soma, portanto, o fim de um ano de concessão e o "
            "começo do seguinte, como na tabela abaixo.\n"
            f"- **Preços:** os valores do MEF estão a preços de {db_txt}. Cada mês é corrigido pelo IPCA acumulado da "
            "data-base até aquele mês (nominal). Na opção 'Real', MEF e realizado são deflacionados pela média do IPCA de "
            f"cada ano civil até {ult_ipca}.\n"
            "- **Receita e EBITDA** do MEF levam o deságio do leilão sobre a receita tarifária; **capex e VEQ** não. O VEQ "
            "do MEF entra só nos anos de concessão com cobrança prevista (receita tarifária > 0).\n"
            "- O **primeiro ano** comparado pode ser parcial (ver 'Meses de contrato') e, no começo do contrato, as praças "
            "abrem em datas diferentes das previstas — a diferença de VEQ e receita nesses anos é sobretudo de cronograma.")
        st.dataframe(mapa_anos(m["inicio_contrato"], [int(a) for a in v.index]), hide_index=True, width="stretch")
    st.caption(
        "Cálculo próprio. MEF: modelo econômico-financeiro de referência do leilão (fonte: " + str(m["fonte"]) + "; "
        + (str(m["fonte_veq"]) if _ok(m.get("fonte_veq")) else "VEQ não extraído deste MEF") + "). Realizado: DFP da CVM — receita líquida sem construção, EBITDA ajustado (+ constituição "
        "da provisão de manutenção, porque o MEF trata manutenção como capex), capex = capex da DFC + pagamento da provisão "
        "de manutenção — e tráfego da ANTT (veículos equivalentes, soma das praças; só anos civis com 12 meses publicados). "
        "O MEF de referência não é o plano de negócios do vencedor; diferença de capex pode ser cronograma, obra nova por "
        "reequilíbrio ou custo.")


# ------------------------------------------------------------------ compromisso de capex (MEF ANTT identificado)
AVISO_COMPROMISSO = (
    "Só entram contratos **da ANTT** para os quais foi identificado o MEF/EVTEA público do leilão (ou da otimização) "
    "— SPEs: {lista}. Ficam de fora concessões estaduais (ARTESP, Artemig, AGEMS, AGERGS etc.) e contratos ANTT sem "
    "modelo público localizado, então o total do grupo está **subestimado**. Capex = cronograma do MEF de referência "
    "(sem aditivos, reequilíbrios nem atrasos), do ano {ano} até o fim do prazo, a preços de {mes} (IPCA). Cálculo próprio.")


def compromissos(pasta_m: Path, ano_ini: int | None = None) -> tuple[pd.DataFrame, str, int]:
    """Capex do MEF a realizar por SPE, de ano_ini (padrão: ano do último IPCA) ao fim do prazo, a preços de hoje."""
    meta, ser = carregar()
    if meta.empty:
        return pd.DataFrame(), "", 0
    idx = indice(pasta_m)
    ano = ano_ini or idx.index[-1].year
    lin = []
    for _, m in meta.iterrows():
        try:
            g = mef_civil(m, ser, idx)
        except Exception:  # noqa: BLE001
            continue
        base = idx.get(pd.Period(m["data_base"], "M"), np.nan)
        k = float(idx.iloc[-1]) / base
        fut = g.loc[g.index >= ano, "capex"] * k
        lin.append({"id": m["id"], "capex_restante": float(fut.sum()), "capex_5a": float(fut.head(5).sum()),
                    "ano_fim": int(g.index.max()), "pico": int(fut.idxmax()) if len(fut) and fut.max() > 0 else None})
    return pd.DataFrame(lin), idx.index[-1].strftime("%m/%Y"), ano


def box_grupos(st, sel: pd.DataFrame, pasta_m: Path, grupos_filtro: list, cores: dict | None = None) -> None:
    """Visão geral: capex a realizar por grupo (sem filtro de grupo) ou por SPE dos grupos filtrados."""
    comp, mes, ano = compromissos(pasta_m)
    if comp.empty:
        return
    d = sel[["id", "nome", "grupo"]].merge(comp, on="id")
    with st.container(border=True):
        st.markdown(f"**Capex a realizar nos contratos ANTT com MEF identificado** — R$ bi a preços de {mes}, de {ano} "
                    "até o fim de cada prazo")
        if d.empty:
            st.caption("Nenhuma SPE do filtro tem MEF identificado.")
        else:
            cores = cores or {}
            if grupos_filtro:
                t = d.sort_values("capex_restante", ascending=False)
                tot = t["capex_restante"].sum()
                k1, k2 = st.columns([1, 3])
                k1.metric("Total do(s) grupo(s) selecionado(s)", f"R$ {tot / 1e3:,.2f} bi".replace(",", "X").replace(".", ",").replace("X", "."))
                k1.metric("Próximos 5 anos", f"R$ {t['capex_5a'].sum() / 1e3:,.2f} bi".replace(",", "X").replace(".", ",").replace("X", "."))
                fig = go.Figure(go.Bar(y=t["nome"], x=t["capex_restante"] / 1e3, orientation="h",
                                       marker_color=[cores.get(g, "#7FB3D5") for g in t["grupo"]],
                                       text=[f"{v / 1e3:.2f} ({v / tot:.0%})" for v in t["capex_restante"]], textposition="outside",
                                       customdata=np.stack([t["grupo"], t["capex_5a"] / 1e3], axis=1),
                                       hovertemplate="%{y} · %{customdata[0]}<br>restante: R$ %{x:.2f} bi<br>próx. 5 anos: R$ %{customdata[1]:.2f} bi<extra></extra>"))
                fig.update_layout(height=max(220, 45 * len(t) + 80), margin=dict(l=10, r=40, t=10, b=10),
                                  xaxis_title="R$ bi", yaxis=dict(autorange="reversed"))
                k2.plotly_chart(fig, width="stretch")
                tab = t.assign(**{"Capex restante (R$ bi)": (t["capex_restante"] / 1e3).round(2),
                                  "Próx. 5 anos (R$ bi)": (t["capex_5a"] / 1e3).round(2),
                                  "% do grupo": (t["capex_restante"] / tot * 100).round(1)})
                st.dataframe(tab[["nome", "grupo", "Capex restante (R$ bi)", "Próx. 5 anos (R$ bi)", "% do grupo", "ano_fim"]]
                             .rename(columns={"nome": "SPE", "grupo": "Grupo", "ano_fim": "Fim do prazo"}),
                             hide_index=True, width="stretch")
            else:
                g = d.groupby("grupo", dropna=False).agg(spes=("id", "size"), restante=("capex_restante", "sum"),
                                                         cinco=("capex_5a", "sum")).reset_index()
                g["grupo"] = g["grupo"].fillna("Sem grupo").replace("", "Sem grupo")
                g = g.sort_values("restante", ascending=False)
                k1, k2 = st.columns([1, 3])
                k1.metric("Total no filtro", f"R$ {g['restante'].sum() / 1e3:,.1f} bi".replace(",", "X").replace(".", ",").replace("X", "."))
                k1.metric("SPEs com MEF", int(g["spes"].sum()))
                k1.caption("Selecione um grupo na barra lateral para ver o compromisso por SPE.")
                fig = go.Figure(go.Bar(y=g["grupo"], x=g["restante"] / 1e3, orientation="h",
                                       marker_color=[cores.get(x, "#7FB3D5") for x in g["grupo"]],
                                       text=[f"{v / 1e3:.1f}" for v in g["restante"]], textposition="outside",
                                       customdata=np.stack([g["spes"], g["cinco"] / 1e3], axis=1),
                                       hovertemplate="%{y}<br>restante: R$ %{x:.2f} bi · %{customdata[0]} SPE(s)<br>"
                                                     "próx. 5 anos: R$ %{customdata[1]:.2f} bi<extra></extra>"))
                fig.update_layout(height=max(220, 40 * len(g) + 80), margin=dict(l=10, r=40, t=10, b=10),
                                  xaxis_title="R$ bi", yaxis=dict(autorange="reversed"))
                k2.plotly_chart(fig, width="stretch")
        st.caption(AVISO_COMPROMISSO.format(lista=", ".join(sorted(sel.loc[sel.id.isin(comp.id), "nome"])) or "nenhuma",
                                            ano=ano, mes=mes))


def participacao_grupo(st, op: str, cad: pd.DataFrame, pasta_m: Path) -> None:
    """Operacional por SPE: compromisso de capex da SPE vs o total identificado do grupo."""
    comp, mes, ano = compromissos(pasta_m)
    if comp.empty or op not in set(comp["id"]):
        return
    c = cad[["id", "nome", "grupo"]].merge(comp, on="id")
    grupo = c.loc[c.id == op, "grupo"].iloc[0]
    if pd.isna(grupo) or not str(grupo).strip():
        st.caption("Compromisso de capex (MEF ANTT) desta SPE não comparado a grupo: SPE sem grupo controlador no cadastro.")
        return
    gc = c[c.grupo == grupo].sort_values("capex_restante", ascending=False)
    tot = gc["capex_restante"].sum()
    este = float(gc.loc[gc.id == op, "capex_restante"].iloc[0])
    with st.container(border=True):
        st.markdown(f"**Compromisso de capex desta SPE no grupo {grupo}** — R$ bi a preços de {mes}, de {ano} ao fim do prazo")
        k1, k2 = st.columns([1, 2])
        k1.metric("Esta SPE", f"R$ {este / 1e3:,.2f} bi".replace(",", "X").replace(".", ",").replace("X", "."),
                  f"{este / tot:.0%} do identificado no grupo" if tot else None, delta_color="off")
        k1.metric(f"Total identificado do grupo ({len(gc)} SPE)", f"R$ {tot / 1e3:,.2f} bi".replace(",", "X").replace(".", ",").replace("X", "."))
        fig = go.Figure(go.Bar(y=gc["nome"], x=gc["capex_restante"] / 1e3, orientation="h",
                               marker_color=["#E4007C" if i == op else "#7FB3D5" for i in gc["id"]],
                               text=[f"{v / 1e3:.2f} ({v / tot:.0%})" for v in gc["capex_restante"]], textposition="outside"))
        fig.update_layout(height=max(180, 40 * len(gc) + 60), margin=dict(l=10, r=40, t=10, b=10), xaxis_title="R$ bi",
                          yaxis=dict(autorange="reversed"))
        k2.plotly_chart(fig, width="stretch")
        st.caption(AVISO_COMPROMISSO.format(lista=", ".join(sorted(c["nome"])), ano=ano, mes=mes)
                   + f" O total do grupo considera só as SPEs do {grupo} listadas acima.")
