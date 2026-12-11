"""Coleta o resultado dos leilões do pipeline (workflow resultados.yml, diário).

Para cada lote de geo/pipeline_leiloes.csv (e de geo/leiloes_historico.csv, leilões passados usados como histórico)
cuja data de leilão já passou (a partir de D+1), o script:

1. ANTT — percorre a página do projeto (pastas carregadas por `data-url`, como "Comissão de Outorga" e "Comissão de
   Processo Competitivo"), baixa as atas em PDF e lê: proponentes e oferta escrita de cada um, ofertas finais do
   viva-voz, vencedor, oferta vencedora (desconto na tarifa básica de pedágio ou outorga) e aporte de recursos.
   Também marca se a ata de julgamento inabilitou o primeiro colocado.
2. B3 — lê a lista de notícias da B3 (categoria "Leilões") e procura a nota do leilão pela data e pelas rodovias /
   nome do lote: vencedor e oferta vencedora. Serve de confirmação e de fonte quando a ata ainda não saiu (e para
   leilões da SPI-SP/ARTESP).

Saídas (commitadas pelo workflow, lidas pelo app):
- geo/resultados_leiloes.csv   — um lote por linha (situação, vencedor, critério, oferta vencedora, aporte, nº de
  proponentes, fontes, data da verificação). Os dados do lote ficam gravados aqui, então o resultado continua no app
  mesmo depois que o lote sai do cadastro do pipeline.
- geo/resultados_propostas.csv — uma linha por proposta (proposta escrita e oferta final no viva-voz).
- geo/resultados_log.json      — diagnóstico da última execução (atas encontradas, notícias que casaram, erros).

Curadoria (opcional, aplicada pelo app por cima do automático): geo/resultados_curadoria.csv e
geo/resultados_propostas_curadoria.csv.

Situações: "realizado", "realizado (vencedor inabilitado)", "deserto", "aguardando ata", "sem confirmação" (passou de
DIAS_SEM_CONFIRMACAO dias sem ata nem notícia: provável adiamento/suspensão, conferir) e "possível adiamento" (página
do projeto tem aviso de adiamento/suspensão e nenhuma ata de resultado).
Um lote só deixa de ser reverificado quando a ata com as propostas foi lida, ou depois de DIAS_MAX dias.

Leitura por expressões regulares (sem IA): o texto das atas varia; o que não for lido fica em branco e o lote aparece
como "a validar" no app, com o link da ata.
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

import pandas as pd

RAIZ = Path(__file__).resolve().parents[1]
GEO = RAIZ / "geo"
ARQ_PIPE = GEO / "pipeline_leiloes.csv"
ARQ_HIST = GEO / "leiloes_historico.csv"
ARQ_RES = GEO / "resultados_leiloes.csv"
ARQ_PROP = GEO / "resultados_propostas.csv"
ARQ_LOG = GEO / "resultados_log.json"
URL_B3 = "https://www.b3.com.br/pt_br/noticias/"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
BRT = timezone(timedelta(hours=-3))
DIAS_SEM_CONFIRMACAO = 10
DIAS_MAX = 120
MAX_PAGINAS = 80

COLS_RES = ["id_pipeline", "origem", "orgao", "tipo", "lote", "rodovias", "ufs", "extensao_km", "data_leilao",
            "situacao_leilao", "vencedor", "criterio", "oferta_vencedora", "unidade", "aporte_rs", "n_proponentes",
            "segundo_colocado", "oferta_segundo", "fonte_ata", "fonte_b3", "url_projeto", "verificado_em",
            "primeira_deteccao", "obs"]
COLS_PROP = ["id_pipeline", "ordem", "proponente", "etapa", "oferta", "unidade", "vencedor"]
FINAIS = {"realizado", "realizado (vencedor inabilitado)", "deserto"}


# ------------------------------------------------------------------ rede
def baixar(url: str, timeout: int = 60) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), r.headers.get("Content-Type", "")


def quote_url(u: str) -> str:
    """Garante a URL escapada (as pastas da ANTT têm espaço no nome: 'processo competitivo')."""
    p = urllib.parse.urlsplit(u)
    path = urllib.parse.quote(urllib.parse.unquote(p.path), safe="/@:+-._~")
    return urllib.parse.urlunsplit((p.scheme, p.netloc, path, "", ""))


def chave(u: str) -> str:
    return urllib.parse.unquote(urllib.parse.urlsplit(u).path).rstrip("/").lower()


class _Links(HTMLParser):
    """Links (href + texto) e todos os `data-url` (abas que a página carrega por JS). O filtro pelo caminho do projeto,
    em varrer_projeto, descarta os links de menu e rodapé (os blocos de algumas páginas ficam fora de #content)."""

    def __init__(self):
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._a: list | None = None
        self._prof = 0          # profundidade dentro de #content / #content-core
        self._pilha: list[bool] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("data-url"):
            self.links.append((a["data-url"], a.get("data-id", "")))
        if tag in ("div", "section", "article", "main"):
            dentro = a.get("id") in ("content", "content-core")
            self._pilha.append(dentro)
            if dentro:
                self._prof += 1
        if tag == "a" and a.get("href"):
            self._a = [a["href"], ""]

    def handle_endtag(self, tag):
        if tag == "a" and self._a is not None:
            self.links.append((self._a[0], re.sub(r"\s+", " ", self._a[1]).strip()))
            self._a = None
        if tag in ("div", "section", "article", "main") and self._pilha:
            if self._pilha.pop():
                self._prof -= 1

    def handle_data(self, data):
        if self._a is not None:
            self._a[1] += data


def varrer_projeto(raiz: str, log: list) -> tuple[list[tuple[str, str]], list[str]]:
    """Percorre as pastas do projeto na ANTT. Devolve (atas [(url, título)], títulos de avisos de adiamento)."""
    raiz = quote_url(raiz)
    k_raiz = chave(raiz)
    vistos, fila, atas, avisos, n = {k_raiz}, [raiz], {}, [], 0
    while fila and n < MAX_PAGINAS:
        u = fila.pop(0)
        n += 1
        try:
            html = baixar(u + "?b_size:int=1000")[0].decode("utf-8", "ignore")  # pastas paginadas de 20 em 20
        except Exception as e:  # noqa: BLE001
            log.append(f"erro ao abrir {u}: {e}")
            continue
        p = _Links()
        p.feed(html)
        for href, txt in p.links:
            try:
                abs_ = urllib.parse.urljoin(u + "/", href).split("#")[0].split("?")[0]
            except Exception:  # noqa: BLE001
                continue
            k = chave(abs_)
            if not k.startswith(k_raiz):
                continue
            view = k.endswith("/view")
            limpo = re.sub(r"/view/?$", "", abs_)
            nome = chave(limpo)[len(k_raiz):]
            folha = nome.rsplit("/", 1)[-1]
            if re.search(r"adiament|suspens|revoga|nova-data|reabertura", folha + " " + txt.lower()):
                avisos.append(txt or folha)
            if re.match(r"ata[-_ ]", folha) and not re.search(r"esclarec|audiencia|consulta|reuniao", folha):
                atas[chave(limpo)] = (quote_url(limpo), txt or folha)
                continue
            if view or re.search(r"\.(pdf|zip|rar|xlsx?|docx?|kmz|csv)$", folha):
                continue
            prof = len([x for x in nome.split("/") if x])
            if prof <= 4 and chave(limpo) not in vistos:
                vistos.add(chave(limpo))
                fila.append(quote_url(limpo))
    log.append(f"{n} páginas lidas, {len(atas)} atas")
    return list(atas.values()), avisos


def texto_pdf(url: str) -> str:
    from pypdf import PdfReader  # só o workflow precisa
    b, ct = baixar(url, timeout=120)
    if not b.startswith(b"%PDF"):
        try:  # arquivo do Plone sem /@@download: tenta o download direto
            b, ct = baixar(url.rstrip("/") + "/@@download/file", timeout=120)
        except Exception:  # noqa: BLE001
            pass
    if not b.startswith(b"%PDF"):
        return ""
    r = PdfReader(io.BytesIO(b))
    return "\n".join((pg.extract_text() or "") for pg in r.pages)


# ------------------------------------------------------------------ leitura das atas
NUM = r"\d{1,3}(?:\.\d{3})*(?:,\d+)?"
RS = r"R\$\s*(\d{1,3}(?:\.\d{3})*(?:,\d{1,2})?)"


def limpar(t: str) -> str:
    t = unicodedata.normalize("NFKC", t)  # ligaduras tipográficas (ﬁ, ﬂ)
    t = t.replace("\u2013", "–").replace("\u2014", "–").replace("\u00a0", " ")
    t = re.sub(r"-\s*\n\s*", "", t)  # hifenização no fim de linha
    # ligadura "ti" que o PDF exporta como dígito ou "<" (par8cipar, Compe00vo, <tularidade)
    t = re.sub(r"(?<=[a-zà-ú])[0-9<:;!#$%&*+=?@^_|~]{1,2}(?=[a-zà-ú])", lambda m: "ti" * len(m.group(0)), t)
    t = re.sub(r"(?<=[a-z])B(?=v[a-z])", "ti", t)                  # "MoBva" -> "Motiva"
    t = re.sub(r"(?<=\s)[<0-9](?=[a-zà-ú]{3,})", "ti", t)
    return re.sub(r"\s+", " ", t).strip()


def num_br(s) -> float | None:
    if s is None or s == "":
        return None
    try:
        return float(str(s).replace(".", "").replace(",", "."))
    except ValueError:
        return None


def chave_nome(n: str) -> str:
    s = unicodedata.normalize("NFKD", n).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(consorcio|s\.?\s?a\.?s?|ltda\.?|participacoes|par|do|da|de|dos|das|e|o|a|brasil)\b", " ", s)
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    pal = [p for p in s.split() if len(p) > 1]
    return " ".join(pal[:2])


def _nome(n: str) -> str:
    n = re.sub(r"^(?:a|o|à|ao)\s+(?:proponente\s+)?", "", n.strip(" ,.;:–-"), flags=re.I)
    n = re.sub(r"^proponente\s+", "", n, flags=re.I)
    # "EPR participações" (PDF com ligadura) -> "EPR Participações"; conectivos ficam em minúscula
    n = " ".join(w if (not w[:1].islower() or w in {"de", "da", "do", "das", "dos", "e"}) else w[:1].upper() + w[1:]
                 for w in n.split())
    return n.strip(" ,.;:–-")


def ler_propostas(t: str) -> tuple[list[dict], str]:
    """Lista numerada de propostas escritas: '1) Nome – 10,55%; 2) ...' (desconto) ou '1) Nome – R$ x' (outorga)."""
    m = re.search(r"(?:ofertad[oa]|propost[ao]s?\s+econ[ôo]mic[ao]s?|apresentad[ao]s?)[^:]{0,160}?:\s*(?=1\s*\))", t, re.I)
    if not m:
        m = re.search(r"(?=\b1\)\s*\S)", t)
        if not m:
            return [], ""
    seg = t[m.end():m.end() + 2500]
    pct = re.compile(r"(\d{1,2})\)\s*(.+?)\s*(?:–|-|,|:)\s*(" + NUM + r")\s*%")
    rs = re.compile(r"(\d{1,2})\)\s*(.+?)\s*(?:–|-|,|:)\s*" + RS)
    melhor, unidade = [], ""
    for rx, un in ((pct, "% de desconto"), (rs, "R$")):
        itens, esperado = [], 1
        for mm in rx.finditer(seg):
            k = int(mm.group(1))
            if k != esperado:
                if itens:
                    break
                continue
            nome = _nome(mm.group(2))
            if len(nome) < 2 or len(nome) > 120:
                break
            itens.append({"ordem": k, "proponente": nome, "oferta": num_br(mm.group(3))})
            esperado += 1
        if len(itens) > len(melhor):
            melhor, unidade = itens, un
    return melhor, unidade


def ler_vencedor(t: str) -> tuple[str, int]:
    rx = re.compile(r"declar(?:ou|ada|ado|a)\s+(?:como\s+)?vencedor[a]?\s+(?:do\s+(?:certame|leil[ãa]o|processo[^,]{0,40}),?\s+)?"
                    r"(?:a\s+|o\s+)?(?:proponente\s+)?(.{3,140}?)(?=,|\.\s|;|\s+representad|\s+considerando|\s+em\s+virtude"
                    r"|\s+ao\s+apresentar|\s+com\s+(?:o|a|um|uma)\s|\s+por\s+ter|\s+pelo\s|\s+tendo\s|$)", re.I)
    m = rx.search(t)
    if m:
        return _nome(m.group(1)), m.end()
    m = re.search(r"(?:a|o)\s+(?:proponente\s+)?([A-ZÀ-Ú][^,.;]{2,120}?)\s+(?:foi|é)\s+(?:declarad[ao]\s+)?(?:a\s+|o\s+)?vencedor", t)
    if m:
        return _nome(m.group(1)), m.end()
    return "", -1


def ler_ata(t: str) -> dict:
    t = limpar(t)
    out: dict = {"propostas": [], "unidade": "", "vencedor": "", "oferta_final": None, "aporte": None,
                 "inabilitado": False, "deserto": False, "viva_voz": {}}
    if re.search(r"leil[ãa]o\s+(?:foi\s+)?(?:declarado\s+)?desert|n[ãa]o\s+houve\s+(?:a\s+)?(?:apresenta[çc][ãa]o\s+de\s+)?propostas?"
                 r"|nenhuma\s+proposta", t, re.I):
        out["deserto"] = True
    if re.search(r"inabilita[çc][ãa]o|\binabilitad[ao]s?\b|julg\w*\s+inabilitad", t, re.I) and not re.search(r"n[ãa]o\s+(?:foi|ser[áa])\s+inabilitad", t, re.I):
        out["inabilitado"] = True
    out["propostas"], out["unidade"] = ler_propostas(t)
    venc, pos = ler_vencedor(t)
    out["vencedor"] = venc
    if not out["propostas"] and venc:  # proposta única: "desconto ofertado ..., correspondente a 0,01%"
        mu = re.search(r"desconto\s+ofertado[^.%]{0,160}?(?:correspondente\s+a|de)\s+(" + NUM + r")\s*%", t, re.I)
        if mu and pos >= 0 and mu.start() < pos:
            out["propostas"] = [{"ordem": 1, "proponente": venc, "oferta": num_br(mu.group(1))}]
            out["unidade"] = "% de desconto"
    out["trecho"] = t[max(0, pos - 450):pos + 350] if pos >= 0 else t[:500]
    janela = t[pos:pos + 600] if pos >= 0 else ""
    mf = (re.search(r"desconto\s+final\s+(?:ofertado\s+)?(?:de\s+)?(" + NUM + r")\s*%", janela, re.I)
          or re.search(r"desconto\s+final\s+(?:ofertado\s+)?(?:de\s+)?(" + NUM + r")\s*%", t, re.I))
    if mf:
        out["oferta_final"] = num_br(mf.group(1))
    elif janela and not out["unidade"].startswith("%"):
        mo = re.search(r"(?:outorga|ágio|oferta|valor)[^.]{0,80}?" + RS, janela, re.I)
        if mo:
            out["oferta_final"] = num_br(mo.group(1))
            out["unidade"] = out["unidade"] or "R$"
    ma = (re.search(r"aporte[^.$]{0,120}?" + RS, janela, re.I) if janela else None) \
        or re.search(r"(?:Conta\s+de\s+Aporte|aporte\s+de\s+recursos\s+vinculados)\s+(?:no\s+valor\s+)?(?:de\s+)?" + RS, t, re.I)
    if ma:
        out["aporte"] = num_br(ma.group(1))
    # viva-voz: em cada frase depois de "viva-voz" que cita um só proponente, a última % é a oferta dele
    iv = re.search(r"viva[\s-]?voz", t, re.I)
    if iv and out["propostas"] and out["unidade"].startswith("%"):
        chaves = {chave_nome(p["proponente"]): p["proponente"] for p in out["propostas"]}
        fim = t.lower().find("declar", iv.end())
        seg = t[iv.end(): fim if fim > 0 else iv.end() + 3000]
        for fr in re.split(r"(?<=[.;])\s+(?=[A-ZÀ-Ú])|,\s+(?:enquanto|e\s+(?=a\s|o\s))\s*", seg):
            citados = [n for k, n in chaves.items() if k and all(w in unicodedata.normalize("NFKD", fr).encode(
                "ascii", "ignore").decode().lower() for w in k.split())]
            pcts = re.findall(r"(" + NUM + r")\s*%", fr)
            if len(citados) == 1 and pcts:
                out["viva_voz"][citados[0]] = num_br(pcts[-1])
        if venc and out["oferta_final"] is None:
            k = chave_nome(venc)
            fin = [v for n, v in out["viva_voz"].items() if chave_nome(n) == k]
            if fin:
                out["oferta_final"] = fin[-1]
        if venc and out["oferta_final"] is not None:
            k = chave_nome(venc)
            for n in out["propostas"]:
                if chave_nome(n["proponente"]) == k:
                    out["viva_voz"][n["proponente"]] = out["oferta_final"]
    return out


# ------------------------------------------------------------------ B3
class _CardsB3(HTMLParser):
    """Cards da lista de notícias: <a href><div class=card><p>data</p><h4>categoria</h4><p>título</p></div></a>."""

    def __init__(self):
        super().__init__()
        self.cards, self._a, self._tag = [], None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and "noticias/" in (a.get("href") or ""):
            self._a = {"href": a["href"], "partes": []}
        self._tag = tag

    def handle_endtag(self, tag):
        if tag == "a" and self._a is not None:
            self.cards.append(self._a)
            self._a = None

    def handle_data(self, data):
        if self._a is not None and data.strip():
            self._a["partes"].append(data.strip())


def noticias_b3(log: list) -> list[dict]:
    try:
        html = baixar(URL_B3)[0].decode("utf-8", "ignore")
    except Exception as e:  # noqa: BLE001
        log.append(f"B3: lista de notícias indisponível ({e})")
        return []
    p = _CardsB3()
    p.feed(html)
    out = []
    for c in p.cards:
        pt = c["partes"]
        if len(pt) >= 3 and re.match(r"\d{2}/\d{2}/\d{4}", pt[0]):
            out.append({"data": datetime.strptime(pt[0][:10], "%d/%m/%Y").date(), "categoria": pt[1],
                        "titulo": " ".join(pt[2:]), "url": urllib.parse.urljoin(URL_B3, c["href"])})
    log.append(f"B3: {len(out)} notícias na lista, {sum(x['categoria'].startswith('Leil') for x in out)} de leilões")
    return out


def termos_lote(lote: dict) -> tuple[set, set]:
    brs = set(re.findall(r"\d{3}", str(lote.get("rodovias", ""))))
    nome = unicodedata.normalize("NFKD", str(lote.get("lote", ""))).encode("ascii", "ignore").decode().lower()
    nome = re.sub(r"\(.*?\)", " ", nome)
    pal = {w for w in re.findall(r"[a-z0-9]+", nome)
           if len(w) > 2 and w not in {"rota", "lote", "rodovias", "rodovia", "das", "dos", "sul", "norte"}}
    return brs, pal


def casar_b3(lote: dict, d_leilao: date, noticias: list[dict]) -> dict | None:
    brs, pal = termos_lote(lote)
    melhor, nota = None, 0
    for n in noticias:
        if not n["categoria"].lower().startswith("leil") or not (d_leilao <= n["data"] <= d_leilao + timedelta(days=4)):
            continue
        tit = unicodedata.normalize("NFKD", n["titulo"]).encode("ascii", "ignore").decode().lower()
        s = 2 * len(brs & set(re.findall(r"\d{3}", tit))) + sum(w in tit for w in pal)
        if "rodovi" in tit or "br-" in tit or "pedagio" in tit:
            s += 1
        if s > nota:
            melhor, nota = n, s
    return melhor if nota >= 2 else None


def ler_b3(url: str) -> dict:
    html = baixar(url)[0].decode("utf-8", "ignore")
    txt = re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", html))
    txt = limpar(re.sub(r"&nbsp;|&#160;", " ", txt))
    out = {"vencedor": "", "oferta_final": None, "unidade": "", "aporte": None}
    m = re.search(r"\s+foi\s+(?:o|a)\s+vencedor[a]?\s+(?:do\s+(?:leil[ãa]o|certame)\s+)?ao\s+apresentar\s+(.{0,200})", txt)
    if not m:
        m2 = (re.search(r"(?:O\s+)?leil[ãa]o\s+foi\s+(?:vencido|arrematado)\s+pel[oa]s?\s+(.{3,160}?)(?:,\s+(?:que|representad\w*)|\s+que\s)(.{0,220})", txt)
              or re.search(r"(?:^|\.\s+)(?:A\s+|O\s+)?([A-ZÀ-Ú0-9][^.]{2,120}?)\s+venceu\s+(?:hoje,?\s+)?(?:na\s+B3,?\s+)?o\s+leil[ãa]o(.{0,220})", txt))
        if m2:
            out["vencedor"] = _nome(m2.group(1).split(", ")[0])
            cauda = m2.group(2)
            mp = (re.search(r"(desconto|[áa]gio)\s+de\s+(" + NUM + r")\s*%", cauda, re.I)
                  or re.search(r"(" + NUM + r")\s*%\s+de\s+(desconto|[áa]gio)", cauda, re.I))
            if mp:
                pal, val = (mp.group(1), mp.group(2)) if not mp.group(1)[0].isdigit() else (mp.group(2), mp.group(1))
                out["oferta_final"] = num_br(val)
                out["unidade"] = "% de desconto" if pal.lower() == "desconto" else "% de ágio"
    if m:
        antes = re.split(r"(?:\.\s+|[–—]\s+|[”\"]\s*)(?=[A-ZÀ-Ú])", txt[max(0, m.start() - 220):m.start()])[-1]
        antes = re.sub(r"^(?:O|A)\s+(?=[A-ZÀ-Ú0-9])", "", antes.strip())
        out["vencedor"] = _nome(antes.split(", ")[0])
        cauda = m.group(1)
        mp = (re.search(r"(desconto|[áa]gio)\s+de\s+(" + NUM + r")\s*%", cauda, re.I)
              or re.search(r"(" + NUM + r")\s*%\s+de\s+(desconto|[áa]gio)", cauda, re.I))
        mr = re.search(r"R\$\s*(" + NUM + r")(?:\s*(mil|milh[õoã][eo]?s?|bilh[õoã][eo]?s?))?", cauda, re.I)
        if mp:
            pal, val = (mp.group(1), mp.group(2)) if not mp.group(1)[0].isdigit() else (mp.group(2), mp.group(1))
            out["oferta_final"] = num_br(val)
            out["unidade"] = "% de desconto" if pal.lower() == "desconto" else "% de ágio"
        elif mr:
            v = num_br(mr.group(1))
            g = (mr.group(2) or "").lower()
            mult = 1e9 if g.startswith("bilh") else 1e6 if g.startswith("milh") else 1e3 if g == "mil" else 1
            out["oferta_final"], out["unidade"] = (v * mult if v is not None else None), "R$"
    ma = re.search(r"aporte\s+de\s+recursos(?:\s+vinculados)?\s+de\s+" + RS, txt, re.I)
    if ma:
        out["aporte"] = num_br(ma.group(1))
    return out


# ------------------------------------------------------------------ orquestração
def lotes_alvo(hoje: date) -> pd.DataFrame:
    frames = []
    for arq, origem in ((ARQ_PIPE, "pipeline"), (ARQ_HIST, "histórico")):
        if arq.exists():
            f = pd.read_csv(arq, sep=";", dtype=str, keep_default_na=False)
            f["origem"] = origem
            frames.append(f)
    if not frames:
        return pd.DataFrame()
    lot = pd.concat(frames, ignore_index=True).drop_duplicates("id_pipeline", keep="first")
    dt = pd.to_datetime(lot.data_leilao, errors="coerce")
    lot = lot[dt.notna() & (dt <= pd.Timestamp(hoje - timedelta(days=1)))].copy()
    lot["d"] = pd.to_datetime(lot.data_leilao).dt.date
    return lot


def ler_estado() -> tuple[pd.DataFrame, pd.DataFrame]:
    res = pd.read_csv(ARQ_RES, sep=";", dtype=str, keep_default_na=False) if ARQ_RES.exists() else pd.DataFrame(columns=COLS_RES)
    prop = pd.read_csv(ARQ_PROP, sep=";", dtype=str, keep_default_na=False) if ARQ_PROP.exists() else pd.DataFrame(columns=COLS_PROP)
    for c in COLS_RES:
        if c not in res:
            res[c] = ""
    return res[COLS_RES], prop.reindex(columns=COLS_PROP, fill_value="")


def fmt(v) -> str:
    if v is None or v == "":
        return ""
    return f"{v:.2f}" if isinstance(v, float) else str(v)


def processar(lote: dict, hoje: date, noticias: list[dict], anterior: dict, log: dict) -> tuple[dict, list[dict]]:
    d = lote["d"]
    lg: list = []
    log[lote["id_pipeline"]] = lg
    r = {c: anterior.get(c, "") for c in COLS_RES}
    for c in ("id_pipeline", "origem", "orgao", "tipo", "lote", "rodovias", "ufs", "extensao_km", "data_leilao"):
        r[c] = lote.get(c, "") or r.get(c, "")
    r["url_projeto"] = lote.get("url", "") or r.get("url_projeto", "")
    r["verificado_em"] = hoje.isoformat()
    r["primeira_deteccao"] = r.get("primeira_deteccao") or ""
    props: list[dict] = []
    ata, avisos, fonte_ata = None, [], ""
    url = lote.get("url", "")
    if str(lote.get("orgao", "")).startswith("ANTT") and "gov.br/antt" in url:
        atas, avisos = varrer_projeto(url, lg)
        # prioridade: ata com as propostas (abertura dos envelopes / classificação / resultado); depois a de julgamento
        ordem = sorted(atas, key=lambda a: (0 if re.search(r"abertura|classifica|resultado|proposta", a[0], re.I) else 1, a[0]))
        julg_inab = False
        for u, tit in ordem:
            try:
                txt = texto_pdf(u)
            except Exception as e:  # noqa: BLE001
                lg.append(f"erro no PDF {u}: {e}")
                continue
            lg.append(f"ata: {tit} ({len(txt)} caracteres) {u}")
            if not txt:
                continue
            a = ler_ata(txt)
            if re.search(r"julgamento", u, re.I) or re.search(r"inabilitad", tit, re.I):
                julg_inab = julg_inab or a["inabilitado"] or bool(re.search(r"inabilitad", tit, re.I))
            lg.append(f"  lido: {len(a['propostas'])} propostas, vencedor={a['vencedor']!r}, final={a['oferta_final']}, "
                      f"inabilitado={a['inabilitado']} | trecho: {a.get('trecho', '')}")
            if ata is None and (a["propostas"] or a["vencedor"] or a["deserto"]):
                # a ata precisa ser do leilão: datas de 2+ anos antes são de outro certame do mesmo projeto
                ata, fonte_ata = a, u
        if ata is not None:
            ata["inabilitado"] = julg_inab or ata["inabilitado"]
    url_b3 = lote.get("url_b3", "") or (url if "b3.com.br" in url else "")
    noticia = ({"url": url_b3, "titulo": "nota da B3 do cadastro do lote"} if url_b3
               else (casar_b3(lote, d, noticias) if noticias else None))
    b3 = {}
    if noticia:
        try:
            b3 = ler_b3(noticia["url"])
            lg.append(f"B3: {noticia['titulo']} -> {b3}")
            r["fonte_b3"] = noticia["url"]
        except Exception as e:  # noqa: BLE001
            lg.append(f"B3: erro ao ler {noticia['url']}: {e}")
    obs = []
    if ata is not None:
        r["fonte_ata"] = fonte_ata
        venc = ata["vencedor"] or b3.get("vencedor", "")
        unid = ata["unidade"] or b3.get("unidade", "")
        final = ata["oferta_final"] if ata["oferta_final"] is not None else b3.get("oferta_final")
        if ata["deserto"] and not ata["propostas"] and not venc:
            r["situacao_leilao"] = "deserto"
        else:
            r["situacao_leilao"] = "realizado (vencedor inabilitado)" if ata["inabilitado"] else "realizado"
        if ata["inabilitado"]:
            obs.append("a ata de julgamento inabilitou o primeiro colocado — conferir quem assinou o contrato")
        for p in ata["propostas"]:
            props.append({"ordem": p["ordem"], "proponente": p["proponente"], "etapa": "proposta escrita",
                          "oferta": p["oferta"], "unidade": unid})
        for n, v in ata["viva_voz"].items():
            props.append({"ordem": next((p["ordem"] for p in ata["propostas"] if p["proponente"] == n), ""),
                          "proponente": n, "etapa": "viva-voz (oferta final)", "oferta": v, "unidade": unid})
        r["n_proponentes"] = str(len(ata["propostas"])) if ata["propostas"] else ""
        if not ata["propostas"]:
            obs.append("ata lida, mas a lista de propostas não foi reconhecida — conferir na ata")
        if not venc:
            obs.append("vencedor não reconhecido na ata — conferir")
        if final is None and ata["propostas"] and venc:
            k = chave_nome(venc)
            final = next((p["oferta"] for p in ata["propostas"] if chave_nome(p["proponente"]) == k), None)
        r.update({"vencedor": venc, "unidade": unid, "oferta_vencedora": fmt(final),
                  "aporte_rs": fmt(ata["aporte"] if ata["aporte"] is not None else b3.get("aporte")),
                  "criterio": "maior desconto na tarifa básica de pedágio" if unid.startswith("% de desconto")
                  else ("maior outorga" if unid == "R$" else r.get("criterio", ""))})
    elif b3.get("vencedor"):
        r["situacao_leilao"] = "realizado"
        unid = b3.get("unidade", "")
        r.update({"vencedor": b3["vencedor"], "unidade": unid, "oferta_vencedora": fmt(b3.get("oferta_final")),
                  "aporte_rs": fmt(b3.get("aporte")),
                  "criterio": "maior desconto na tarifa básica de pedágio" if unid.startswith("% de desconto")
                  else ("maior outorga" if unid == "R$" else "")})
        obs.append("resultado pela nota da B3; propostas de cada proponente aguardando a ata")
    elif r.get("situacao_leilao") not in FINAIS:
        dias = (hoje - d).days
        if avisos:
            r["situacao_leilao"] = "possível adiamento"
            obs.append("aviso na página do projeto: " + "; ".join(sorted(set(avisos)))[:300])
        else:
            r["situacao_leilao"] = "sem confirmação" if dias > DIAS_SEM_CONFIRMACAO else "aguardando ata"
    if props:   # recalculado abaixo a partir das propostas lidas agora
        r["segundo_colocado"], r["oferta_segundo"] = "", ""
    # vencedor da nota da B3 com nome diferente do da ata: vale a proposta de maior oferta (desconto ou outorga)
    if props and r.get("vencedor") and not any(chave_nome(p["proponente"]) == chave_nome(r["vencedor"]) for p in props):
        melhor = max((p for p in props if p["oferta"] is not None), key=lambda p: p["oferta"], default=None)
        if melhor:
            r["vencedor"] = melhor["proponente"]
    # 2º colocado (pela proposta escrita; com viva-voz, pela oferta final quando lida) — cálculo próprio
    if props and r.get("vencedor") and len({p["proponente"] for p in props}) > 1:
        kv = chave_nome(r["vencedor"])
        fin = {}
        for p in props:
            if p["oferta"] is not None:
                if p["etapa"].startswith("viva") or p["proponente"] not in fin:
                    fin[p["proponente"]] = p["oferta"]
        outros = sorted(((v, n) for n, v in fin.items() if chave_nome(n) != kv), reverse=r["unidade"] != "")
        if outros:
            r["segundo_colocado"], r["oferta_segundo"] = outros[0][1], fmt(outros[0][0])
    if r["situacao_leilao"] in FINAIS and not r["primeira_deteccao"]:
        r["primeira_deteccao"] = hoje.isoformat()
    if obs:
        r["obs"] = " | ".join(obs)
    elif ata is not None:
        r["obs"] = ""
    for p in props:
        p["id_pipeline"] = lote["id_pipeline"]
        p["vencedor"] = "sim" if r.get("vencedor") and chave_nome(p["proponente"]) == chave_nome(r["vencedor"]) else ""
        p["oferta"] = fmt(p["oferta"])
    return r, props


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hoje", help="data de referência (AAAA-MM-DD), para teste")
    ap.add_argument("--forcar", action="store_true", help="reverifica também os lotes já finalizados")
    args = ap.parse_args()
    hoje = date.fromisoformat(args.hoje) if args.hoje else datetime.now(BRT).date()
    alvo = lotes_alvo(hoje)
    res, prop = ler_estado()
    if ARQ_HIST.exists() and len(res):   # lote histórico retirado da curadoria sai também do estado do coletor
        ids_hist = set(pd.read_csv(ARQ_HIST, sep=";", dtype=str, keep_default_na=False).get("id_pipeline", []))
        fora = res.origem.eq("histórico") & ~res.id_pipeline.isin(ids_hist)
        res = res[~fora]
        prop = prop[prop.id_pipeline.isin(set(res.id_pipeline)) | ~prop.id_pipeline.str.startswith("H-")]
    estado = {r.id_pipeline: r._asdict() for r in res.itertuples(index=False)}
    log: dict = {"executado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"), "hoje": hoje.isoformat()}
    noticias_log: list = []
    noticias = noticias_b3(noticias_log)
    log["_b3"] = noticias_log
    novos, props_novas, ids_proc = [], [], set()
    for lote in alvo.to_dict("records"):
        ant = estado.get(lote["id_pipeline"], {})
        tem_props = (prop.id_pipeline == lote["id_pipeline"]).any()
        finalizado = ant.get("situacao_leilao") in FINAIS and (tem_props or ant.get("situacao_leilao") == "deserto")
        if not args.forcar and (finalizado or ((hoje - lote["d"]).days > DIAS_MAX and ant)):
            continue
        try:
            r, ps = processar(lote, hoje, noticias, ant, log)
        except Exception as e:  # noqa: BLE001
            log.setdefault(lote["id_pipeline"], []).append(f"erro: {e}")
            continue
        novos.append(r)
        ids_proc.add(lote["id_pipeline"])
        if ps:
            props_novas.extend(ps)
        elif tem_props:
            ids_proc.discard(lote["id_pipeline"])  # mantém as propostas lidas antes
            novos[-1]["n_proponentes"] = novos[-1]["n_proponentes"] or ant.get("n_proponentes", "")
    res = pd.concat([res[~res.id_pipeline.isin([r["id_pipeline"] for r in novos])], pd.DataFrame(novos, columns=COLS_RES)],
                    ignore_index=True).sort_values(["data_leilao", "id_pipeline"])
    prop = pd.concat([prop[~prop.id_pipeline.isin(ids_proc)], pd.DataFrame(props_novas, columns=COLS_PROP)],
                     ignore_index=True)
    res.to_csv(ARQ_RES, sep=";", index=False)
    prop.to_csv(ARQ_PROP, sep=";", index=False)
    ARQ_LOG.write_text(json.dumps(log, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"{len(alvo)} lotes com leilão até {hoje - timedelta(days=1)}; {len(novos)} verificados")
    for r in novos:
        print(f"  {r['id_pipeline']}: {r['situacao_leilao']} | {r['vencedor']} | {r['oferta_vencedora']} {r['unidade']} "
              f"| {r['n_proponentes']} proponentes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
