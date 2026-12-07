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
import plotly.graph_objects as go
from plotly.subplots import make_subplots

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
             "ebitda": "EBITDA", "veq_milhoes": "Tráfego (VEQ pedagiados, milhões)", "da": "Depreciação e amortização",
             "ir": "IR/CSLL desalavancado", "fcff": "Fluxo de caixa livre do projeto (FCFF)"}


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


def _sanear(st, key: str, opcoes, multi: bool = False) -> None:
    """Widget com chave fixa cujas opções mudam com os filtros: se o valor guardado não existe mais nas opções, descarta
    (multi: mantém só os itens válidos) para o widget não travar nem dar erro."""
    if key not in st.session_state:
        return
    v = st.session_state[key]
    if multi:
        if v is not None and any(x not in opcoes for x in v):
            st.session_state[key] = [x for x in v if x in opcoes]
    elif v not in opcoes:
        del st.session_state[key]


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
    # filtros como botões (pills): o texto de cada opção fica inteiro na tela; os multiselect em 4 colunas cortavam os
    # rótulos ("Edital publi…"). Clique liga/desliga a opção; nada selecionado = nenhum projeto.
    def _filtro(col, rotulo, opcoes, key, help=None):
        _sanear(st, key, opcoes, multi=True)
        v = col.pills(rotulo, opcoes, selection_mode="multi", default=opcoes, key=key, help=help)
        return list(v or [])

    f1, f2 = st.columns(2)
    ag = _filtro(f1, "Agência", sorted(cad.agencia.unique()), "pf_ag")
    stt = _filtro(f2, "Status", ["Edital publicado", "Em estudo"], "pf_st")
    f3, f4 = st.columns(2)
    tp = _filtro(f3, "Tipo", ["Nova concessão", "Otimização contratual"], "pf_tp")
    regs = sorted(set(pesos.regiao))
    rg = _filtro(f4, "Região", regs, "pf_rg",
                 help="Projeto em mais de uma região entra em cada uma pela fração da extensão em cada UF "
                      "(rateio por km — cálculo próprio).")
    sel = cad[cad.agencia.isin(ag) & cad.status_txt.isin(stt) & cad.tipo_rot.isin(tp)]
    ids_reg = set(pesos[pesos.regiao.isin(rg)].id_pipeline)
    sel = sel[sel.id_pipeline.isin(ids_reg)]
    # "Projetos": a lista de opções muda com os filtros acima. Com chave fixa, o Streamlit guardava a seleção antiga e
    # os projetos que saíam por um filtro não voltavam ao recolocá-lo (aba presa em "Nenhum projeto" até recarregar).
    # Agora só se lembra do que o usuário tirou À MÃO (pf_proj_fora); o resto volta sozinho quando o filtro volta.
    opc_proj = list(sel.lote)
    fora = set(st.session_state.get("pf_proj_fora", set()))
    k_proj = "pf_proj_" + str(abs(hash(tuple(opc_proj))))
    proj = st.multiselect("Projetos", opc_proj, default=[l_ for l_ in opc_proj if l_ not in fora], key=k_proj,
                          help="Projetos que você tirar daqui continuam fora mesmo mudando os filtros acima; "
                               "os que saírem por um filtro voltam quando o filtro voltar.")
    st.session_state["pf_proj_fora"] = (fora - set(opc_proj)) | (set(opc_proj) - set(proj))
    sel = sel[sel.lote.isin(proj)]
    if sel.empty:
        st.warning("Nenhum projeto com esses filtros.")
        return
    w = pesos[pesos.id_pipeline.isin(sel.id_pipeline) & pesos.regiao.isin(rg)]
    peso_proj = w.groupby("id_pipeline").peso.sum()  # fração do projeto dentro das regiões filtradas

    # ---- base de preços (botão real x nominal) e premissas
    try:
        pm = pasta_macro()
        idx = indice_ipca(pd.read_csv(pm / "ipca_mensal.csv"))
        foc = pd.read_csv(pm / "focus_anual.csv", parse_dates=["data"])
        foc = foc[foc.indicador.eq("IPCA")]
        foc = foc[foc.data.eq(foc.data.max())]
        focus = dict(zip(foc.ano_ref.astype(int), foc.mediana.astype(float)))
        data_focus = foc.data.max()
    except Exception:  # noqa: BLE001
        idx, focus, data_focus = pd.Series(dtype=float), {}, None
    if idx.empty:
        st.error("Série do IPCA indisponível: sem conversão de preços.")
        return
    ult = idx.index[-1]
    MES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
    rot_mes = lambda per: f"{MES[per.month - 1]}/{per.year}"  # noqa: E731
    b1, b2 = st.columns([1, 2])
    termos = b1.radio("Valores em", ["Real", "Nominal"], horizontal=True, key="pf_termos",
                      help="Real: todos os anos a preços de um mesmo mês (dá para somar projetos). Nominal: valores "
                           "correntes de cada ano (IPCA realizado + Focus + IPCA de longo prazo).")
    opc_base = [f"{rot_mes(ult)} (último IPCA)"] + [f"dez/{y}" for y in range(ult.year - (ult.month < 12), 2019, -1)]
    if len(sel) == 1 and sel.data_base.iloc[0]:
        opc_base.append(f"data-base do estudo ({rot_mes(pd.Period(sel.data_base.iloc[0], freq='M'))})")
    _sanear(st, "pf_anobase", opc_base)
    base_txt = b2.selectbox("Ano-base (preços de)", opc_base, index=0, key="pf_anobase", disabled=termos == "Nominal",
                            help="Só no modo real. 'Data-base do estudo' aparece quando há um projeto só: projetos têm "
                                 "data-bases diferentes e não se somam nelas.")
    if base_txt.startswith("data-base"):
        per_base = pd.Period(sel.data_base.iloc[0], freq="M")
    elif base_txt.startswith("dez/"):
        per_base = pd.Period(f"{base_txt[4:]}-12", freq="M")
    else:
        per_base = ult
    with st.expander("Premissas de calendário, inflação e IR (cálculo próprio)", expanded=False):
        p1, p2, p3 = st.columns(3)
        ano_estudo = p1.number_input("Ano 1 presumido dos projetos em estudo", 2026, 2035, 2028, key="pf_ano1",
                                     help="Projetos com edital: ano 1 = ano seguinte ao leilão (assunção do contrato). "
                                          "Em estudo não há data: usa este ano.")
        ipca_lp = p2.number_input("IPCA de longo prazo após o horizonte do Focus (% a.a.)", 0.0, 15.0, 3.0, 0.25,
                                  key="pf_ipca", help="Padrão: centro da meta de inflação (3,0%).")
        fonte_da = p3.radio("Depreciação e amortização", ["Modelada no MEF (quando houver)", "Estimada (linear até o fim do contrato)"],
                            key="pf_da", help="Modelada: a curva de amortização do próprio MEF (em geral pela curva de "
                                              "demanda), a preços da data-base — ao passar para nominal ela fica corrigida "
                                              "pela inflação, o que a lei não permite (IR subestimado). Estimada: o capex "
                                              "nominal de cada ano amortizado em linha reta do ano seguinte até o fim do "
                                              "prazo, sem correção. A linear não corrige pela inflação (eleva o IR) mas "
                                              "antecipa a dedução frente à curva de demanda (reduz o IR no início): o "
                                              "efeito líquido varia por projeto.")
        q1, q2, q3 = st.columns(3)
        aliq = q1.number_input("IRPJ + adicional + CSLL (%)", 0.0, 50.0, 34.0, 0.5, key="pf_aliq") / 100
        sudam = q2.checkbox("Aplicar redução de 75% do IRPJ (SUDAM/SUDENE) onde couber", value=False, key="pf_sudam",
                            help="Projetos inteiramente em UFs da área da SUDAM/SUDENE (aqui: Rota 2 de Julho/BA e "
                                 "Rota Agro Central/MT-RO). IR efetivo = 25% × 25% + 9% = 15,25%. Depende de laudo "
                                 "constitutivo — premissa, não garantia.")
        trava = q3.number_input("Limite de compensação de prejuízo fiscal (% do lucro)", 0.0, 100.0, 30.0, 5.0,
                                key="pf_trava") / 100

    # ---- níveis de preço: índice do IPCA (passado) e projeção (futuro, meio do ano)
    def nivel(per: pd.Period) -> float:
        if per <= ult:
            return float(idx[idx.index <= per].iloc[-1]) if (idx.index <= per).any() else float(idx.iloc[0])
        f = 1.0
        cur = ult
        while cur < per:
            cur = cur + 1
            f *= (1 + focus.get(cur.year, ipca_lp) / 100) ** (1 / 12)
        return float(idx.iloc[-1]) * f
    nivel_ano = {}

    def niv_y(y: int) -> float:
        if y not in nivel_ano:
            nivel_ano[y] = nivel(pd.Period(f"{y}-06", freq="M"))
        return nivel_ano[y]
    L_base = nivel(per_base)
    nota_base = (f"R$ a preços de {rot_mes(per_base)} (IPCA)" if termos == "Real" else
                 "R$ nominais (IPCA realizado até " + rot_mes(ult) + ", Focus de "
                 + (data_focus.strftime("%d/%m/%Y") if data_focus is not None else "?") + f" e {ipca_lp:.2f}% a.a. depois)")

    sel = sel.copy()
    sel["ano1"] = np.where(sel.data.notna(), sel.data.dt.year + 1, ano_estudo).astype(int)
    sel["prazo"] = pd.to_numeric(sel.prazo_anos, errors="coerce")
    sel["L_db"] = sel.data_base.map(lambda d: nivel(pd.Period(d, freq="M")) if d else np.nan)
    SUDAM_UF = {"AC", "AM", "AP", "PA", "RO", "RR", "TO", "MT", "MA", "AL", "BA", "CE", "PB", "PE", "PI", "RN", "SE"}
    sel["elegivel_sudam"] = sel.ufs.map(lambda u: all(x.strip() in SUDAM_UF for x in str(u).split("/")))

    # ---- séries anuais do MEF em nominal (base para o IR) e conversão para a visão escolhida
    m = mef[mef.id_pipeline.isin(sel.id_pipeline)].copy()
    fluxo = pd.DataFrame()
    if not m.empty:
        m = m.merge(meta[["id_pipeline", "data_base"]].rename(columns={"data_base": "db_mef"}), on="id_pipeline", how="left")
        mapa = {"capex": "capex", "custos_operacionais": "opex", "outras_despesas": "opex", "seguros_garantias": "opex",
                "receita_tarifaria_bruta": "receita", "receita_nao_tarifaria_bruta": "receita", "ebitda": "ebitda",
                "veq_milhoes": "veq_milhoes", "da": "da_modelo", "ir_modelo_projeto": "ir_modelo"}
        rec = m[m.serie.isin(["receita_tarifaria_bruta", "receita_nao_tarifaria_bruta", "receita_liquida"])].pivot_table(
            index=["id_pipeline", "ano_concessao"], columns="serie", values="valor", aggfunc="sum").reset_index()
        m["serie_g"] = m.serie.map(mapa)
        m = m.dropna(subset=["serie_g"]).pivot_table(index=["id_pipeline", "db_mef", "ano_concessao"], columns="serie_g",
                                                     values="valor", aggfunc="sum").reset_index()
        m = m.merge(rec, on=["id_pipeline", "ano_concessao"], how="left")
        m = m.merge(sel[["id_pipeline", "lote", "ano1", "prazo", "elegivel_sudam"]], on="id_pipeline")
        m["ano"] = m.ano1 + m.ano_concessao - 1
        m["L_db"] = m.db_mef.map(lambda d: nivel(pd.Period(d, freq="M")))
        m["L_ano"] = m.ano.map(niv_y)
        m["k_nom"] = m.L_ano / m.L_db                       # preços da data-base -> nominal do ano
        for c in ("capex", "opex", "receita", "ebitda", "da_modelo", "ir_modelo", "veq_milhoes", "receita_tarifaria_bruta",
                  "receita_nao_tarifaria_bruta", "receita_liquida"):
            if c not in m:
                m[c] = np.nan
            if c != "veq_milhoes":
                m[c + "_n"] = m[c] * m.k_nom
        # cenário (widgets na seção do FCFF; lidos do session_state para valer já no cálculo)
        des = float(st.session_state.get("pf_desagio", 0.0)) / 100
        sob = float(st.session_state.get("pf_sobrecusto", 0.0)) / 100
        # parcela da receita bruta que vira receita líquida (PIS/COFINS/ISS do próprio MEF); sem dado: 85,75%
        bruta = m.receita_tarifaria_bruta.fillna(0) + m.receita_nao_tarifaria_bruta.fillna(0)
        m["k_liq"] = (m.receita_liquida / bruta.where(bruta > 0)).clip(0.5, 1.0).fillna(0.8575)

        def fluxo_ir(ebitda, capex, da_mod, prazo, a_ef, usar_modelo):
            n = len(ebitda)
            fim = max(n, prazo)
            if usar_modelo:
                da = da_mod
            else:
                da = np.zeros(n)
                for i in range(n):  # capex do ano i amortizado em linha reta de i+1 até o fim do prazo
                    ini = min(i + 1, fim - 1)
                    for j in range(ini, min(fim, n)):
                        da[j] += capex[i] / (fim - ini)
            ebit = ebitda - da
            prej, irs = 0.0, []
            for e in ebit:  # compensação de prejuízo fiscal limitada a `trava` do lucro do ano
                if e <= 0:
                    prej += -e
                    irs.append(0.0)
                else:
                    comp = min(prej, trava * e)
                    prej -= comp
                    irs.append(a_ef * (e - comp))
            irs = np.array(irs)
            return da, ebit, irs, ebitda - irs - capex

        partes = []
        for pid, g in m.sort_values("ano_concessao").groupby("id_pipeline"):
            g = g.copy()
            prazo = int(g.prazo.iloc[0]) if pd.notna(g.prazo.iloc[0]) else len(g)
            usar_modelo = fonte_da.startswith("Modelada") and g.da_modelo.notna().any()
            a_ef = (0.25 * 0.25 + 0.09) if (sudam and g.elegivel_sudam.iloc[0]) else aliq
            ebitda0 = g.ebitda_n.fillna(0).to_numpy()
            capex0 = g.capex_n.fillna(0).to_numpy()
            da_mod = g.da_modelo_n.fillna(0).to_numpy()
            _, _, ir_b, fcff_b = fluxo_ir(ebitda0, capex0, da_mod, prazo, a_ef, usar_modelo)
            # cenário: deságio reduz a receita tarifária (e a líquida na proporção do MEF); sobrecusto aumenta o capex
            # e, com ele, a D&A
            ebitda_s = ebitda0 - des * g.receita_tarifaria_bruta_n.fillna(0).to_numpy() * g.k_liq.to_numpy()
            capex_s = capex0 * (1 + sob)
            da, ebit, ir, fcff = fluxo_ir(ebitda_s, capex_s, da_mod * (1 + sob), prazo, a_ef, usar_modelo)
            g["ir_b_n"], g["fcff_b_n"] = ir_b, fcff_b
            g["ebitda_s_n"], g["capex_s_n"], g["da_n"], g["ebit_n"], g["ir_n"], g["fcff_n"] = ebitda_s, capex_s, da, ebit, ir, fcff
            g["da_fonte"] = "MEF" if usar_modelo else "estimada"
            g["aliq_ef"] = a_ef
            partes.append(g)
        fluxo = pd.concat(partes, ignore_index=True)
        # visão: nominal = como está; real = trazido para o nível de preços do ano-base
        k_vis = 1.0 if termos == "Nominal" else L_base / fluxo.L_ano
        for c in ("capex", "opex", "receita", "ebitda", "da", "ir", "ebit", "fcff", "ir_modelo", "ir_b", "fcff_b",
                  "ebitda_s", "capex_s"):
            fluxo[c + "_v"] = fluxo[c + "_n"] * k_vis
        fluxo["peso"] = fluxo.id_pipeline.map(peso_proj).fillna(1)

    # ---- tabela-resumo por projeto
    t = sel[["id_pipeline", "status_txt", "tipo_rot", "agencia", "lote", "ufs", "regioes", "extensao_km", "data",
             "ano1", "data_base", "L_db", "capex_bi", "opex_bi", "receita_tarifaria_bi", "receita_acessoria_bi", "tir",
             "fonte_resumo", "obs"]].copy()
    t["peso"] = t.id_pipeline.map(peso_proj).fillna(1)
    # número publicado (sem cronograma anual): real -> nível do ano-base; nominal -> preços de hoje (não há como
    # calcular o nominal sem saber quando o gasto acontece); sem data-base: como publicado
    k_pub = (L_base if termos == "Real" else float(idx.iloc[-1])) / t.L_db
    k_pub = k_pub.fillna(1.0)
    t["capex_pub"] = t.capex_bi * t.peso * k_pub
    t["opex_pub"] = t.opex_bi * t.peso * k_pub
    t["receita_pub"] = (t.receita_tarifaria_bi.fillna(0) + t.receita_acessoria_bi.fillna(0)).replace(0, np.nan) * t.peso * k_pub
    if not fluxo.empty:
        tot = fluxo.assign(**{c: fluxo[c + "_v"] * fluxo.peso / 1000 for c in ("capex", "opex", "receita", "ebitda", "ir", "fcff")}
                           ).groupby("id_pipeline")[["capex", "opex", "receita", "ebitda", "ir", "fcff"]].sum()
    else:
        tot = pd.DataFrame(columns=["capex", "opex", "receita", "ebitda", "ir", "fcff"])
    for s_ in ("capex", "opex", "receita", "ebitda", "ir", "fcff"):
        t[f"{s_}_mef"] = t.id_pipeline.map(tot[s_])
    t["tem_mef"] = t.id_pipeline.isin(set(meta.id_pipeline))
    t["capex_x"] = t.capex_mef.fillna(t.capex_pub)
    t["opex_x"] = t.opex_mef.fillna(t.opex_pub)
    t["receita_x"] = t.receita_mef.fillna(t.receita_pub)

    k = st.columns(5)
    k[0].metric("Projetos", len(t))
    k[1].metric("Extensão (km)", f"{(pd.to_numeric(t.extensao_km, errors='coerce') * t.peso).sum():,.0f}".replace(",", "."))
    k[2].metric("Capex (R$ bi)", f"{t.capex_x.sum():,.1f}".replace(".", ","))
    k[3].metric("Opex (R$ bi)", f"{t.opex_x.sum():,.1f}".replace(".", ","))
    k[4].metric("Receita bruta (R$ bi)", f"{t.receita_x.sum():,.1f}".replace(".", ","))
    st.caption(f"Valores em {nota_base}, soma do prazo de cada concessão"
               + (", só a fração das regiões filtradas" if (t.peso < 0.999).any() else "")
               + ". Capex, opex e receita do MEF quando há o modelo; sem MEF, o número publicado na página do projeto. "
                 + ("Projetos sem MEF entram a preços de hoje mesmo no nominal (sem cronograma anual não há como "
                    "inflacionar). " if termos == "Nominal" else "")
                 + "Sem data-base publicada (otimizações da Litoral Sul, Planalto Sul e Transbrasiliana), o valor entra "
                   "como publicado.")

    show = t.assign(
        Leilão=t.data.map(lambda d: f"{d:%d/%m/%Y}" if pd.notna(d) else "sem data"),
        **{"Data-base": t.data_base.replace("", "n/d"), "TIR estudo (%)": t.tir * 100,
           "Capex pub.": t.capex_pub, "Capex MEF": t.capex_mef, "Opex pub.": t.opex_pub, "Opex MEF": t.opex_mef,
           "Receita": t.receita_x, "EBITDA MEF": t.ebitda_mef, "MEF": t.tem_mef.map({True: "sim", False: "não"})})
    show = show.rename(columns={"status_txt": "Status", "tipo_rot": "Tipo", "agencia": "Agência", "lote": "Projeto",
                                "ufs": "UF", "regioes": "Região", "ano1": "Ano 1 (premissa)", "obs": "Observação",
                                "fonte_resumo": "Fonte do resumo"})
    cols = ["Status", "Tipo", "Agência", "Projeto", "UF", "Região", "Leilão", "Ano 1 (premissa)", "Data-base",
            "TIR estudo (%)", "Capex pub.", "Capex MEF", "Opex pub.", "Opex MEF", "Receita", "EBITDA MEF", "MEF",
            "Fonte do resumo", "Observação"]
    nf = {c: st.column_config.NumberColumn(format="%.2f") for c in
          ("Capex pub.", "Capex MEF", "Opex pub.", "Opex MEF", "Receita", "EBITDA MEF", "TIR estudo (%)")}
    st.dataframe(show[cols].sort_values(["Status", "Projeto"]), hide_index=True, width="stretch", column_config=nf)
    st.caption(f"Valores em R$ bi ({nota_base}). 'pub.' = total publicado na página do projeto; 'MEF' = soma das séries "
               "anuais do modelo. Podem diferir: o MEF pode ser mais recente que a página (ex.: Rota Portuária do Sul "
               "pós-audiência, data-base jan/26) ou classificar itens de outra forma. Opex do MEF = custos e despesas "
               "operacionais (+ outras despesas e seguros/garantias, quando o modelo separa). Sem MEF público extraído: "
               "Polo Goiânia, Circuito das Águas e as otimizações da Litoral Sul, Planalto Sul e Transbrasiliana.")

    if fluxo.empty:
        st.info("Nenhum projeto filtrado tem MEF com série anual.")
        return
    un = "R$ mi " + (f"a preços de {rot_mes(per_base)}" if termos == "Real" else "nominais")

    # ---- fluxos anuais
    st.subheader("Fluxos anuais previstos nos estudos (MEF)")
    a1, a2 = st.columns([1, 1])
    visao = a1.radio("Agrupar por", ["Projeto", "Região"], horizontal=True, key="pf_vis")
    serie = a2.selectbox("Indicador", ["capex", "opex", "receita", "ebitda", "da", "ir", "fcff", "veq_milhoes"],
                         format_func=lambda s: {**ROT_SERIE, "da": "Depreciação e amortização",
                                                "ir": "IR/CSLL desalavancado (cálculo próprio)",
                                                "fcff": "Fluxo de caixa livre do projeto (cálculo próprio)"}[s],
                         key="pf_serie")
    col_v = "veq_milhoes" if serie == "veq_milhoes" else serie + "_v"
    d = fluxo[["id_pipeline", "lote", "ano", col_v]].rename(columns={col_v: "valor"})
    if visao == "Região":
        d = d.merge(w.groupby(["id_pipeline", "regiao"], as_index=False).peso.sum(), on="id_pipeline")
        d = d.assign(valor=d.valor * d.peso, grupo=d.regiao)
    else:
        d = d.assign(valor=d.valor * d.id_pipeline.map(peso_proj).fillna(1), grupo=d.lote)
    g = d.groupby(["ano", "grupo"], as_index=False).valor.sum()
    un_s = "milhões de VEQ" if serie == "veq_milhoes" else un
    if serie == "veq_milhoes":
        fig = px.line(g, x="ano", y="valor", color="grupo", labels={"ano": "", "valor": un_s, "grupo": ""})
    else:
        fig = px.bar(g, x="ano", y="valor", color="grupo", labels={"ano": "", "valor": un_s, "grupo": ""})
        fig.update_layout(barmode="relative")
    fig.update_layout(title=f"{ROT_SERIE.get(serie, serie)} por ano civil — {un_s}", height=430,
                      legend=dict(orientation="h", y=-0.2))
    st.plotly_chart(fig, width="stretch")
    st.caption("Ano civil = ano 1 presumido + ano de concessão − 1 (assunção no ano seguinte ao leilão; projetos em estudo "
               f"a partir de {ano_estudo}). Nominal: nível de preços no meio de cada ano. Tráfego = veículos equivalentes "
               "pedagiados no ano conforme o modelo (soma das praças/pórticos) — conceito do próprio MEF.")

    # ---- fluxo de caixa do projeto e furo de caixa
    st.subheader("Fluxo de caixa livre do projeto (desalavancado) e furo de caixa — cálculo próprio")
    c1, c2 = st.columns(2)
    c1.slider("Deságio na tarifa (%)", 0.0, 18.0, step=0.5, key="pf_desagio",
              help="Reduz a receita tarifária bruta em todo o prazo (receita líquida na proporção do MEF). Limite de 18%.")
    c2.slider("Sobrecusto de capex (%)", 0.0, 15.0, step=0.5, key="pf_sobrecusto",
              help="Aumenta o capex de todos os anos (e a D&A junto). Limite de 15%.")
    cenario = des > 0 or sob > 0
    fx = fluxo.assign(fcff_p=fluxo.fcff_v * fluxo.peso, fcff_bp=fluxo.fcff_b_v * fluxo.peso)
    agg = fx.groupby("ano", as_index=False).agg(fcff=("fcff_p", "sum"), fcff_b=("fcff_bp", "sum"))
    agg["acumulado"] = agg.fcff.cumsum()
    agg["acumulado_b"] = agg.fcff_b.cumsum()
    fig2 = px.bar(agg, x="ano", y="fcff", labels={"ano": "", "fcff": un})
    fig2.add_scatter(x=agg.ano, y=agg.acumulado, mode="lines", line=dict(width=3),
                     name="FCFF acumulado" + (f" (deságio {des:.1%}, sobrecusto {sob:.1%})".replace(".", ",") if cenario else ""))
    if cenario:
        fig2.add_scatter(x=agg.ano, y=agg.acumulado_b, mode="lines", name="FCFF acumulado — estudo (sem deságio/sobrecusto)",
                         line=dict(width=2, dash="dash", color="#9E9E9E"))
    fig2.update_layout(title=f"FCFF anual e acumulado — {len(fx.id_pipeline.unique())} projeto(s) com MEF — {un}",
                       height=420, legend=dict(orientation="h", y=-0.2))
    st.plotly_chart(fig2, width="stretch")

    def irr(v):
        v = np.asarray(v, dtype=float)
        if not (v < 0).any() or not (v > 0).any():
            return np.nan
        lo, hi = -0.9, 1.0
        f = lambda r: float(np.sum(v / (1 + r) ** np.arange(len(v))))  # noqa: E731
        if f(lo) * f(hi) > 0:
            return np.nan
        for _ in range(200):
            mid = (lo + hi) / 2
            if f(lo) * f(mid) <= 0:
                hi = mid
            else:
                lo = mid
        return mid

    linhas = []
    for pid, g in fluxo.sort_values("ano").groupby("id_pipeline"):
        cum = (g.fcff_v * g.peso).cumsum().to_numpy()
        cum_b = (g.fcff_b_v * g.peso).cumsum().to_numpy()
        i_min = int(np.argmin(cum))
        pos = np.where((cum >= 0) & (np.arange(len(cum)) > i_min))[0]
        fcff_real_db = (g.fcff_n / g.k_nom).to_numpy()  # FCFF a preços da data-base -> TIR real comparável ao estudo
        linhas.append({"Projeto": g.lote.iloc[0], "Furo máximo (R$ bi)": -min(0.0, cum[i_min]) / 1000,
                       "Furo do estudo (R$ bi)": -min(0.0, cum_b.min()) / 1000,
                       "Δ furo (R$ bi)": (-min(0.0, cum[i_min]) + min(0.0, cum_b.min())) / 1000,
                       "Ano do furo máximo": int(g.ano.iloc[i_min]) if cum[i_min] < 0 else None,
                       "Anos com FCFF < 0": int((g.fcff_v < 0).sum()),
                       "Payback (ano civil)": int(g.ano.iloc[pos[0]]) if len(pos) else None,
                       "IR/CSLL no prazo (R$ bi)": (g.ir_v * g.peso).sum() / 1000,
                       "IR do MEF (R$ bi)": (g.ir_modelo_v * g.peso).sum() / 1000 if g.ir_modelo.notna().any() else np.nan,
                       "Alíquota efetiva (%)": g.aliq_ef.iloc[0] * 100, "D&A": g.da_fonte.iloc[0],
                       "_tir_cen": irr(fcff_real_db) * 100,
                       "_tir_base": irr((g.fcff_b_n / g.k_nom).to_numpy()) * 100,
                       "_tir_nom": irr(g.fcff_n.to_numpy()) * 100,
                       "_tir_ed": float(sel.loc[sel.id_pipeline == pid, "tir"].iloc[0]) * 100
                       if pd.notna(sel.loc[sel.id_pipeline == pid, "tir"].iloc[0]) else np.nan})
    cum_t = agg.acumulado.to_numpy()
    i_t = int(np.argmin(cum_t))
    pos_t = np.where((cum_t >= 0) & (np.arange(len(cum_t)) > i_t))[0]
    cum_tb = agg.acumulado_b.to_numpy()
    linhas.append({"Projeto": "TOTAL (projetos filtrados com MEF)", "Furo máximo (R$ bi)": -min(0.0, cum_t[i_t]) / 1000,
                   "Furo do estudo (R$ bi)": -min(0.0, cum_tb.min()) / 1000,
                   "Δ furo (R$ bi)": (-min(0.0, cum_t[i_t]) + min(0.0, cum_tb.min())) / 1000,
                   "Ano do furo máximo": int(agg.ano.iloc[i_t]) if cum_t[i_t] < 0 else None,
                   "Payback (ano civil)": int(agg.ano.iloc[pos_t[0]]) if len(pos_t) else None,
                   "IR/CSLL no prazo (R$ bi)": (fx.ir_v * fx.peso).sum() / 1000,
                   # TIR do conjunto: fluxos somados na base da tela (real no ano-base escolhido ou nominal)
                   "_tir_cen": irr(agg.fcff.to_numpy()) * 100, "_tir_base": irr(agg.fcff_b.to_numpy()) * 100})
    tf = pd.DataFrame(linhas)
    tirs = tf[["Projeto", "_tir_ed", "_tir_base", "_tir_cen", "_tir_nom"]].copy()
    tf = tf.drop(columns=[c for c in tf.columns if c.startswith("_")])
    if not cenario:
        tf = tf.drop(columns=["Furo do estudo (R$ bi)", "Δ furo (R$ bi)"])
    st.dataframe(tf, hide_index=True, width="stretch",
                 column_config={c: st.column_config.NumberColumn(format="%.2f") for c in tf.columns
                                if c.endswith("(R$ bi)") or c.endswith("(%)")})
    st.caption(("Cenário: deságio sobre a tarifa do estudo (o edital usa a tarifa-teto; o lance reduz a receita "
                "tarifária em todo o prazo, sem reequilíbrio) e sobrecusto sobre todo o capex, com a D&A acompanhando. "
                "O IR é recalculado. " if cenario else "")
               + "Cálculo próprio a partir do MEF: FCFF = EBITDA − IR/CSLL desalavancado − capex (capital de giro "
               "desprezado). IR/CSLL calculado em termos nominais sobre EBIT = EBITDA − D&A, com compensação de prejuízo "
               f"fiscal limitada a {trava:.0%} do lucro do ano, e depois levado para a base escolhida. Furo de caixa = "
               "menor valor do FCFF acumulado (sem desconto) — o quanto de capital próprio + dívida o projeto precisa "
               "antes de se pagar; payback = ano em que o acumulado volta a ficar positivo. No total, os furos se "
               "compensam entre projetos (soma dos fluxos, não dos furos). A TIR de cada projeto está na tabela "
               "a seguir. 'IR do MEF' = tributos do fluxo do "
               "projeto no modelo 'Lotes Rodoviários', quando existe.")

    # ---- TIR do projeto: edital x após deságio e sobrecusto
    st.subheader("TIR do projeto: edital/estudo × após deságio e sobrecusto")
    tirs["Δ cenário (p.p.)"] = tirs._tir_cen - tirs._tir_base
    tirs["TIR do edital ajustada pelo cenário (%)"] = tirs._tir_ed + tirs["Δ cenário (p.p.)"]
    tt = tirs.rename(columns={"_tir_ed": "TIR edital/estudo (%)", "_tir_base": "TIR real própria, sem cenário (%)",
                              "_tir_cen": "TIR real própria, com cenário (%)", "_tir_nom": "TIR nominal, com cenário (%)"})
    tt = tt[["Projeto", "TIR edital/estudo (%)", "TIR real própria, sem cenário (%)", "TIR real própria, com cenário (%)",
             "Δ cenário (p.p.)", "TIR do edital ajustada pelo cenário (%)", "TIR nominal, com cenário (%)"]]
    st.dataframe(tt, hide_index=True, width="stretch",
                 column_config={c: st.column_config.NumberColumn(format="%.2f") for c in tt.columns if c != "Projeto"})
    gt = tt[tt.Projeto != tt.Projeto.iloc[-1]].melt(
        id_vars="Projeto", value_vars=["TIR edital/estudo (%)", "TIR do edital ajustada pelo cenário (%)"],
        var_name="serie", value_name="TIR (%)")
    gt["serie"] = gt["serie"].map({"TIR edital/estudo (%)": "Edital/estudo",
                                   "TIR do edital ajustada pelo cenário (%)": "Após deságio e sobrecusto"})
    fig_t = px.bar(gt, x="Projeto", y="TIR (%)", color="serie", barmode="group", text_auto=".1f",
                   labels={"serie": ""},
                   color_discrete_map={"Edital/estudo": "#7FB3D5", "Após deságio e sobrecusto": "#E4007C"})
    fig_t.update_layout(title=f"TIR real do projeto — deságio {des:.1%}, sobrecusto de capex {sob:.1%}".replace(".", ","),
                        height=420, legend=dict(orientation="h", y=-0.3), xaxis_title="")
    st.plotly_chart(fig_t, width="stretch")
    st.caption("TIR edital/estudo: a publicada pela ANTT (real, desalavancada, na tarifa-teto). TIR própria: TIR do FCFF "
               "calculado aqui (cálculo próprio) a preços da data-base do estudo, sem e com o cenário de deságio e "
               "sobrecusto. Como o FCFF próprio não reproduz exatamente o modelo da ANTT (capital de giro, verbas, regime "
               "de IR), a 'TIR do edital ajustada' aplica à TIR publicada a variação (p.p.) que o cenário provoca no "
               "cálculo próprio — conclusão própria, não número oficial. Linha TOTAL: TIR dos fluxos somados na base "
               "da tela (" + ("real a preços de " + rot_mes(per_base) if termos == "Real" else "nominal") + ").")

    # ---- ciclo de investimento: do ano 1 até o ano do furo máximo de cada projeto
    st.subheader("Ciclo de investimento (até o ano do furo máximo) — cálculo próprio")
    fim_ciclo = {}
    for pid, g in fluxo.sort_values("ano").groupby("id_pipeline"):
        cum = g.fcff_v.cumsum().to_numpy()
        fim_ciclo[pid] = int(g.ano.iloc[int(np.argmin(cum))])
    ciclo = fluxo[fluxo.ano <= fluxo.id_pipeline.map(fim_ciclo)].assign(capex_p=lambda x: x.capex_s_v * x.peso)
    opc_ciclo = ["Conjunto filtrado (soma dos projetos com MEF)"] + sorted(ciclo.lote.unique())
    _sanear(st, "pf_ciclo", opc_ciclo)
    escolha = st.selectbox("Ciclo de investimento de", opc_ciclo, key="pf_ciclo")
    cc = ciclo if escolha == opc_ciclo[0] else ciclo[ciclo.lote == escolha]
    cap_ano = cc.groupby(["ano", "lote"], as_index=False).capex_p.sum()
    tot_ano = cc.groupby("ano").capex_p.sum().sort_index()
    pct = tot_ano.cumsum() / tot_ano.sum() * 100 if tot_ano.sum() else tot_ano * 0
    fig3 = make_subplots(specs=[[{"secondary_y": True}]])
    for lote, gl in cap_ano.groupby("lote"):
        fig3.add_trace(go.Bar(x=gl.ano, y=gl.capex_p, name=lote), secondary_y=False)
    fig3.add_trace(go.Scatter(x=pct.index, y=pct.values, name="Capex acumulado no ciclo (%)", mode="lines+markers+text",
                              text=[f"{v:.0f}%" for v in pct.values], textposition="top center",
                              line=dict(width=3, color="#E4007C")), secondary_y=True)
    fig3.update_layout(barmode="stack", height=440, legend=dict(orientation="h", y=-0.2),
                       title=f"Capex por ano no ciclo de investimento — {un} (barras) e % acumulado (linha)")
    fig3.update_yaxes(title_text=un, secondary_y=False)
    fig3.update_yaxes(title_text="% do capex do ciclo", range=[0, 110], autorange=False, tickmode="array",
                      tickvals=[0, 25, 50, 75, 100], ticktext=["0%", "25%", "50%", "75%", "100%"], showgrid=False,
                      rangemode="tozero", secondary_y=True)
    st.plotly_chart(fig3, width="stretch")
    cap_total = (fluxo.capex_s_v * fluxo.peso)[fluxo.id_pipeline.isin(cc.id_pipeline.unique())].sum()
    resumo_ciclo = ", ".join(f"{fluxo.loc[fluxo.id_pipeline == i, 'lote'].iloc[0]}: {int(fluxo.loc[fluxo.id_pipeline == i, 'ano'].min())}–{a}"
                             for i, a in fim_ciclo.items() if i in set(cc.id_pipeline))
    st.caption(
               f"Capex do ciclo: R$ {tot_ano.sum() / 1000:.2f} bi ".replace(".", ",")
               + ("(a preços de " + rot_mes(per_base) + "), " if termos == "Real" else "(nominais), ")
               + 
               f"{(tot_ano.sum() / cap_total * 100 if cap_total else 0):.0f}% do capex total do prazo desses projetos. "
               f"Ciclo de cada projeto = do ano 1 ao ano do furo máximo de caixa (ano em que o FCFF acumulado é mínimo — "
               f"normalmente o último ano do ciclo de investimentos): {resumo_ciclo}. Calendário pela premissa de ano 1; "
               "no conjunto, os ciclos de projetos diferentes se sobrepõem no tempo.")

    # ---- consolidado por região
    st.subheader("Consolidado por região")
    base_r = t[["id_pipeline", "peso", "capex_x", "opex_x", "receita_x", "ebitda_mef", "ir_mef", "fcff_mef"]].copy()
    vals = ["capex_x", "opex_x", "receita_x", "ebitda_mef", "ir_mef", "fcff_mef"]
    for c in vals:
        base_r[c] = base_r[c] / base_r.peso
    rr = w.groupby(["id_pipeline", "regiao"], as_index=False).peso.sum().merge(base_r.drop(columns="peso"), on="id_pipeline")
    for c in vals:
        rr[c] = rr[c] * rr.peso
    rr = rr.groupby("regiao").agg(projetos=("id_pipeline", "nunique"), capex=("capex_x", "sum"), opex=("opex_x", "sum"),
                                  receita=("receita_x", lambda x: x.sum(min_count=1)),
                                  ebitda=("ebitda_mef", lambda x: x.sum(min_count=1)),
                                  ir=("ir_mef", lambda x: x.sum(min_count=1)),
                                  fcff=("fcff_mef", lambda x: x.sum(min_count=1))).reset_index()
    rr.columns = ["Região", "Projetos", "Capex (R$ bi)", "Opex (R$ bi)", "Receita bruta (R$ bi)", "EBITDA MEF (R$ bi)",
                  "IR desalav. (R$ bi)", "FCFF (R$ bi)"]
    st.dataframe(rr, hide_index=True, width="stretch",
                 column_config={c: st.column_config.NumberColumn(format="%.2f") for c in rr.columns[2:]})
    st.caption(f"{nota_base}. Capex/opex/receita: MEF quando há, senão o número publicado; EBITDA, IR e FCFF só de "
               "projetos com MEF. Rateio por região pela extensão do traçado em cada UF (cálculo próprio).")
    wide = fluxo[["lote", "ano_concessao", "ano", "capex_v", "opex_v", "receita_v", "ebitda_v", "da_v", "ebit_v", "ir_v",
                  "fcff_v", "veq_milhoes"]].rename(columns=lambda c: c[:-2] if c.endswith("_v") else c)
    st.download_button("Baixar (Excel)", excel_bytes({"resumo": show[cols], "fluxo_anual": wide, "fcff_furo": tf,
                                                      "por_regiao": rr}), "pipeline_financeiro.xlsx", key="pf_dl")
