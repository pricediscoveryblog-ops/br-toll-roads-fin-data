"""resultados_aba.py — aba "Resultados dos leilões" do BR Toll Roads Fin Data.

Lê geo/resultados_leiloes.csv e geo/resultados_propostas.csv (gerados por scripts/coletar_resultados.py, workflow
resultados.yml) e aplica por cima a curadoria (geo/resultados_curadoria.csv e geo/resultados_propostas_curadoria.csv).
Lote com situação "realizado..." sai do pipeline (mapa, tabela do pipeline e aba Pipeline — financeiro): ver
`ids_leiloados`, usado pelo app ao ler geo/pipeline_leiloes.csv.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import plotly.graph_objects as go

GEO = Path(__file__).resolve().parent / "geo"
ARQS = ["resultados_leiloes.csv", "resultados_propostas.csv", "resultados_curadoria.csv",
        "resultados_propostas_curadoria.csv", "pipeline_leiloes.csv", "leiloes_historico.csv"]
CAMPOS_LOTE = ["orgao", "tipo", "lote", "rodovias", "ufs", "extensao_km", "data_leilao"]


def versao() -> tuple:
    """Chave de cache: data/tamanho dos arquivos de resultado e de curadoria."""
    return tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in (GEO / a for a in ARQS) if p.exists())


def _csv(nome: str) -> pd.DataFrame:
    p = GEO / nome
    if not p.exists():
        return pd.DataFrame()
    try:
        return pd.read_csv(p, sep=";", dtype=str, keep_default_na=False)
    except Exception:  # noqa: BLE001
        return pd.DataFrame()


def carregar() -> tuple[pd.DataFrame, pd.DataFrame]:
    """(resultados por lote, propostas), com a curadoria aplicada."""
    res, prop = _csv("resultados_leiloes.csv"), _csv("resultados_propostas.csv")
    cur, pcur = _csv("resultados_curadoria.csv"), _csv("resultados_propostas_curadoria.csv")
    lotes = pd.concat([_csv("pipeline_leiloes.csv").assign(origem="pipeline"),
                       _csv("leiloes_historico.csv").assign(origem="histórico")], ignore_index=True)
    if "id_pipeline" in lotes:
        lotes = lotes.drop_duplicates("id_pipeline")
    if res.empty:
        res = pd.DataFrame(columns=["id_pipeline", "origem", *CAMPOS_LOTE, "situacao_leilao"])
    res = res.copy()
    res["curadoria"] = ""
    if not cur.empty:
        for r in cur.to_dict("records"):
            i = r.get("id_pipeline", "")
            if not i:
                continue
            if not res.id_pipeline.eq(i).any():
                base = {"id_pipeline": i}
                if "id_pipeline" in lotes and lotes.id_pipeline.eq(i).any():
                    lt = lotes[lotes.id_pipeline == i].iloc[0]
                    base.update({c: lt.get(c, "") for c in CAMPOS_LOTE + ["origem"]})
                    base["url_projeto"] = lt.get("url", "")
                res = pd.concat([res, pd.DataFrame([base])], ignore_index=True)
            m = res.id_pipeline == i
            for c, v in r.items():
                if c == "id_pipeline" or v == "":
                    continue
                col = "fonte_curadoria" if c == "fonte" else c
                if col not in res:
                    res[col] = ""
                res.loc[m, col] = v
            res.loc[m, "curadoria"] = "sim"
    res = res.fillna("")
    if not pcur.empty and "id_pipeline" in pcur:
        prop = pd.concat([prop[~prop.id_pipeline.isin(set(pcur.id_pipeline))] if not prop.empty else prop, pcur],
                         ignore_index=True)
    for c in ("oferta_vencedora", "aporte_rs", "oferta_segundo", "extensao_km"):
        if c in res:
            res[c + "_n"] = pd.to_numeric(res[c], errors="coerce")
    res["n_prop_n"] = pd.to_numeric(res.get("n_proponentes", ""), errors="coerce")
    res["data"] = pd.to_datetime(res.get("data_leilao", ""), errors="coerce")
    if not prop.empty:
        prop["oferta_n"] = pd.to_numeric(prop.oferta, errors="coerce")
    return res, prop


def ids_leiloados() -> set:
    """Lotes cujo leilão foi realizado (sai do pipeline). Deserto, adiado ou sem confirmação continuam no pipeline."""
    try:
        res, _ = carregar()
    except Exception:  # noqa: BLE001
        return set()
    if res.empty:
        return set()
    return set(res.loc[res.situacao_leilao.str.startswith("realizado"), "id_pipeline"])


def fmt_oferta(v, unidade: str) -> str:
    if pd.isna(v):
        return ""
    if str(unidade).startswith("%"):
        return f"{v:,.2f}%".replace(",", "X").replace(".", ",").replace("X", ".")
    if unidade == "R$":
        return ("R$ " + (f"{v / 1e9:,.3f} bi" if abs(v) >= 1e9 else f"{v / 1e6:,.1f} mi")
                ).replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _pills(st, col, rotulo, opcoes, key):
    if not opcoes:
        return []
    v = col.pills(rotulo, opcoes, selection_mode="multi", default=opcoes, key=key)
    return list(v or [])


def render(st, baixar_botao) -> None:
    res, prop = carregar()
    st.caption("Resultado dos leilões dos lotes do pipeline (e de leilões recentes usados como histórico). Fontes: atas "
               "da Comissão de Outorga / Comissão de Processo Competitivo nas páginas dos projetos na ANTT (proposta "
               "escrita de cada proponente, viva-voz, vencedor e aporte) e notícias de leilões da B3; para SP "
               "(SPI-SP/ARTESP), notícia da B3 ou curadoria. A verificação começa no dia seguinte à data prevista do "
               "leilão e se repete duas vezes por dia até a ata com as propostas ser lida. Leitura automática das atas "
               "por padrões de texto: o que não foi reconhecido aparece em branco, com aviso, e com o link da ata. "
               "Lote com leilão realizado sai do pipeline (mapa e aba Pipeline — financeiro); a SPE entra no mapa e "
               "no Operacional por SPE quando o contrato é assinado e ela é cadastrada.")
    if res.empty:
        st.info("Nenhum leilão do pipeline passou da data prevista ainda. O primeiro resultado aparece a partir do dia "
                "seguinte ao leilão.")
        return
    res = res.copy()
    res["agencia"] = res.orgao.map(lambda o: "ANTT" if str(o).startswith("ANTT") else "ARTESP")
    res["tipo_rot"] = res.tipo.map({"nova": "Nova concessão", "otimizacao": "Otimização contratual"}).fillna(res.tipo)
    res["origem_rot"] = res.origem.map({"pipeline": "Pipeline", "histórico": "Histórico (fora do pipeline)"}).fillna("Pipeline")
    c1, c2, c3 = st.columns(3)
    ag = _pills(st, c1, "Agência", sorted(res.agencia.unique()), "rl_ag")
    tp = _pills(st, c2, "Tipo", sorted(res.tipo_rot.unique()), "rl_tp")
    og = _pills(st, c3, "Origem", sorted(res.origem_rot.unique(), reverse=True), "rl_og")
    f = res[res.agencia.isin(ag) & res.tipo_rot.isin(tp) & res.origem_rot.isin(og)].sort_values("data", ascending=False)
    real = f[f.situacao_leilao.str.startswith("realizado")]
    desc = real[real.unidade.astype(str).str.startswith("% de desconto")]
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Leilões realizados", f"{len(real)}")
    m2.metric("Desconto vencedor médio", fmt_oferta(desc.oferta_vencedora_n.mean(), "%") if desc.oferta_vencedora_n.notna().any() else "—",
              help="Média simples do desconto vencedor sobre a tarifa básica de pedágio (leilões por desconto) — cálculo próprio.")
    m3.metric("Proponentes por leilão", f"{real.n_prop_n.mean():.1f}".replace(".", ",") if real.n_prop_n.notna().any() else "—",
              help="Média simples do número de propostas escritas — cálculo próprio.")
    dif = (desc.oferta_vencedora_n - desc.oferta_segundo_n).dropna()
    m4.metric("Vantagem sobre o 2º colocado", (f"{dif.mean():.2f}".replace(".", ",") + " p.p.") if len(dif) else "—",
              help="Diferença média, em pontos percentuais de desconto, entre a oferta vencedora e a melhor oferta "
                   "final do 2º colocado (viva-voz quando houve) — cálculo próprio.")

    pend = f[~f.situacao_leilao.isin(["realizado", "realizado (vencedor inabilitado)", "deserto"])]
    if len(pend):
        st.warning("Leilões com data já passada e resultado ainda não confirmado: " + "; ".join(
            f"{r.lote} ({r.data:%d/%m/%Y}): {r.situacao_leilao}" for r in pend.itertuples() if pd.notna(r.data))
            + ". Enquanto isso o lote continua no pipeline.")

    tab = pd.DataFrame({
        "Data": f.data.dt.strftime("%d/%m/%Y"), "Agência": f.agencia, "Lote": f.lote, "Tipo": f.tipo_rot,
        "Rodovias": f.rodovias, "UF": f.ufs, "Situação": f.situacao_leilao, "Vencedor": f.vencedor,
        "Critério": f.get("criterio", ""),
        "Oferta vencedora": [fmt_oferta(v, u) for v, u in zip(f.oferta_vencedora_n, f.unidade)],
        "Aporte (R$ mi)": f.aporte_rs_n / 1e6, "Proponentes": f.n_prop_n,
        "2º colocado": f.get("segundo_colocado", ""),
        "Oferta do 2º": [fmt_oferta(v, u) for v, u in zip(f.oferta_segundo_n, f.unidade)],
        "Origem": f.origem_rot, "Curadoria": f.curadoria, "Verificado em": f.get("verificado_em", ""),
        "Observação": f.get("obs", ""), "Ata": f.get("fonte_ata", ""), "B3": f.get("fonte_b3", ""),
        "Fonte (curadoria)": f.get("fonte_curadoria", ""), "Projeto": f.get("url_projeto", "")})
    st.dataframe(tab, hide_index=True, width="stretch",
                 column_config={"Aporte (R$ mi)": st.column_config.NumberColumn(format="%.1f"),
                                "Proponentes": st.column_config.NumberColumn(format="%d"),
                                "Ata": st.column_config.LinkColumn("Ata", display_text="ata"),
                                "B3": st.column_config.LinkColumn("B3", display_text="notícia"),
                                "Fonte (curadoria)": st.column_config.LinkColumn("Fonte (curadoria)", display_text="fonte"),
                                "Projeto": st.column_config.LinkColumn("Projeto", display_text="abrir")})
    st.caption("Situação: realizado = ata ou notícia confirma vencedor; realizado (vencedor inabilitado) = a ata de "
               "julgamento inabilitou o 1º colocado, conferir quem assinou; deserto = sem propostas (o lote continua no "
               "pipeline); aguardando ata = leilão recente sem ata nem notícia ainda; sem confirmação = mais de 10 dias "
               "sem ata nem notícia (provável adiamento/suspensão); possível adiamento = a página do projeto tem aviso "
               "de adiamento/suspensão. 'Curadoria = sim': campo corrigido ou preenchido à mão em "
               "geo/resultados_curadoria.csv. 2º colocado e vantagem sobre ele: cálculo próprio a partir das ofertas.")

    # ---- propostas de um leilão
    com_prop = [i for i in f.id_pipeline if not prop.empty and prop.id_pipeline.eq(i).any()]
    if com_prop:
        st.subheader("Propostas por leilão")
        nomes = {r.id_pipeline: f"{r.lote} — {r.data:%d/%m/%Y}" if pd.notna(r.data) else r.lote for r in f.itertuples()}
        sel = st.selectbox("Leilão", com_prop, format_func=lambda i: nomes.get(i, i), key="rl_sel")
        p = prop[prop.id_pipeline == sel].copy()
        un = (p.unidade.replace("", pd.NA).dropna().iloc[0] if p.unidade.ne("").any() else "")
        pv = p.pivot_table(index="proponente", columns="etapa", values="oferta_n", aggfunc="last")
        ordem = p.drop_duplicates("proponente").set_index("proponente").ordem
        pv["ordem"] = pd.to_numeric(ordem.reindex(pv.index), errors="coerce")
        pv["Vencedor"] = pv.index.map(lambda n: "✔" if p[(p.proponente == n) & p.vencedor.eq("sim")].shape[0] else "")
        pv = pv.sort_values("ordem").drop(columns="ordem").reset_index().rename(columns={"proponente": "Proponente"})
        etapas = [c for c in ("proposta escrita", "viva-voz (oferta final)") if c in pv]
        mostra = pv.rename(columns={"proposta escrita": "Proposta escrita", "viva-voz (oferta final)": "Viva-voz (oferta final)"})
        for c in ("Proposta escrita", "Viva-voz (oferta final)"):
            if c in mostra:
                mostra[c] = [fmt_oferta(v, un) for v in mostra[c]]
        st.dataframe(mostra, hide_index=True, width="stretch")
        fig = go.Figure()
        cores = {"proposta escrita": "#9ecae1", "viva-voz (oferta final)": "#08519c"}
        for e in etapas:
            fig.add_bar(x=pv.Proponente, y=pv[e], name=e.capitalize(), marker_color=cores[e],
                        text=[fmt_oferta(v, un) for v in pv[e]], textposition="outside")
        fig.update_layout(barmode="group", height=380, margin=dict(t=30, b=10),
                          yaxis_title=("Desconto sobre a tarifa básica (%)" if str(un).startswith("% de desconto")
                                       else un), legend=dict(orientation="h", y=1.12))
        st.plotly_chart(fig, width="stretch")
        st.caption(f"Unidade: {un or 'não identificada'}. Fonte: ata da sessão pública (link na tabela acima). "
                   "Oferta final do viva-voz lida da ata só para quem deu lance nessa etapa.")
    baixar_botao(tab.drop(columns=["Ata", "B3", "Fonte (curadoria)", "Projeto"]).assign(
        Ata=f.get("fonte_ata", ""), B3=f.get("fonte_b3", "")), "resultados_leiloes")
    if not prop.empty:
        st.download_button("Baixar propostas (CSV)", prop.drop(columns=["oferta_n"], errors="ignore").to_csv(
            index=False, sep=";").encode("utf-8-sig"), "propostas_leiloes.csv", key="rl_dl_prop")
