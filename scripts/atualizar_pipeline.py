"""Atualiza automaticamente o cadastro do pipeline (geo/pipeline_leiloes.csv) a partir das páginas da ANTT.

Roda todo dia no workflow resultados.yml, antes do coletor de resultados.

Fontes:
- ANTT "Rodovias > Novos projetos de concessão": grupos "Editais" (status edital) e "Estudos em andamento" (estudo).
- ANTT "Rodovias > Reestruturação de contratos de concessão": "Editais de Processo Competitivo" (otimização com edital)
  e "Consulta Pública" (otimização em estudo).

O que faz:
1. Projeto listado que ainda não está no pipeline, no histórico nem nos resultados -> entra como linha nova, com nome,
   rodovias, UFs e extensão lidos do título, data do leilão lida da página do projeto e a situação
   "Cadastro automático (página da ANTT) — validar". Otimização: tenta ligar ao contrato vigente do cadastro
   (coluna id_concessao) pelo nome/rodovias.
2. Projeto que mudou de grupo (estudo -> edital) -> status atualizado.
3. Lote com edital -> data do leilão relida da página do projeto ("O leilão está previsto para ... 18 de dezembro de
   2026"); se mudou (adiamento/antecipação), a data é atualizada e a mudança fica registrada na situação.
4. Lote com edital que a ANTT devolve para "Estudos em andamento" -> volta a estudo (sem data), se a data do leilão já
   passou ou não está mais na página.
5. Leilão suspenso/cancelado (curadoria): a situação leva a marca "[suspenso: AAAA-MM-DD]" (data do leilão suspenso),
   status = estudo e data vazia. Enquanto a marca existir, o robô não devolve o lote para edital por causa da página
   da ANTT (que costuma demorar a tirar o lote dos Editais). Só volta para edital quando a página do projeto trouxer
   uma data de leilão NOVA (diferente da suspensa e futura): retomada, com a mudança registrada na situação.
Nada é apagado: lote que sai da página continua no cadastro (o coletor de resultados decide se o leilão ocorreu).
Projetos da SPI-SP (ARTESP) continuam por curadoria.
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

RAIZ = Path(__file__).resolve().parents[1]
GEO = RAIZ / "geo"
ARQ_PIPE = GEO / "pipeline_leiloes.csv"
ARQ_HIST = GEO / "leiloes_historico.csv"
ARQ_RES = GEO / "resultados_leiloes.csv"
ARQ_LOG = GEO / "pipeline_auto_log.json"
URL_CAD = "https://raw.githubusercontent.com/pricediscoveryblog-ops/coletor-concessoes/main/cadastro/concessoes.csv"
URL_NOVOS = "https://www.gov.br/antt/pt-br/assuntos/rodovias/novos-projetos-em-rodovias"
URL_REEST = "https://www.gov.br/antt/pt-br/assuntos/rodovias/reestruturacao-de-contratos-de-concessao"
SECOES = {"editais": ("nova", "edital"), "estudos em andamento": ("nova", "estudo"),
          "editais de processo competitivo": ("otimizacao", "edital"), "consulta pública": ("otimizacao", "estudo"),
          "consulta publica": ("otimizacao", "estudo")}
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
BRT = timezone(timedelta(hours=-3))
MESES = {m: i + 1 for i, m in enumerate(["janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto",
                                         "setembro", "outubro", "novembro", "dezembro"])}
COLS = ["id_pipeline", "orgao", "tipo", "lote", "rodovias", "ufs", "extensao_km", "status", "data_leilao", "situacao",
        "slug_antt", "fonte", "url", "id_concessao"]
UFS = {"AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA", "PB", "PR", "PE", "PI", "RJ",
       "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO"}


def baixar(url: str, timeout: int = 60) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def sem_acento(s: str) -> str:
    return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()


def texto(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).replace("&nbsp;", " ").strip()


def chave_url(u: str) -> str:
    return urllib.parse.unquote(urllib.parse.urlsplit(u).path).rstrip("/").lower()


def secoes(url_indice: str, log: list) -> list[dict]:
    """Projetos listados por seção (título h2/h3/h4) na página-índice."""
    try:
        html = baixar(url_indice)
    except Exception as e:  # noqa: BLE001
        log.append(f"índice indisponível {url_indice}: {e}")
        return []
    out = []
    partes = re.split(r"<h[234][^>]*>(.*?)</h[234]>", html, flags=re.S | re.I)
    base = chave_url(url_indice)
    for i in range(1, len(partes) - 1, 2):
        tit = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", partes[i])).strip().lower()
        if tit not in SECOES:
            continue
        tipo, status = SECOES[tit]
        for href, txt in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', partes[i + 1], flags=re.S | re.I):
            absu = urllib.parse.urljoin(url_indice + "/", href).split("?")[0].split("#")[0]
            k = chave_url(absu)
            if not k.startswith(base + "/") or k.count("/") != base.count("/") + 1:
                continue
            nome = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", txt)).strip()
            if nome:
                out.append({"url": absu, "nome": nome, "tipo": tipo, "status": status, "secao": tit,
                            "slug": urllib.parse.unquote(absu.rstrip("/").rsplit("/", 1)[-1]).strip()})
    log.append(f"{url_indice}: {len(out)} projetos nas seções acompanhadas")
    return out


def ler_titulo(nome: str) -> dict:
    """'BR-070/174/364/MT/RO - CN3 (Rota Agro Central) Área de atuação: ... Extensão: 2.570 Km'."""
    ext = re.search(r"Extens[ãa]o:\s*([\d.,]+)\s*km", nome, re.I)
    km = ""
    if ext:
        v = ext.group(1)
        v = v.replace(".", "").replace(",", ".") if "," in v or re.search(r"\.\d{3}$", v) else v
        try:
            km = f"{float(v):.1f}"
        except ValueError:
            km = ""
    nome_l = re.split(r"\s+[ÁA]rea de atua|\s+Extens[ãa]o:|\s{3,}", nome)[0].strip()
    m = re.search(r"\b(BR|[A-Z]{2})-?(\d{3}(?:/\d{3})*)((?:/[A-Z]{2})*)", nome_l)
    rod, ufs = "", ""
    if m:
        rod = f"{m.group(1)}-{m.group(2)}"
        ufs = "/".join(u for u in m.group(3).split("/") if u in UFS)
    if not ufs:
        ufs = "/".join(u for u in re.findall(r"\b([A-Z]{2})\b", nome_l) if u in UFS)
    par = re.search(r"\(([^)]+)\)", nome_l)
    if par:
        lote = par.group(1).strip()
    elif " - " in nome_l or " – " in nome_l:
        lote = re.split(r"\s+[-–]\s+", nome_l, maxsplit=1)[1].strip()
    else:
        lote = nome_l
    return {"lote": lote[:1].upper() + lote[1:], "rodovias": rod, "ufs": ufs, "extensao_km": km}


def data_leilao(pagina: str) -> date | None:
    """'O leilão está previsto para acontecer em 18 de dezembro de 2026' / 'leilão ... 18/12/2026'."""
    t = sem_acento(pagina)
    for m in re.finditer(r"(?:leilao|sessao publica)[^.]{0,90}?(?:previst|marcad|agendad|realizad|acontecer|ocorrer"
                         r"|sera\s+realizad|data)[^.]{0,60}?(\d{1,2})(?:o|º)?\s+de\s+([a-z]+)\s+de\s+(\d{4})", t):
        mes = MESES.get(m.group(2))
        if mes:
            try:
                return date(int(m.group(3)), mes, int(m.group(1)))
            except ValueError:
                pass
    m = re.search(r"leilao[^.]{0,120}?(\d{2})/(\d{2})/(\d{4})", t)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    return None


def ligar_contrato(info: dict, nome: str, cad: pd.DataFrame) -> str:
    """Otimização: contrato vigente do cadastro com nome citado no título ou mesmas rodovias + UF."""
    if cad.empty:
        return ""
    nt = sem_acento(nome)
    for r in cad.itertuples():
        pal = [w for w in re.findall(r"[a-z0-9]+", sem_acento(r.nome)) if len(w) > 3 and w not in {"autopista", "rodovia", "rodovias", "concessionaria"}]
        if pal and all(w in nt for w in pal):
            return r.id
    brs = set(re.findall(r"\d{3}", info["rodovias"]))
    ufs = set(info["ufs"].split("/")) - {""}
    cands = [r.id for r in cad[cad.agencia.eq("ANTT")].itertuples()
             if brs and brs <= set(re.findall(r"\d{3}", r.rodovias)) and ufs & set(str(r.ufs).split("/"))]
    return cands[0] if len(cands) == 1 else ""


def novo_id(info: dict, tipo: str, existentes: set) -> str:
    base = re.sub(r"[^A-Z0-9]+", "", sem_acento(info["lote"]).upper())[:12] or "PROJ"
    i, cand = 1, f"P-ANTT-{'OT-' if tipo == 'otimizacao' else ''}{base}"
    while cand in existentes:
        i += 1
        cand = f"P-ANTT-{base}{i}"
    return cand


def main() -> int:
    hoje = datetime.now(BRT).date()
    log: list = []
    pipe = pd.read_csv(ARQ_PIPE, sep=";", dtype=str, keep_default_na=False)
    for c in COLS:
        if c not in pipe:
            pipe[c] = ""
    hist = pd.read_csv(ARQ_HIST, sep=";", dtype=str, keep_default_na=False) if ARQ_HIST.exists() else pd.DataFrame()
    try:
        cad = pd.read_csv(URL_CAD, sep=";", dtype=str, keep_default_na=False)
    except Exception as e:  # noqa: BLE001
        log.append(f"cadastro de concessões indisponível: {e}")
        cad = pd.DataFrame()
    conhecidos = {chave_url(u) for u in pd.concat([pipe.get("url", pd.Series(dtype=str)),
                                                   hist.get("url", pd.Series(dtype=str))]) if u}
    slugs = {urllib.parse.unquote(s).strip().lower() for s in pipe.slug_antt if s}
    projetos = secoes(URL_NOVOS, log) + secoes(URL_REEST, log)
    mudancas = []
    for p in projetos:
        k = chave_url(p["url"])
        idx = pipe.index[pipe.url.map(lambda u: bool(u) and chave_url(u) == k)
                         | pipe.slug_antt.map(lambda s: bool(s) and urllib.parse.unquote(s).strip().lower() == p["slug"].lower())]
        if len(idx) == 0 and (k in conhecidos or p["slug"].lower() in slugs):
            continue   # está no histórico (leilão já feito)
        try:
            pagina = texto(baixar(p["url"]))
        except Exception as e:  # noqa: BLE001
            log.append(f"página do projeto indisponível {p['url']}: {e}")
            pagina = ""
        d = data_leilao(pagina) if pagina else None
        if len(idx) == 0 and p["tipo"] == "otimizacao":
            # otimização já no pipeline com outra fonte (ex.: carteira do Ministério): liga pelo contrato vigente
            idc = ligar_contrato(ler_titulo(p["nome"]), p["nome"], cad)
            if idc and pipe.id_concessao.eq(idc).any():
                idx = pipe.index[pipe.id_concessao.eq(idc)]
                if "gov.br/antt" not in pipe.loc[idx[0], "url"]:
                    pipe.loc[idx[0], "url"] = p["url"]
            elif idc and "id_concessao" in hist and (hist.id_concessao.eq(idc) & hist.get("tipo", "").eq("otimizacao")).any() \
                    and p["status"] == "edital" \
                    and not (d and d >= hoje):
                continue   # otimização já leiloada (histórico)
        if len(idx) == 0:
            if p["tipo"] == "otimizacao" and p["status"] == "edital" and d and d < hoje - timedelta(days=1):
                continue   # edital antigo de otimização já leiloada, fora do pipeline
            info = ler_titulo(p["nome"])
            novo = {c: "" for c in COLS}
            novo.update(info)
            novo.update({"id_pipeline": novo_id(info, p["tipo"], set(pipe.id_pipeline)), "orgao": "ANTT",
                         "tipo": p["tipo"], "status": p["status"],
                         "data_leilao": d.isoformat() if (d and p["status"] == "edital") else "",
                         "situacao": f"Cadastro automático (página da ANTT, {hoje:%d/%m/%Y}) — validar",
                         "slug_antt": p["slug"] if p["tipo"] == "nova" else "",
                         "fonte": ("ANTT - Rodovias > Novos projetos de concessão" if p["tipo"] == "nova"
                                   else "ANTT - Rodovias > Reestruturação de contratos de concessão")
                         + f" ({p['secao'].capitalize()})",
                         "url": p["url"],
                         "id_concessao": ligar_contrato(info, p["nome"], cad) if p["tipo"] == "otimizacao" else ""})
            pipe = pd.concat([pipe, pd.DataFrame([novo])], ignore_index=True)
            mudancas.append(f"novo: {novo['id_pipeline']} ({novo['lote']}, {p['status']}, leilão {novo['data_leilao'] or 'sem data'})")
            continue
        i = idx[0]
        r = pipe.loc[i]
        susp = re.search(r"\[suspenso: (\d{4}-\d{2}-\d{2})\]", r.situacao)
        if susp:   # leilão suspenso por curadoria: fica em estudo até a ANTT publicar nova data
            if p["status"] == "edital" and d and d >= hoje and d.isoformat() != susp.group(1):
                pipe.loc[i, "status"] = "edital"
                pipe.loc[i, "data_leilao"] = d.isoformat()
                pipe.loc[i, "situacao"] = (r.situacao.replace(susp.group(0), "").strip()
                                           + f" | {hoje:%d/%m/%Y}: leilão retomado, nova data {d.isoformat()} na página da ANTT").strip(" |")
                mudancas.append(f"retomada: {r.id_pipeline} -> edital, leilão {d.isoformat()}")
            continue
        volta_estudo = r.status == "edital" and p["status"] == "estudo" and not (d and d >= hoje - timedelta(days=1))
        if r.status != p["status"] and (not (r.status == "edital" and p["status"] == "estudo") or volta_estudo):
            if volta_estudo:
                pipe.loc[i, "data_leilao"] = ""
            pipe.loc[i, "status"] = p["status"]
            pipe.loc[i, "situacao"] = (r.situacao + f" | {hoje:%d/%m/%Y}: passou para {p['status']} na página da ANTT").strip(" |")
            mudancas.append(f"status: {r.id_pipeline} {r.status} -> {p['status']}")
        if d and pipe.loc[i, "status"] == "edital" and d.isoformat() != r.data_leilao and d >= hoje - timedelta(days=1):
            antes = r.data_leilao
            pipe.loc[i, "data_leilao"] = d.isoformat()
            if antes:
                pipe.loc[i, "situacao"] = (pipe.loc[i, "situacao"] + f" | {hoje:%d/%m/%Y}: data do leilão alterada de "
                                           f"{antes} para {d.isoformat()} na página da ANTT").strip(" |")
            mudancas.append(f"data: {r.id_pipeline} {antes or '-'} -> {d.isoformat()}")
    pipe[COLS].to_csv(ARQ_PIPE, sep=";", index=False)
    ARQ_LOG.write_text(json.dumps({"executado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                   "mudancas": mudancas, "log": log}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(log + mudancas) or "sem mudanças")
    return 0


if __name__ == "__main__":
    sys.exit(main())
