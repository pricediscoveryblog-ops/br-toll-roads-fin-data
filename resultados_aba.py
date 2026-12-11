"""resultados_aba.py — aba "Resultados dos leilões" do BR Toll Roads Fin Data.

Lê geo/resultados_leiloes.csv e geo/resultados_propostas.csv (gerados por scripts/coletar_resultados.py, workflow
resultados.yml) e aplica por cima a curadoria (geo/resultados_curadoria.csv e geo/resultados_propostas_curadoria.csv).
Lote com situação "realizado..." sai do pipeline (mapa, tabela do pipeline e aba Pipeline — financeiro): ver
`ids_leiloados`, usado pelo app ao ler geo/pipeline_leiloes.csv.
"""
from __future__ import annotations

from pathlib import Path

import re
import unicodedata

import pandas as pd
import plotly.graph_objects as go

GEO = Path(__file__).resolve().parent / "geo"
ARQS = ["resultados_leiloes.csv", "resultados_propostas.csv", "resultados_curadoria.csv",
        "resultados_propostas_curadoria.csv", "pipeline_leiloes.csv", "leiloes_historico.csv"]
CAMPOS_LOTE = ["orgao", "tipo", "lote", "rodovias", "ufs", "extensao_km", "data_leilao", "id_concessao", "data_precisao"]
MESES_RECENTE = 24   # leilão mais antigo que isso sem SPE no cadastro não vira SPE provisória (contrato antigo/encerrado)
# agência reguladora atual de cada poder concedente (o órgão que licitou pode ser antigo: DNER, DER-SP, DER-PR, DAER-RS...)
AGENCIAS = [("antt", "ANTT"), ("dner", "ANTT"), ("artesp", "ARTESP"), ("spi", "ARTESP"), ("der-sp", "ARTESP"),
            ("artemig", "Artemig"), ("der-mg", "Artemig"), ("minas", "Artemig"), ("agems", "AGEMS"), ("agergs", "AGERGS"),
            ("daer", "AGERGS"), ("agepar", "AGEPAR"), ("der-pr", "AGEPAR"), ("arsp", "ARSP"), ("agetransp", "AGETRANSP"),
            ("der-rj", "AGETRANSP"), ("agerba", "AGERBA"), ("arpe", "ARPE"),
            ("ager-mt", "AGER-MT"), ("sinfra", "AGER-MT"), ("arsepi", "ARSEPI"), ("piaui", "ARSEPI")]
COR_AGENCIA = {"ANTT": "#1f77b4", "ARTESP": "#ff7f0e", "Artemig": "#2ca02c", "AGEMS": "#9467bd", "AGERGS": "#8c564b",
               "AGEPAR": "#e377c2", "ARSP": "#17becf", "AGETRANSP": "#bcbd22", "AGERBA": "#d62728", "ARPE": "#393b79", "AGER-MT": "#637939",
               "ARSEPI": "#843c39"}
GENERICOS = {"consorcio", "grupo", "fundo", "fip", "companhia", "concessionaria", "de", "do", "da", "dos", "das", "e", "s", "a", "sa"}
GENERICOS_2 = {"concessoes", "participacoes", "infraestrutura", "investimentos", "holding", "ltda", "com", "rodovias"}
FLAG_LEILAO = "leilão — aguardando homologação"
# apelidos de grupos (nome do proponente -> grupo do cadastro); o resto casa pelo nome do grupo dentro do nome do vencedor
# (casam no início de palavra do nome do vencedor, sem acento e em minúscula)
APELIDOS = [("ccr", "Motiva"), ("motiva", "Motiva"), ("reune", "Pátria"), ("patria", "Pátria"),
            ("infraestrutura brasil holding", "Pátria"), ("infraestrutura holding", "Pátria"), ("infra br v", "Pátria"),
            ("consorcio infraestrutura pr", "EPR"), ("consorcio infraestrutura mg", "EPR"), ("infraestrutura pr", "EPR"),
            ("infraestrutura mg", "EPR"), ("epr", "EPR"), ("4um", "Nova Rodovias"), ("4 um", "Nova Rodovias"),
            ("way concess", "Grupo Way"), ("rotas do brasil", "Grupo Way"), ("ecorodovias", "Ecorodovias"),
            ("ecovias", "Ecorodovias"), ("vinci", "Vinci Highways"), ("conasa", "Conasa/Zeta (consórcio)"),
            ("arteris", "Arteris"), ("azevedo", "Azevedo & Travassos")]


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
    # leiloes_historico.csv manda nos lotes históricos: linha histórica que saiu dele (curadoria retirou por falta de
    # fonte) não aparece, e data/lote/órgão vêm dele, não da cópia antiga que o coletor guardou
    if "id_pipeline" in lotes and len(res) and "origem" in res:
        hist = lotes[lotes.origem.eq("histórico")].set_index("id_pipeline")
        res = res[~(res.origem.eq("histórico") & ~res.id_pipeline.isin(hist.index))].copy()
        mh = res.origem.eq("histórico")
        for c in CAMPOS_LOTE:
            if c in hist:
                if c not in res:
                    res[c] = ""
                res.loc[mh, c] = res.loc[mh, "id_pipeline"].map(hist[c]).fillna(res.loc[mh, c])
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
                res.loc[m, col] = "" if v.strip() == "-" else v   # "-" na curadoria apaga o valor automático
            res.loc[m, "curadoria"] = "sim"
    res = res.fillna("")
    # dados do cadastro do lote que o coletor não grava (ex.: contrato vigente de uma otimização)
    if "id_pipeline" in lotes and len(res):
        lk = lotes.set_index("id_pipeline")
        for c in ("id_concessao", "tipo", "orgao", "data_precisao"):
            if c in lk:
                if c not in res:
                    res[c] = ""
                vaz = res[c].eq("")
                res.loc[vaz, c] = res.loc[vaz, "id_pipeline"].map(lk[c]).fillna("")
    if not pcur.empty and "id_pipeline" in pcur:
        prop = pd.concat([prop[~prop.id_pipeline.isin(set(pcur.id_pipeline))] if not prop.empty else prop, pcur],
                         ignore_index=True)
    # vencedor corrigido na curadoria (ex.: 1º colocado inabilitado, contrato com o 2º): refaz a marca nas propostas
    if not prop.empty and not cur.empty and "vencedor" in cur:
        for r in cur[cur.vencedor.str.strip().ne("")].itertuples():
            mp = prop.id_pipeline == r.id_pipeline
            if mp.any():
                prop.loc[mp, "vencedor"] = prop.loc[mp, "proponente"].map(lambda n: "sim" if _mesmo_nome(r.vencedor, n) else "")
    # 2º colocado só existe com mais de uma proposta e se não for o próprio vencedor (nomes da ata e da B3 diferem)
    if "segundo_colocado" in res:
        _n = pd.to_numeric(res.get("n_proponentes", ""), errors="coerce")
        _mesmo = [bool(s2) and bool(v) and (_sa(s2).split()[:2] == _sa(v).split()[:2]) for s2, v in
                  zip(res.segundo_colocado, res.vencedor)]
        _zera = (_n == 1) | pd.Series(_mesmo, index=res.index)
        res.loc[_zera, ["segundo_colocado", "oferta_segundo"]] = ""
    if "estrutura_oferta" not in res:
        res["estrutura_oferta"] = ""
    _vz = res.estrutura_oferta.eq("")
    res.loc[_vz, "estrutura_oferta"] = [estrutura_oferta(c, u) for c, u in
                                        zip(res.loc[_vz].get("criterio", ""), res.loc[_vz].get("unidade", ""))] if _vz.any() else []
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


def agencia_do_orgao(orgao: str) -> str:
    """Agência reguladora atual do poder concedente (DNER -> ANTT, DER-SP -> ARTESP, DER-PR -> AGEPAR, DAER-RS -> AGERGS...)."""
    o = _sa(orgao)
    for k, v in AGENCIAS:
        if re.search(r"(?:^|[^a-z])" + re.escape(k) + r"(?:$|[^a-z])", o):
            return v
    return str(orgao).split(" ")[0] or "?"


def _chave(nome) -> list:
    """Palavras significativas do nome (sem 'Consórcio', 'Grupo', 'S.A.'...), para casar vencedor e proponente."""
    return [w for w in re.findall(r"[a-z0-9]+", _sa(nome)) if w not in GENERICOS]


def _mesmo_nome(a, b) -> bool:
    """Mesma 1ª palavra significativa e, quando os dois têm, a mesma 2ª ('Rodovia da Vitória' x 'Rodovia Capixaba')."""
    ka, kb = _chave(a), _chave(b)
    if not ka or not kb or ka[0] != kb[0]:
        return False
    return len(ka) < 2 or len(kb) < 2 or ka[1] == kb[1] or ka[1] in GENERICOS_2 or kb[1] in GENERICOS_2


def data_txt(d, precisao: str) -> str:
    """Data do leilão na precisão conhecida (dia, mês ou só o ano)."""
    if pd.isna(d):
        return ""
    return f"{d:%Y}" if precisao == "ano" else f"{d:%m/%Y}" if precisao == "mes" else f"{d:%d/%m/%Y}"


def _sa(s) -> str:
    return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()


def estrutura_oferta(criterio: str, unidade: str = "") -> str:
    """Comentário padronizado de como a oferta foi estruturada, a partir do critério e da unidade da oferta."""
    c, u = _sa(criterio), _sa(unidade)
    if "ppp" in c or "contraprest" in c or "aporte" in c or "ppp" in u:
        return "PPP: desconto sobre a contraprestação/aporte pago pelo poder concedente (tarifa fixada no edital)"
    tar = any(k in c for k in ("menor tarifa", "desconto na tarifa", "desconto na tarifa basica"))
    out = "outorga" in c or "onus" in c
    if tar and re.search(r"\bate\b", c) and out:
        return "Combinação: deságio na tarifa até o limite do edital e, a partir dele, lance de outorga"
    if tar and "outorga fixada" in c:
        return "Deságio na tarifa de pedágio, com outorga fixa definida no edital"
    if tar and "outorga de" in c:
        return "Deságio na tarifa de pedágio, com pagamento de outorga fixa definida no edital"
    if tar and out:
        return "Combinação: deságio na tarifa e lance de outorga"
    if tar and "investimento" in c:
        return "Deságio na tarifa de pedágio, com curva de investimento definida no edital"
    if tar:
        return "Deságio na tarifa de pedágio"
    if out:
        return "Lance de outorga (tarifa fixada no edital)"
    if "%" in u and "desconto" in u:
        return "Deságio na tarifa de pedágio"
    return "Não informado na fonte"



def grupo_do_vencedor(vencedor: str, grupos) -> str:
    """Grupo controlador do vencedor (cálculo próprio): apelidos conhecidos, depois o nome de um grupo do cadastro
    contido no nome do vencedor; sem correspondência, o próprio vencedor vira o grupo."""
    v = _sa(vencedor)
    gs = [g for g in grupos if g and not str(g).startswith("(")]
    for ap, g in APELIDOS:
        if re.search(r"(?:^|[^a-z0-9])" + re.escape(ap), v):
            return next((x for x in gs if _sa(x) == _sa(g)), g)
    tok_v = set(re.findall(r"[a-z0-9]+", v))
    for g in gs:
        tok = [t for t in re.findall(r"[a-z0-9]+", _sa(g)) if len(t) >= 2 and t not in {
            "grupo", "consorcio", "infra", "do", "da", "de", "dos", "das", "rota", "rodovia", "rodovias", "via", "nova",
            "concessoes", "participacoes", "brasil", "highways"}]
        if tok and tok[0] in tok_v:
            return g
    return re.sub(r"\s+(S\.?\s?A\.?|Ltda\.?)$", "", str(vencedor).strip(), flags=re.I) or "(não identificado)"


def grupo_controlador(vencedor: str, grupo_cur: str, id_concessao: str, grupos, grupo_por_id=None) -> str:
    """Grupo controlador do vencedor: curadoria (coluna grupo) > grupo no cadastro do contrato ligado ao lote
    (id_concessao; para otimização o app já troca para o grupo do vencedor) > apelidos/nome do vencedor."""
    if grupo_cur:
        return grupo_cur
    g = (grupo_por_id or {}).get(str(id_concessao or ""), "")
    if g and not str(g).startswith("("):
        return g
    return grupo_do_vencedor(vencedor, grupos) if vencedor else ""


def _registrado(cad: pd.DataFrame, r) -> str:
    """Id do cadastro que já representa o lote leiloado (link explícito ou nome do lote/id citado no cadastro)."""
    idc = str(r.get("id_concessao", "") or "")
    if idc and idc in set(cad.id):
        return idc
    alvo = [_sa(r.get("id_pipeline", ""))]
    lote = re.sub(r"\(.*?\)", "", _sa(r.get("lote", ""))).strip()
    if len(lote) >= 6:
        alvo.append(lote)
    for c in cad.itertuples():
        txt = _sa(" ".join(str(getattr(c, k, "")) for k in ("nome", "lote_obs", "nomes_fonte", "obs")))
        if any(a and a in txt for a in alvo):
            return c.id
    return ""


def aplicar_no_cadastro(cad: pd.DataFrame, regiao_por_uf: dict) -> tuple[pd.DataFrame, dict, dict]:
    """Leilão realizado entra no cadastro do app até a SPE ser cadastrada de fato:
    - nova concessão: SPE provisória (id L-...) no grupo do vencedor, com aviso de homologação pendente;
    - otimização: o contrato vigente (id_concessao do lote) passa para o grupo do vencedor, com o mesmo aviso, enquanto
      o cadastro ainda mostrar o grupo anterior.
    Devolve (cadastro, avisos por id, id_pipeline -> id da SPE provisória)."""
    try:
        res, _ = carregar()
    except Exception:  # noqa: BLE001
        return cad, {}, {}
    if res.empty or cad.empty:
        return cad, {}, {}
    cad = cad.copy()
    grupos = sorted(set(cad.grupo))
    avisos, mapa, novas = {}, {}, []
    real = res[res.situacao_leilao.eq("realizado") & res.vencedor.ne("")]
    for r in real.to_dict("records"):
        grp = r.get("grupo") or grupo_do_vencedor(r["vencedor"], grupos)
        dt = pd.to_datetime(r.get("data_leilao"), errors="coerce")
        quando = f"{dt:%d/%m/%Y}" if pd.notna(dt) else "data não informada"
        oferta = fmt_oferta(pd.to_numeric(r.get("oferta_vencedora"), errors="coerce"), r.get("unidade", ""))
        base = (f"Inclusão automática pelo resultado do leilão de {quando}: vencedor {r['vencedor']}"
                + (f" ({oferta})" if oferta else "") + f", grupo {grp} (cálculo próprio). Aguardando homologação da "
                "ANTT e assinatura do contrato" if str(r.get("orgao", "")).startswith("ANTT") else
                f"Inclusão automática pelo resultado do leilão de {quando}: vencedor {r['vencedor']}"
                + (f" ({oferta})" if oferta else "") + f", grupo {grp} (cálculo próprio). Aguardando homologação e "
                "assinatura do contrato")
        recente = pd.notna(dt) and dt >= pd.Timestamp.today() - pd.DateOffset(months=12)
        antigo = not (pd.notna(dt) and dt >= pd.Timestamp.today() - pd.DateOffset(months=MESES_RECENTE))
        if not recente:   # leilão antigo: a SPE já deveria estar no cadastro; o aviso não fala em homologação
            base = (f"Leilão de {quando}: vencedor {r['vencedor']}" + (f" ({oferta})" if oferta else "")
                    + f", grupo {grp} (cálculo próprio). Inclusão automática: a SPE ainda não está no cadastro do app")
        if r.get("tipo") == "otimizacao":
            idc = str(r.get("id_concessao", "") or "")
            if idc in set(cad.id):
                m = cad.id == idc
                anterior = cad.loc[m, "grupo"].iloc[0]
                if _sa(anterior) != _sa(grp):
                    cad.loc[m, "grupo"] = grp
                    cad.loc[m, "grupo_fonte"] = FLAG_LEILAO
                    avisos[idc] = base + f" da transferência; o cadastro ainda indica o grupo {anterior}."
            continue
        if _registrado(cad, r) or antigo:   # antigo sem cadastro: contrato encerrado/caduco, fica só no histórico
            continue
        i = "L-" + re.sub(r"^[A-Z]-", "", r["id_pipeline"])
        ufs = str(r.get("ufs", "") or "")
        uf1 = ufs.split("/")[0] if ufs else ""
        aviso = base + "; sem dados operacionais e financeiros até a SPE ser cadastrada."
        if not recente:
            aviso = base + " (sem dados operacionais e financeiros até ser cadastrada)."
        novas.append({"id": i, "nome": str(r.get("lote", "")).upper(), "ente": "Federal" if str(r.get("orgao", "")).startswith("ANTT") else "Estadual",
                      "agencia": agencia_do_orgao(r.get("orgao", "")),
                      "uf_principal": uf1, "ufs": ufs, "km_cadastro": str(r.get("extensao_km", "") or ""),
                      "rodovias": str(r.get("rodovias", "") or ""), "modalidade": "Concessão comum", "grupo": grp,
                      "grupo_fonte": FLAG_LEILAO, "lote_obs": f"Leilão {quando} ({r['id_pipeline']})",
                      "nomes_fonte": "", "obs": "", "cnpj": "", "lat": "", "lon": "",
                      "regiao": regiao_por_uf.get(uf1, "")})
        avisos[i] = aviso
        mapa[r["id_pipeline"]] = i
    if novas:
        cad = pd.concat([cad, pd.DataFrame(novas).reindex(columns=cad.columns, fill_value="")], ignore_index=True)
    return cad, avisos, mapa


def tracado_leilao(pipe_tr: pd.DataFrame, mapa: dict) -> pd.DataFrame:
    """Traçado do lote no pipeline (geo/pipeline.geojson) reaproveitado para a SPE provisória."""
    if pipe_tr is None or pipe_tr.empty or not mapa:
        return pd.DataFrame()
    t = pipe_tr[pipe_tr.id_pipeline.isin(mapa)].copy()
    if t.empty:
        return t
    t["id_concessao"] = t.id_pipeline.map(mapa)
    t["trecho"] = t.trecho + " — traçado do lote no pipeline (preliminar)"
    t["fonte"] = "pipeline de leilões"
    return t.drop(columns=["id_pipeline"])


def proponentes_txt(prop: pd.DataFrame, i: str, unidade: str) -> str:
    """'EPR 22,53% (vencedor) · Motiva 12,10% · Arteris 0,01%' — oferta final de cada um (viva-voz quando houve)."""
    if prop.empty:
        return ""
    p = prop[prop.id_pipeline == i]
    if p.empty:
        return ""
    fin = {}
    for r in p.sort_values("etapa").itertuples():   # "proposta escrita" < "viva-voz ..." -> viva-voz sobrescreve
        fin[r.proponente] = (r.oferta_n, r.vencedor == "sim" or fin.get(r.proponente, (0, False))[1])
    itens = sorted(fin.items(), key=lambda kv: -(kv[1][0] if pd.notna(kv[1][0]) else -1e18))
    return " · ".join(f"{n} {fmt_oferta(v, unidade)}" + (" (vencedor)" if w else "") for n, (v, w) in itens)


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


REGIAO_UF = {"AC": "Norte", "AM": "Norte", "AP": "Norte", "PA": "Norte", "RO": "Norte", "RR": "Norte", "TO": "Norte",
             "AL": "Nordeste", "BA": "Nordeste", "CE": "Nordeste", "MA": "Nordeste", "PB": "Nordeste", "PE": "Nordeste",
             "PI": "Nordeste", "RN": "Nordeste", "SE": "Nordeste", "DF": "Centro-Oeste", "GO": "Centro-Oeste",
             "MS": "Centro-Oeste", "MT": "Centro-Oeste", "ES": "Sudeste", "MG": "Sudeste", "RJ": "Sudeste",
             "SP": "Sudeste", "PR": "Sul", "RS": "Sul", "SC": "Sul"}
AGRUP = {"Lote": None, "Ano do leilão": "ano", "Década": "decada", "Região": "regiao", "UF": "uf", "Tipo de leilão": "tipo_rot",
         "Agência": "agencia", "Nº de proponentes": "faixa_n", "Grupo do vencedor": "grupo_v"}


def _base_analise(f: pd.DataFrame, prop: pd.DataFrame, grupos=(), grupo_por_id=None) -> pd.DataFrame:
    """Uma linha por leilão realizado com nº de propostas, desconto vencedor, distância para o 2º e para a média dos
    demais (só leilões por desconto na tarifa, em p.p.) — cálculo próprio."""
    b = f[f.situacao_leilao.str.startswith("realizado")].copy()
    b["ano"] = b.data.dt.year.astype("Int64").astype(str)
    b["ano_n"] = b.data.dt.year
    b["decada"] = (b.ano_n // 10 * 10).astype("Int64").astype(str) + "s"
    b["rotulo"] = b.lote.str.slice(0, 42) + " (" + b.ano + ")"
    b["faixa_n"] = b.n_prop_n.map(lambda n: "" if pd.isna(n) else ("1 (proposta única)" if n == 1 else
                                                                    "2" if n == 2 else "3" if n == 3 else "4 ou mais"))
    gcur = b.get("grupo", pd.Series([""] * len(b), index=b.index))
    idc = b.get("id_concessao", pd.Series([""] * len(b), index=b.index))
    b["grupo_v"] = [grupo_controlador(v, g, i, grupos, grupo_por_id) for v, g, i in zip(b.vencedor, gcur, idc)]
    b["desc_tarifa"] = b.unidade.astype(str).eq("% de desconto")
    b["dist_2o"] = (b.oferta_vencedora_n - b.oferta_segundo_n).where(b.desc_tarifa)
    med = {}
    if not prop.empty:
        for i, g in prop.groupby("id_pipeline"):
            fin = {}
            for r in g.sort_values("etapa").itertuples():   # viva-voz (oferta final) substitui a proposta escrita
                fin[r.proponente] = (r.oferta_n, r.vencedor == "sim" or fin.get(r.proponente, (None, False))[1])
            outros = [v for v, w in fin.values() if not w and pd.notna(v)]
            if outros:
                med[i] = sum(outros) / len(outros)
    b["media_demais"] = b.id_pipeline.map(med)
    b["dist_media"] = (b.oferta_vencedora_n - b.media_demais).where(b.desc_tarifa)
    b["desc_vencedor"] = b.oferta_vencedora_n.where(b.desc_tarifa)
    return b


def _explode(b: pd.DataFrame, chave: str) -> pd.DataFrame:
    """Lote em mais de uma UF/região entra em cada uma delas (mesmo peso)."""
    if chave not in ("uf", "regiao"):
        return b.assign(**({chave: b[chave]} if chave in b else {}))
    e = b.assign(uf=b.ufs.astype(str).str.split("/")).explode("uf")
    e["uf"] = e.uf.str.strip()
    e = e[e.uf.isin(REGIAO_UF)]
    e["regiao"] = e.uf.map(REGIAO_UF)
    if chave == "regiao":
        e = e.drop_duplicates(["id_pipeline", "regiao"])
    return e


def _periodo(col, base: pd.DataFrame, key: str) -> tuple[int, int] | None:
    """Seletor de período (ano inicial e final do leilão) de um gráfico; devolve (ano_ini, ano_fim)."""
    anos = sorted(int(a) for a in base.ano_n.dropna().unique())
    if not anos:
        return None
    if len(anos) == 1:
        col.caption(f"Período: {anos[0]}")
        return anos[0], anos[0]
    ini, fim = col.select_slider("Período (ano do leilão)", options=anos, value=(anos[0], anos[-1]), key=key,
                                 help="Restringe o gráfico aos leilões realizados entre os dois anos (inclusive).")
    return ini, fim


def _no_periodo(base: pd.DataFrame, per) -> pd.DataFrame:
    if not per:
        return base
    return base[base.ano_n.between(per[0], per[1])]


def _analises(st, f: pd.DataFrame, prop: pd.DataFrame, grupos=(), grupo_por_id=None) -> None:
    b = _base_analise(f, prop, grupos, grupo_por_id)
    if b.empty:
        return
    st.subheader("Concorrência: número de propostas por leilão")
    c1, c2 = st.columns([3, 2])
    ag = c1.radio("Agrupar por", ["Lote", "Ano do leilão", "Década", "Região", "UF", "Tipo de leilão", "Agência"],
                  horizontal=True, key="rl_np_ag")
    bn = b[b.n_prop_n.notna()]
    per = _periodo(c2, bn, "rl_np_per")
    bn = _no_periodo(bn, per)
    if bn.empty:
        st.info("Sem leilões com número de propostas no período escolhido.")
    if bn.empty:
        pass
    elif ag == "Lote":
        # barras horizontais, uma linha por leilão (do mais antigo, no topo, ao mais recente): com todos os anos
        # selecionados a altura cresce com o nº de leilões em vez de espremer as barras na largura da tela
        d = bn.sort_values(["data", "rotulo"]).copy()
        rep = d.groupby("rotulo").cumcount()
        d["rot_y"] = [r if k == 0 else f"{r} [{k + 1}]" for r, k in zip(d.rotulo, rep)]   # rótulo repetido não funde barras
        fig = go.Figure(go.Bar(y=d.rot_y, x=d.n_prop_n, orientation="h", text=d.n_prop_n.astype(int),
                               textposition="outside", cliponaxis=False,
                               marker_color=d.agencia.map(COR_AGENCIA).fillna("#7f7f7f"),
                               customdata=d[["agencia", "vencedor"]].values,
                               hovertemplate="%{y}<br>%{customdata[0]}<br>Propostas: %{x}<br>Vencedor: %{customdata[1]}<extra></extra>"))
        fig.add_vline(x=bn.n_prop_n.mean(), line_dash="dot", annotation_text=f"média {bn.n_prop_n.mean():.1f}".replace(".", ","),
                      annotation_position="bottom right")
        fig.update_layout(height=max(430, 22 * len(d) + 90), margin=dict(t=40, b=10, r=30), xaxis_title="Nº de propostas",
                          xaxis_side="top", bargap=0.25)
        fig.update_yaxes(autorange="reversed", automargin=True, tickfont=dict(size=11))
    else:
        k = AGRUP[ag]
        e = _explode(bn, k)
        g = e.groupby(k).agg(media=("n_prop_n", "mean"), lotes=("id_pipeline", "nunique"),
                             unica=("n_prop_n", lambda x: (x == 1).mean())).reset_index().sort_values(k)
        fig = go.Figure(go.Bar(x=g[k], y=g.media, text=[f"{m:.1f} ({n})".replace(".", ",") for m, n in zip(g.media, g.lotes)],
                               textposition="outside", customdata=g[["lotes", "unica"]].values,
                               hovertemplate="%{x}<br>Média de propostas: %{y:.2f}<br>Leilões: %{customdata[0]}"
                                             "<br>Com proposta única: %{customdata[1]:.0%}<extra></extra>"))
        fig.update_layout(height=400, margin=dict(t=30, b=10), yaxis_title="Média de propostas por leilão")
    if not bn.empty:
        st.plotly_chart(fig, width="stretch")
    c2.caption("Rótulo das barras agrupadas: média de propostas (nº de leilões). Lote em mais de uma UF/região entra em "
               "cada uma. Leilões sem o número de propostas na fonte ficam fora — cálculo próprio.")

    st.subheader("Distância entre o vencedor e os concorrentes")
    m1, m2 = st.columns(2)
    med = m1.radio("Medida", ["Vencedor − 2º colocado", "Vencedor − média dos demais", "Desconto vencedor"],
                   horizontal=True, key="rl_dist_med",
                   help="Em pontos percentuais de desconto sobre a tarifa básica de pedágio. Ofertas finais (viva-voz "
                        "quando houve). Só leilões decididos por desconto na tarifa; outorga em R$ e PPPs ficam fora.")
    col = {"Vencedor − 2º colocado": "dist_2o", "Vencedor − média dos demais": "dist_media",
           "Desconto vencedor": "desc_vencedor"}[med]
    ag2 = m2.radio("Agrupar por", list(AGRUP), horizontal=True, key="rl_dist_ag")
    bd = b[b[col].notna()]
    per2 = _periodo(st.columns([3, 2])[0], bd, "rl_dist_per")
    bd = _no_periodo(bd, per2)
    if bd.empty:
        st.info("Sem leilões com essa medida no filtro atual / período escolhido.")
        return
    unid = "p.p." if col != "desc_vencedor" else "%"
    if ag2 == "Lote":
        # barras horizontais, do maior valor (no topo) ao menor: com todos os anos a altura cresce com o nº de leilões
        d = bd.sort_values([col, "rotulo"], ascending=[False, True]).copy()
        rep = d.groupby("rotulo").cumcount()
        d["rot_y"] = [r if k == 0 else f"{r} [{k + 1}]" for r, k in zip(d.rotulo, rep)]   # rótulo repetido não funde barras
        fig = go.Figure(go.Bar(y=d.rot_y, x=d[col], orientation="h", text=[f"{v:.2f}".replace(".", ",") for v in d[col]],
                               textposition="outside", cliponaxis=False,
                               marker_color=d.agencia.map(COR_AGENCIA).fillna("#7f7f7f"),
                               customdata=d[["vencedor", "n_prop_n", "agencia"]].values,
                               hovertemplate="%{y}<br>%{customdata[2]}<br>%{x:.2f} " + unid + "<br>Vencedor: %{customdata[0]}"
                                             "<br>Propostas: %{customdata[1]}<extra></extra>"))
        fig.add_vline(x=bd[col].mean(), line_dash="dot", annotation_text=f"média {bd[col].mean():.2f}".replace(".", ","),
                      annotation_position="bottom right")
        fig.update_layout(height=max(430, 22 * len(d) + 90), margin=dict(t=40, b=10, r=40), xaxis_title=f"{med} ({unid})",
                          xaxis_side="top", bargap=0.25)
        fig.update_yaxes(autorange="reversed", automargin=True, tickfont=dict(size=11))
        st.plotly_chart(fig, width="stretch")
    else:
        k = AGRUP[ag2]
        e = _explode(bd, k)
        e = e[e[k].astype(str).ne("")]
        ordem = sorted(e[k].astype(str).unique())
        fig = go.Figure()
        for gname in ordem:
            v = e[e[k].astype(str) == gname]
            fig.add_box(y=v[col], name=gname, boxpoints="all", jitter=0.4, pointpos=0, boxmean=True,
                        text=v.rotulo, hovertemplate="%{text}<br>%{y:.2f} " + unid + "<extra></extra>")
        fig.update_layout(height=430, margin=dict(t=30, b=10), yaxis_title=f"{med} ({unid})", showlegend=False)
        st.plotly_chart(fig, width="stretch")
        t = e.groupby(k)[col].agg(["mean", "median", "min", "max", "count"]).reset_index()
        t.columns = [ag2, "Média", "Mediana", "Mínimo", "Máximo", "Leilões"]
        st.dataframe(t, hide_index=True, width="stretch",
                     column_config={c: st.column_config.NumberColumn(format="%.2f") for c in ["Média", "Mediana", "Mínimo", "Máximo"]})
    st.caption("Distância = oferta final do vencedor − oferta final do 2º colocado (ou − média dos demais proponentes), em "
               "pontos percentuais de desconto: mede quanto o vencedor ofertou além do necessário para ganhar (\"dinheiro "
               "deixado na mesa\"). Leilões com proposta única não têm distância. Caixa: mediana e quartis; tracejado: "
               "média; cada ponto é um leilão. Lote em mais de uma UF/região entra em cada uma — cálculo próprio.")


def render(st, baixar_botao, grupos=(), grupo_por_id=None) -> None:
    res, prop = carregar()
    st.caption("Resultado dos leilões dos lotes do pipeline e, como histórico, dos leilões de concessões rodoviárias desde a 1ª "
               "etapa federal (1994-95): federais (DNER/ANTT) e estaduais de SP, MG, MS, RS, PR, MT, BA, ES, RJ e PE. A coluna "
               "Agência mostra o regulador atual do poder concedente (ex.: DNER -> ANTT, DER-PR -> AGEPAR, DAER-RS -> AGERGS, Sinfra-MT -> AGER-MT, Governo do PI -> ARSEPI). "
               "Nos leilões antigos a data pode ter só mês ou ano e várias ofertas não foram levantadas (ver Observação). Fontes: atas "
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
    res["agencia"] = res.orgao.map(agencia_do_orgao)
    res["tipo_rot"] = res.tipo.map({"nova": "Nova concessão", "otimizacao": "Otimização contratual"}).fillna(res.tipo)
    res["origem_rot"] = res.origem.map({"pipeline": "Pipeline", "histórico": "Histórico (fora do pipeline)"}).fillna("Pipeline")
    c1, c2, c3 = st.columns(3)
    ag = _pills(st, c1, "Agência", sorted(res.agencia.unique()), "rl_ag")
    tp = _pills(st, c2, "Tipo", sorted(res.tipo_rot.unique()), "rl_tp")
    og = _pills(st, c3, "Origem", sorted(res.origem_rot.unique(), reverse=True), "rl_og")
    f = res[res.agencia.isin(ag) & res.tipo_rot.isin(tp) & res.origem_rot.isin(og)].sort_values("data", ascending=False)
    real = f[f.situacao_leilao.str.startswith("realizado")]
    desc = real[real.unidade.astype(str).eq("% de desconto")]   # só desconto na tarifa (PPP fica fora)
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Leilões realizados", f"{len(real)}")
    m2.metric("Desconto vencedor médio", fmt_oferta(desc.oferta_vencedora_n.mean(), "%") if desc.oferta_vencedora_n.notna().any() else "—",
              help="Média simples do desconto vencedor sobre a tarifa básica de pedágio (leilões por desconto na tarifa; PPPs com desconto sobre contraprestação/aporte ficam fora) — cálculo próprio.")
    m3.metric("Proponentes por leilão", f"{real.n_prop_n.mean():.1f}".replace(".", ",") if real.n_prop_n.notna().any() else "—",
              help="Média simples do número de propostas escritas — cálculo próprio.")
    dif = (desc.oferta_vencedora_n - desc.oferta_segundo_n).dropna()
    m4.metric("Vantagem sobre o 2º colocado", (f"{dif.mean():.2f}".replace(".", ",") + " p.p.") if len(dif) else "—",
              help="Diferença média, em pontos percentuais de desconto, entre a oferta vencedora e a melhor oferta "
                   "final do 2º colocado (viva-voz quando houve) — cálculo próprio.")

    pend = f[~(f.situacao_leilao.str.startswith("realizado") | f.situacao_leilao.eq("deserto"))]
    if len(pend):
        st.warning("Leilões com data já passada e resultado ainda não confirmado: " + "; ".join(
            f"{r.lote} ({r.data:%d/%m/%Y}): {r.situacao_leilao}" for r in pend.itertuples() if pd.notna(r.data))
            + ". Enquanto isso o lote continua no pipeline.")

    tab = pd.DataFrame({
        "Data": [data_txt(d, p) for d, p in zip(f.data, f.get("data_precisao", pd.Series([""] * len(f), index=f.index)))],
        "Agência": f.agencia, "Lote": f.lote, "Tipo": f.tipo_rot,
        "Rodovias": f.rodovias, "UF": f.ufs, "Situação": f.situacao_leilao, "Vencedor": f.vencedor,
        "Grupo do vencedor": [grupo_controlador(v, g, i, grupos, grupo_por_id) for v, g, i in
                              zip(f.vencedor, f.get("grupo", pd.Series([""] * len(f), index=f.index)),
                                  f.get("id_concessao", pd.Series([""] * len(f), index=f.index)))],
        "Critério": f.get("criterio", ""), "Estrutura da oferta": f.get("estrutura_oferta", ""),
        "Oferta vencedora": [fmt_oferta(v, u) for v, u in zip(f.oferta_vencedora_n, f.unidade)],
        "Aporte (R$ mi)": f.aporte_rs_n / 1e6, "Proponentes": f.n_prop_n,
        "2º colocado": f.get("segundo_colocado", ""),
        "Oferta do 2º": [fmt_oferta(v, u) for v, u in zip(f.oferta_segundo_n, f.unidade)],
        "Proponentes e ofertas": [proponentes_txt(prop, i, u) for i, u in zip(f.id_pipeline, f.unidade)],
        "Origem": f.origem_rot, "Curadoria": f.curadoria, "Verificado em": f.get("verificado_em", ""),
        "Observação": f.get("obs", ""), "Ata": f.get("fonte_ata", ""), "B3": f.get("fonte_b3", ""),
        "Fonte (curadoria)": f.get("fonte_curadoria", ""), "Projeto": f.get("url_projeto", "")})
    st.dataframe(tab, hide_index=True, width="stretch",
                 column_config={"Data": st.column_config.TextColumn("Data", pinned=True),
                                "Agência": st.column_config.TextColumn("Agência", pinned=True),
                                "Lote": st.column_config.TextColumn("Lote", pinned=True),
                                "Tipo": st.column_config.TextColumn("Tipo", pinned=True),
                                "Aporte (R$ mi)": st.column_config.NumberColumn(format="%.1f"),
                                "Proponentes": st.column_config.NumberColumn(format="%d"),
                                "Ata": st.column_config.LinkColumn("Ata", display_text="ata"),
                                "B3": st.column_config.LinkColumn("B3", display_text="notícia"),
                                "Fonte (curadoria)": st.column_config.LinkColumn("Fonte (curadoria)", display_text="fonte"),
                                "Projeto": st.column_config.LinkColumn("Projeto", display_text="abrir")})
    st.caption("Situação: realizado = ata ou notícia confirma vencedor; realizado (vencedor inabilitado) = a ata de "
               "julgamento inabilitou o 1º colocado, conferir quem assinou; realizado (contrato com o 2º colocado) = curadoria indicou que o contrato ficou com o 2º colocado; deserto = sem propostas (o lote continua no "
               "pipeline); aguardando ata = leilão recente sem ata nem notícia ainda; sem confirmação = mais de 10 dias "
               "sem ata nem notícia (provável adiamento/suspensão); possível adiamento = a página do projeto tem aviso "
               "de adiamento/suspensão. 'Curadoria = sim': campo corrigido ou preenchido à mão em "
               "geo/resultados_curadoria.csv (coluna 'grupo' corrige o grupo do vencedor). 'Proponentes e ofertas': oferta final de "
               "cada proponente (viva-voz quando houve lance, senão a proposta escrita), em ordem. 2º colocado, "
               "vantagem sobre ele e grupo do vencedor: cálculo próprio. Leilão realizado entra sozinho no mapa e no "
               "Operacional por SPE, no grupo do vencedor, com aviso de homologação pendente, até a SPE ser cadastrada.")

    _analises(st, f, prop, grupos, grupo_por_id)

    # ---- propostas de um leilão
    com_prop = [i for i in f.id_pipeline if not prop.empty and prop.id_pipeline.eq(i).any()]
    if com_prop:
        st.subheader("Propostas por leilão")
        nomes = {r.id_pipeline: f"{r.lote} — {data_txt(r.data, getattr(r, 'data_precisao', ''))}" if pd.notna(r.data) else r.lote
                 for r in f.itertuples()}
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
