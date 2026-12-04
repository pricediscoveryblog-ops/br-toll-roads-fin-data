"""Realizado (CVM) × estudo (MEF do leilão) por SPE — seção da aba 'Operacional por SPE'.

Dados (pipeline/):
- mef_spe_meta.csv  id;inicio_contrato;data_base;desagio;tir_mef;leilao;fonte
- mef_spe_anual.csv id;ano_concessao;serie;valor  (R$ mi a preços da data-base do MEF, por ano de concessão)
  séries: receita_tarifaria_bruta, receita_nao_tarifaria_bruta, deducoes, custos_operacionais, ebitda, capex

Método (cálculo próprio):
1. Deságio do leilão sobre a receita tarifária do MEF (o MEF de referência usa a tarifa-teto); as deduções
   (ISS/PIS/COFINS) acompanham na mesma proporção da receita bruta. EBITDA perde o mesmo valor líquido.
2. Ano de concessão → ano civil: rateio mês a mês a partir da data de assinatura do contrato.
3. Preços: cada mês do MEF é levado da data-base ao nível de preços daquele mês pelo IPCA realizado (IBGE).
4. Comparação com a CVM (exercício anual): receita líquida ajustada (sem construção), EBITDA ajustado
   (+ provisão de manutenção; o MEF trata manutenção como capex) e capex = capex da DFC + capex de manutenção
   (pagamento da provisão).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go

PASTA = Path(__file__).resolve().parent / "pipeline"
CORES = {"MEF": "#7FB3D5", "CVM": "#E4007C"}
ROT = {"rec": "Receita líquida (sem construção)", "ebitda": "EBITDA ajustado", "capex": "Capex (inclui manutenção)"}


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


def mef_civil(meta_r: pd.Series, ser: pd.DataFrame, idx: pd.Series) -> pd.DataFrame:
    """MEF ajustado pelo deságio, por ano civil: nominal (IPCA realizado) e a preços da data-base."""
    s = ser[ser["id"] == meta_r["id"]].pivot_table(index="ano_concessao", columns="serie", values="valor").sort_index()
    s = s.reindex(columns=["receita_tarifaria_bruta", "receita_nao_tarifaria_bruta", "deducoes", "ebitda", "capex"]).fillna(0.0)
    d = float(meta_r["desagio"])
    bruta = s["receita_tarifaria_bruta"] + s["receita_nao_tarifaria_bruta"]
    taxa = (s["deducoes"] / bruta.where(bruta > 0)).fillna(0.0)
    corte = s["receita_tarifaria_bruta"] * d * (1 - taxa)
    rec = (s["receita_tarifaria_bruta"] * (1 - d) + s["receita_nao_tarifaria_bruta"]) * (1 - taxa)
    ebitda = s["ebitda"] - corte
    base = idx.get(pd.Period(meta_r["data_base"], "M"), np.nan)
    t0 = pd.Timestamp(meta_r["inicio_contrato"])
    linhas = []
    for k in s.index:
        for mm in range(12):
            dt = t0 + pd.DateOffset(years=int(k) - 1, months=mm)
            f = idx.get(dt.to_period("M"), np.nan) / base
            linhas.append((dt.year, f, rec[k] / 12, ebitda[k] / 12, s.loc[k, "capex"] / 12))
    L = pd.DataFrame(linhas, columns=["ano", "f", "rec", "ebitda", "capex"])
    for c in ("rec", "ebitda", "capex"):
        L[c + "_nom"] = L[c] * L["f"]
    g = L.groupby("ano").agg(meses=("f", "size"), meses_ipca=("f", "count"),
                             **{c: (c, "sum") for c in ("rec", "ebitda", "capex", "rec_nom", "ebitda_nom", "capex_nom")})
    return g


def comparar(meta_r: pd.Series, ser: pd.DataFrame, fin_anual: pd.DataFrame, idx: pd.Series) -> pd.DataFrame:
    """Uma linha por ano civil com MEF (nominal) e CVM, só anos com DFP e IPCA completo no ano."""
    g = mef_civil(meta_r, ser, idx)
    f = fin_anual.copy()
    f["ano"] = pd.to_datetime(f["dt_fim"]).dt.year
    f["capex_cmp"] = f["capex"].fillna(0) + f["capex_manut"].fillna(0)
    f = f.groupby("ano").agg(cvm_rec=("receita_aj", "sum"), cvm_ebitda=("ebitda_aj", "sum"), cvm_capex=("capex_cmp", "sum"))
    j = g.join(f, how="inner")
    j = j[j["meses_ipca"] == j["meses"]]
    out = pd.DataFrame({"mef_rec": j["rec_nom"], "cvm_rec": j["cvm_rec"], "mef_ebitda": j["ebitda_nom"],
                        "cvm_ebitda": j["cvm_ebitda"], "mef_capex": j["capex_nom"], "cvm_capex": j["cvm_capex"],
                        "meses_contrato": j["meses"]})
    # deflator para 'real': média do índice no ano civil
    med = idx.groupby(idx.index.year).mean()
    out["defl"] = med.reindex(out.index).to_numpy() / float(idx.iloc[-1])
    return out


def secao(st, op: str, nome: str, fin: pd.DataFrame, pasta_m: Path, baixar=None) -> None:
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
    fa = fin[(fin["id"] == op) & (fin["tipo"] == "anual")]
    if fa.empty:
        st.info("Sem DFP anual desta SPE na CVM para comparar.")
        return
    c = comparar(m, ser, fa, idx)
    if c.empty:
        st.info("Sem anos civis com DFP e IPCA completos dentro do prazo do MEF.")
        return
    a1, a2 = st.columns([1, 2])
    termos = a1.radio("Valores", ["Nominal", f"Real (preços de {idx.index[-1].strftime('%m/%Y')})"], horizontal=True,
                      key=f"mef_termos_{op}")
    real = termos.startswith("Real")
    k = (1 / c["defl"]) if real else 1.0
    v = c.copy()
    for col in ("mef_rec", "cvm_rec", "mef_ebitda", "cvm_ebitda", "mef_capex", "cvm_capex"):
        v[col] = c[col] * k
    a2.caption(f"MEF de referência a preços de {pd.Period(m['data_base'], 'M').strftime('%m/%Y')} · {m['leilao']}. "
               f"Contrato assinado em {pd.Timestamp(m['inicio_contrato']):%d/%m/%Y}.")
    cols = st.columns(3)
    x = v.index.astype(str)
    for i, ind in enumerate(("rec", "ebitda", "capex")):
        fig = go.Figure([go.Bar(x=x, y=v[f"mef_{ind}"], name="MEF ajustado", marker_color=CORES["MEF"]),
                         go.Bar(x=x, y=v[f"cvm_{ind}"], name="Realizado (CVM)", marker_color=CORES["CVM"])])
        acum_m, acum_c = v[f"mef_{ind}"].sum(), v[f"cvm_{ind}"].sum()
        dif = acum_c / acum_m - 1 if acum_m else np.nan
        fig.update_layout(barmode="group", height=330, margin=dict(l=10, r=10, t=60, b=10),
                          title=dict(text=f"{ROT[ind]} (R$ mi)<br><sup>acumulado: realizado {dif:+.0%} vs MEF</sup>",
                                     font=dict(size=14)),
                          legend=dict(orientation="h", y=-0.15))
        cols[i].plotly_chart(fig, width="stretch")
    tab = pd.DataFrame({"Ano": v.index, "Meses do contrato no ano": v["meses_contrato"].astype(int)})
    for ind, rot in (("rec", "Receita"), ("ebitda", "EBITDA"), ("capex", "Capex")):
        tab[f"{rot} MEF"] = v[f"mef_{ind}"].round(1).to_numpy()
        tab[f"{rot} CVM"] = v[f"cvm_{ind}"].round(1).to_numpy()
        tab[f"{rot} Δ%"] = ((v[f"cvm_{ind}"] / v[f"mef_{ind}"] - 1) * 100).round(1).to_numpy()
    tot = {"Ano": "Acumulado", "Meses do contrato no ano": int(v["meses_contrato"].sum())}
    for ind, rot in (("rec", "Receita"), ("ebitda", "EBITDA"), ("capex", "Capex")):
        sm, sc = v[f"mef_{ind}"].sum(), v[f"cvm_{ind}"].sum()
        tot.update({f"{rot} MEF": round(sm, 1), f"{rot} CVM": round(sc, 1), f"{rot} Δ%": round((sc / sm - 1) * 100, 1)})
    tab = pd.concat([tab.astype({"Ano": str}), pd.DataFrame([tot])], ignore_index=True)
    st.dataframe(tab, hide_index=True, width="stretch")
    if baixar:
        baixar(tab, f"mef_x_cvm_{op}")
    st.caption(
        "Cálculo próprio. MEF: modelo econômico-financeiro de referência do leilão (fonte: " + str(m["fonte"]) + "). "
        "Ajustes: deságio do leilão aplicado à receita tarifária (deduções na mesma proporção; o EBITDA cai o mesmo "
        "valor líquido); ano de concessão rateado mês a mês para o ano civil a partir da assinatura; preços da data-base "
        "do MEF levados a cada mês pelo IPCA realizado (IBGE). Realizado: DFP da CVM — receita líquida sem construção, "
        "EBITDA ajustado (+ constituição da provisão de manutenção, porque o MEF trata manutenção como capex) e capex = "
        "capex da DFC + pagamento da provisão de manutenção. O MEF de referência não é o plano de negócios do vencedor; "
        "diferença de capex pode ser cronograma (antecipação/atraso), obra nova por reequilíbrio ou custo. Primeiro e "
        "último ano podem ser parciais (ver meses do contrato no ano).")
