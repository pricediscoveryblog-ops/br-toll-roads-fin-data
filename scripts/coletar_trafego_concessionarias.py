"""Tráfego mensal divulgado ao mercado pelas próprias concessionárias (fonte: RI do grupo), por SPE.

Grupos com tráfego mensal por SPE:
- Motiva (ex-CCR): a página "Dados e Movimentação nas Concessões" do RI publica, no 7º dia útil de cada mês, uma
  planilha por ano ("Movimentação Mensal") com os veículos equivalentes (mil) de cada concessão, abertos em passeio e
  comercial, no mês do ano corrente e no mesmo mês do ano anterior.
- Ecorodovias: "Comunicado ao Mercado – Desempenho Operacional" (PDF no RI, ~5º dia útil), com os veículos equivalentes
  pagantes (mil) de cada concessão no mês e no mesmo mês do ano anterior (sem abertura leves/pesados). A lista de PDFs
  vem da API do file manager do RI (MZIQ). Texto do PDF com pdfplumber; PDF só com imagem vai para OCR (pdftoppm +
  tesseract). Cada linha é conferida contra a variação % impressa; linha que não bate fica fora.

- Ecorodovias (trimestral, leves x pesados): planilha "Dados Operacionais e Financeiros" da página "Fundamentos e
  Planilhas" do RI, aba "Operational": veículos equivalentes (mil) por concessão em três blocos (total, Pesados, Leves),
  por trimestre desde 1T98. Cada linha é conferida: pesados + leves = total (tolerância de 1 mil). Saída própria:
  trafego_divulgado/trafego_concessionarias_trimestral.csv (uma linha por SPE x trimestre).

- Triunfo (mensal): planilha "Dados Operacionais" da home do RI, aba "Month": veículos equivalentes pagantes (mil) por
  concessão e, num segundo bloco, passantes abertos em veículo pesado e leve, desde 1997. O total gravado é o pagante; a
  abertura leves x pesados é a dos passantes (base diferente do total). Conferência: pesado + leve = passantes.
- Arteris (trimestral): planilha "Dados Operacionais e Financeiros" (Fundamentos e Planilhas do RI; link pela API do
  file manager, categoria "fundamentos_planilhas"), aba "Operacional": veículos equivalentes (mil) por concessão e a
  participação % de pesados e leves, desde 1T16. Leves e pesados = total x participação (cálculo próprio). Conferência:
  pesados + leves = 100%. Vai para o CSV trimestral, junto com a Ecorodovias.

Saída: trafego_divulgado/trafego_concessionarias.csv (sep ";"), uma linha por SPE x mês, em veículos equivalentes
(unidades, não milhares). Quando o mesmo mês aparece em mais de um arquivo, vale a coluna do ano corrente do arquivo
daquele ano; na falta dela, a coluna "ano anterior" do arquivo mais novo.

Uso: python scripts/coletar_trafego_concessionarias.py   (workflow .github/workflows/trafego_divulgado.yml)
"""
from __future__ import annotations

import datetime as dt
import io
import re
import sys
import unicodedata
from pathlib import Path

import shutil
import subprocess
import tempfile

import pandas as pd
import requests
from openpyxl import load_workbook

RAIZ = Path(__file__).resolve().parents[1]
SAIDA = RAIZ / "trafego_divulgado" / "trafego_concessionarias.csv"
SAIDA_TRI = RAIZ / "trafego_divulgado" / "trafego_concessionarias_trimestral.csv"
UA = {"User-Agent": "Mozilla/5.0 (pricediscovery-coletor; +https://github.com/pricediscoveryblog-ops)"}

MOTIVA_PAGINA = "https://ri.motiva.com.br/dados-e-movimentacao-nas-concessoes/"
MZ = "https://api.mziq.com/mzfilemanager/v2/d/8516d569-e11b-4864-a777-68eca8245423/"
# reserva, caso a página mude de formato (links lidos em 09/12/2026)
MOTIVA_RESERVA = {
    "Movimentação Mensal (Janeiro 2026 - Outubro 2026)": MZ + "fe8072d5-73e5-a201-606d-29d54ff2f135?origin=2",
    "Movimentação Mensal (Janeiro 2025 - Dezembro 2025)": MZ + "27b45908-3cd4-d74d-4862-f1e69044fc45?origin=2",
    "Movimentação Mensal (Janeiro 2024 - Dezembro 2024)": MZ + "c18f1a03-dcc3-d03d-c52e-95a714d5cc68?origin=2",
    "Movimentação Mensal (Julho 2023 - Dezembro 2023)": MZ + "5a0a1fe6-179a-2128-9998-6e41ac6e77b2?origin=2",
}

# nome na planilha da Motiva -> id do cadastro (coletor-concessoes/cadastro/concessoes.csv)
MOTIVA_IDS = {
    "autoban": "S-L01", "viaoeste": "S-L12", "spvias": "S-L20", "rodoanel": "S-L24", "sorocabana": "S-L33",
    "riosp": "F-RIOSP", "novadutra": "F-NDUTRA", "msvia": "F-PANT", "pantanal": "F-PANT",
    "viacosteira": "F-VCOST", "viasul": "F-VSUL", "prvias": "F-MOTPR", "parana": "F-MOTPR", "minassp": "F-MMS",
}
OBS = {"S-L12": "A Motiva informa que, no consolidado, o tráfego da ViaOeste (cobrança em um só sentido) é "
                "apresentado duplicado para se ajustar às praças bidirecionais (nota da planilha de 2023)."}
MESES = {"janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6, "julho": 7, "agosto": 8,
         "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12}


def _norm(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9%]", "", s)


def links_motiva() -> dict[str, str]:
    """Rótulo -> URL das planilhas 'Movimentação Mensal' na página do RI (reserva: lista fixa)."""
    achados = {}
    try:
        html = requests.get(MOTIVA_PAGINA, headers=UA, timeout=60).text
        for href, txt in re.findall(r'<a[^>]+href="(https://api\.mziq\.com/mzfilemanager/[^"]+)"[^>]*>(.*?)</a>',
                                    html, flags=re.S | re.I):
            rot = re.sub(r"<[^>]+>|\s+", " ", txt).strip()
            if "mensal" in _norm(rot):
                achados[rot] = href.replace("&amp;", "&")
        if not achados:      # rótulo fora do <a>: pega os links e o texto logo antes
            for m in re.finditer(r"(Movimenta[^<]{0,80}Mensal[^<]{0,80})</[^>]+>.{0,600}?href=\"(https://api\.mziq\.com/"
                                 r"mzfilemanager/[^\"]+)\"", html, flags=re.S | re.I):
                achados[m.group(1).strip()] = m.group(2).replace("&amp;", "&")
    except Exception as e:  # noqa: BLE001
        print(f"aviso: página do RI da Motiva indisponível ({e}); usando a lista de reserva")
    for k, v in MOTIVA_RESERVA.items():
        if v not in achados.values():
            achados.setdefault(k, v)
    return achados


def ler_planilha_motiva(conteudo: bytes, url: str) -> pd.DataFrame:
    wb = load_workbook(io.BytesIO(conteudo), data_only=True, read_only=True)
    linhas = []
    for ws in wb.worksheets:
        nome = _norm(ws.title)
        if "acumulado" in nome or not (nome.startswith("rodovias") or nome == "ccr"):
            continue
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        # linha dos rótulos (Passeio / Comercial / Total) e, logo abaixo, os anos de cada bloco
        cols, anos = {}, None
        for i, r in enumerate(rows[:10]):
            lab = {_norm(v): j for j, v in enumerate(r) if v is not None}
            if {"passeio", "comercial", "total"} <= set(lab) and i + 1 < len(rows):
                cols = {k: lab[k] for k in ("passeio", "comercial", "total")}
                yr = rows[i + 1]
                try:
                    anos = (int(float(str(yr[cols["total"]]).strip())), int(float(str(yr[cols["total"] + 1]).strip())))
                except (TypeError, ValueError):
                    anos = None           # ex.: planilha de 2022, só com variações ("2022 x 2019")
                ini = i + 2
                break
        if not cols or not anos:
            continue
        mes = None
        for r in rows[ini:]:
            a = _norm(r[0] if len(r) else None)
            if a in MESES:
                mes = MESES[a]
            nome_c = r[1] if len(r) > 1 else None
            if mes is None or not nome_c or not isinstance(r[cols["total"]], (int, float)):
                continue
            nome_c = re.sub(r"[¹²³⁴⁵\*]", "", str(nome_c)).strip()
            for k_, ano in enumerate(anos):
                v = {c: r[cols[c] + k_] for c in cols}
                if not isinstance(v["total"], (int, float)) or v["total"] <= 0:
                    continue
                linhas.append({"nome_fonte": nome_c, "mes": f"{ano}-{mes:02d}-01",
                               "veic_eq_passeio": float(v["passeio"] or 0) * 1000,
                               "veic_eq_comercial": float(v["comercial"] or 0) * 1000,
                               "veic_eq": float(v["total"]) * 1000,
                               "coluna": "ano_corrente" if k_ == 1 else "ano_anterior",
                               "ano_arquivo": anos[1], "url": url})
    return pd.DataFrame(linhas)


def coletar_motiva() -> pd.DataFrame:
    partes = []
    for rot, url in links_motiva().items():
        try:
            r = requests.get(url, headers=UA, timeout=120)
            r.raise_for_status()
            if not r.content.startswith(b"PK"):
                print(f"pulado (não é xlsx): {rot}")
                continue
            d = ler_planilha_motiva(r.content, url)
            print(f"{rot}: {len(d)} linhas")
            partes.append(d)
        except Exception as e:  # noqa: BLE001
            print(f"erro em {rot}: {e}")
    if not partes:
        return pd.DataFrame()
    d = pd.concat(partes, ignore_index=True)
    d["id_concessao"] = d.nome_fonte.map(lambda s: MOTIVA_IDS.get(_norm(s), ""))
    d = d[d.id_concessao != ""]
    # prioridade: coluna do ano corrente; depois o arquivo mais novo
    d["prio"] = (d.coluna == "ano_corrente").astype(int) * 10000 + d.ano_arquivo
    d = d.sort_values("prio", ascending=False).drop_duplicates(["id_concessao", "mes"]).drop(columns="prio")
    d["grupo"] = "Motiva"
    d["fonte"] = "Motiva RI — Movimentação Mensal"
    d["obs"] = d.id_concessao.map(OBS).fillna("")
    return d


# ================================================================== Ecorodovias
ECO_EMPRESA = "7c109ecb-88c9-441f-91cb-66a8db417120"
ECO_API = f"https://apicatalog.mziq.com/filemanager/company/{ECO_EMPRESA}/filter/categories/year/meta"
ECO_ANOS = range(2023, dt.date.today().year + 1)
# nome no comunicado (normalizado) -> id do cadastro; inclui nomes antigos das marcas
ECO_IDS = {
    "ecoviasimigrantes": "S-L22", "ecoviasdosimigrantes": "S-L22", "ecovias": "S-L22",
    "ecoviaslestepaulista": "S-L23", "ecopistas": "S-L23",
    "ecoviascapixaba": "F-ECAP", "eco101": "F-ECAP",
    "ecoviasponte": "F-ECOPONTE", "ecoponte": "F-ECOPONTE",
    "ecoviasnorteminas": "M-BR135", "eco135": "M-BR135",
    "ecoviasminasgoias": "F-EMG", "eco050": "F-EMG",
    "ecoviascerrado": "F-ECER", "ecoviasdocerrado": "F-ECER",
    "ecoviasriominas": "F-ERM", "ecoriominas": "F-ERM",
    "ecoviasaraguaia": "F-EARA", "ecoviasdoaraguaia": "F-EARA",
    "ecoviasnoroestepaulista": "S-L31", "econoroeste": "S-L31", "ecoviasraposocastello": "S-L34",
    "ecoviassul": "F-ECOSUL", "ecosul": "F-ECOSUL",
}
MESES_PDF = {"jan": 1, "fev": 2, "mar": 3, "abr": 4, "mai": 5, "jun": 6, "jul": 7, "ago": 8, "set": 9, "out": 10,
             "nov": 11, "dez": 12}
_NUM = re.compile(r"^-?\d{1,3}(?:\.\d{3})*$")
_PCT = re.compile(r"^-?\d+,\d+%?$")


def _id_eco(nome: str) -> str | None:
    """Nome no comunicado -> id; tira '(ex-...)' e tolera erro de OCR (semelhança >= 0,85 com um nome conhecido)."""
    import difflib
    n = _norm(re.sub(r"\(.*?\)", "", nome))
    if n in ECO_IDS:
        return ECO_IDS[n]
    if n.startswith("ecovias") and n.endswith("castello"):
        return "S-L34"
    perto = difflib.get_close_matches(n, list(ECO_IDS), n=1, cutoff=0.85) if n.startswith("eco") else []
    return ECO_IDS[perto[0]] if perto else None


def links_ecorodovias() -> list[dict]:
    docs = []
    for ano in ECO_ANOS:
        try:
            r = requests.post(ECO_API, json={"year": str(ano), "categories": ["comunicados-ao-mercado"],
                                             "language": "pt_BR", "published": True}, headers=UA, timeout=60)
            dados = r.json().get("data") or []
            dados = dados.get("document_metas", dados) if isinstance(dados, dict) else dados
        except Exception as e:  # noqa: BLE001
            print(f"aviso: lista de comunicados da Ecorodovias {ano} indisponível ({e})")
            continue
        for d in dados:
            tit = f"{d.get('file_title', '')} {d.get('file_name_original', '')}"
            if "desempenhooperacional" in _norm(tit) or "trafego" in _norm(tit):
                docs.append({"url": d.get("file_url") or d.get("permalink"), "data": (d.get("file_date") or "")[:10]})
    return [d for d in docs if d["url"]]


def _texto_pdf(conteudo: bytes, forcar_ocr: bool = False) -> tuple[str, str]:
    """Texto do PDF (pdfplumber); sem texto útil (PDF só imagem ou letras espaçadas), OCR (pdftoppm + tesseract), com as
    faixas verdes invertidas antes (o cabeçalho e o consolidado vêm em branco sobre verde)."""
    txt = ""
    if not forcar_ocr:
        try:
            import pdfplumber
            with pdfplumber.open(io.BytesIO(conteudo)) as pdf:
                txt = "\n".join((p.extract_text() or "") for p in pdf.pages)
        except Exception as e:  # noqa: BLE001
            print(f"  pdfplumber falhou: {e}")
        if re.search(r"Ecovias|Eco\d{3}|Ecopistas", txt or "", flags=re.I):
            return txt, "texto"
    if not (shutil.which("pdftoppm") and shutil.which("tesseract")):
        return txt, "sem_texto"
    with tempfile.TemporaryDirectory() as tmp:
        pdf = Path(tmp) / "c.pdf"
        pdf.write_bytes(conteudo)
        subprocess.run(["pdftoppm", "-r", "300", "-png", str(pdf), str(Path(tmp) / "p")], check=True, capture_output=True)
        partes = []
        for png in sorted(Path(tmp).glob("p*.png")):
            im = png
            try:                           # faixas verdes (texto branco) invertidas para o tesseract ler
                import numpy as np
                from PIL import Image
                a_ = np.asarray(Image.open(png).convert("RGB")).astype(int)
                verde = (a_[..., 1] > a_[..., 0] + 40) & (a_[..., 1] > a_[..., 2] + 10)
                lin = verde.mean(axis=1) > 0.3
                a_[lin] = 255 - a_[lin]
                im = png.with_name(png.stem + "_fix.png")
                Image.fromarray(a_.astype("uint8")).convert("L").save(im)
            except Exception as e:  # noqa: BLE001
                print(f"  sem pré-processamento: {e}")
            partes.append(subprocess.run(["tesseract", str(im), "-", "--psm", "6"], capture_output=True,
                                         text=True).stdout)
    return "\n".join(partes), "ocr"


def _num(tok: str) -> float | None:
    tok = tok.strip()
    return float(tok.replace(".", "")) if _NUM.match(tok) else None


def _pct(tok: str) -> float | None:
    tok = tok.strip().rstrip("%")
    try:
        return float(tok.replace(",", ".")) / 100
    except ValueError:
        return None


def ler_comunicado_ecorodovias(txt: str, url: str, modo: str, data_pub: str = "") -> tuple[pd.DataFrame, list[str]]:
    """Linhas 'Ecovias X  mês_ano  mês_ano_anterior  var%  acum  acum_ant  var%' -> uma linha por SPE e mês.
    Mês de referência: cabeçalho ('Novembro/2026'); sem ele (o OCR costuma perder o texto branco sobre verde), a nota
    'arrecadação de pedágio até 30 de novembro' com o ano do mês anterior à publicação."""
    avisos = []
    cab = re.search(r"([A-Za-zçÇ]{3,})\.?\s*/\s*(\d{4})\D{0,6}?([A-Za-zçÇ]{3,})\.?\s*/\s*(\d{4})", txt)
    mes = MESES_PDF.get(_norm(cab.group(1))[:3]) if cab else None
    if mes:
        ano1, ano0 = int(cab.group(2)), int(cab.group(4))
    else:
        nota = re.search(r"at[eé]\s+\d{1,2}\s+de\s+([A-Za-zçÇ]+)", txt, flags=re.I)
        mes = MESES_PDF.get(_norm(nota.group(1))[:3]) if nota else None
        if not mes or not data_pub:
            return pd.DataFrame(), ["mês de referência não encontrado"]
        pub = pd.Timestamp(data_pub)
        ano1 = pub.year if mes < pub.month else pub.year - 1
        ano0 = ano1 - 1
        avisos.append(f"mês pela nota de rodapé: {mes:02d}/{ano1}")
    cand, vistos, total, total_cons, desconhecidos = [], set(), None, None, []
    for lin in txt.splitlines():
        toks = lin.replace("—", "-").replace("–", "-").split()
        if not toks:
            continue
        i = next((k for k, t in enumerate(toks) if _num(t) is not None or t == "-"), None)
        if i is None or i == 0:
            continue
        nome = re.sub(r"[\d¹²³⁴⁵®\*\"'“”’]+$", "", " ".join(toks[:i])).strip()
        resto = toks[i:]
        v1, v0 = (_num(resto[0]), _num(resto[1])) if len(resto) >= 2 else (None, None)
        if _norm(nome).startswith("totalcompar") and total is None and v1:
            total = v1
            continue
        if "consolidado" in _norm(nome) and total_cons is None and v1:
            total_cons = v1
            continue
        id_ = _id_eco(nome)
        if not id_ and v1 and len(_norm(nome)) > 3 and not re.search(r"total|consolid|considera", _norm(nome)):
            desconhecidos.append(nome)
        if not id_ or id_ in vistos or (v1 is None and v0 is None):
            continue                       # nome desconhecido, repetido ou bloco "não comparável" (só acumulado)
        ok = None                          # confere com a variação impressa (só quando ela foi lida inteira, com vírgula)
        if v1 and v0 and len(resto) >= 3 and _PCT.match(resto[2]):
            ok = abs((v1 / v0 - 1) - _pct(resto[2])) <= 0.0025
        if ok is False:
            avisos.append(f"{nome}: {v1:.0f}/{v0:.0f} não bate com a variação impressa {resto[2]} — linha fora")
            continue
        vistos.add(id_)
        cand.append((nome, id_, v1, v0, ok))
    # linhas sem variação legível: aceitas só se a soma do mês bater com o "Total Comparável" ou com o consolidado
    if any(c[4] is None for c in cand):
        soma = sum(c[2] or 0 for c in cand)
        if not any(t_ and abs(soma / t_ - 1) < 0.0005 for t_ in (total, total_cons)):
            fora = [c[0] for c in cand if c[4] is None]
            avisos.append(f"soma {soma:.0f} x total comparável {total} / consolidado {total_cons}: sem conferência "
                          f"para {', '.join(fora)} — fora")
            cand = [c for c in cand if c[4] is not None]
    if desconhecidos:
        avisos.append("nomes não mapeados: " + ", ".join(dict.fromkeys(desconhecidos)))
    linhas = []
    for nome, id_, v1, v0, _ in cand:
        for ano, v, col in ((ano1, v1, "ano_corrente"), (ano0, v0, "ano_anterior")):
            if v:
                linhas.append({"nome_fonte": nome, "id_concessao": id_, "mes": f"{ano}-{mes:02d}-01",
                               "veic_eq_passeio": None, "veic_eq_comercial": None, "veic_eq": v * 1000,
                               "coluna": col, "ano_arquivo": ano1, "url": url, "obs": f"lido por {modo}"})
    return pd.DataFrame(linhas), avisos


def coletar_ecorodovias() -> pd.DataFrame:
    partes = []
    for doc in links_ecorodovias():
        try:
            r = requests.get(doc["url"], headers=UA, timeout=120)
            r.raise_for_status()
            if not r.content.startswith(b"%PDF"):
                continue
            txt, modo = _texto_pdf(r.content)
            d, avisos = ler_comunicado_ecorodovias(txt, doc["url"], modo, doc["data"])
            if modo == "texto" and d.empty:          # texto extraído com letras espaçadas: tenta o OCR
                txt, modo = _texto_pdf(r.content, forcar_ocr=True)
                d, avisos = ler_comunicado_ecorodovias(txt, doc["url"], modo, doc["data"])
            print(f"Ecorodovias {doc['data']}: {len(d)} linhas ({modo})" + (f"; {'; '.join(avisos)}" if avisos else ""))
            if len(d):
                d["publicado"] = doc["data"]
                partes.append(d)
        except Exception as e:  # noqa: BLE001
            print(f"erro em Ecorodovias {doc['data']}: {e}")
    if not partes:
        return pd.DataFrame()
    d = pd.concat(partes, ignore_index=True)
    # prioridade: coluna do ano corrente; depois o comunicado mais recente (revisões)
    d["prio"] = (d.coluna == "ano_corrente").astype(int).astype(str) + d.publicado
    d = d.sort_values("prio", ascending=False).drop_duplicates(["id_concessao", "mes"]).drop(columns=["prio", "publicado"])
    d["grupo"] = "Ecorodovias"
    d["fonte"] = "Ecorodovias RI — Comunicado ao Mercado (Desempenho Operacional)"
    d["obs"] = "Veículos equivalentes pagantes (sem abertura leves/pesados); " + d.obs
    return d


# ================================================================== Ecorodovias — trimestral (leves x pesados)
ECO_FUNDAMENTOS = "https://ri.ecorodovias.com.br/informacoes-aos-investidores/fundamentos-e-planilhas/"
# reserva, caso a página mude de formato (link lido em 09/12/2026; arquivo de 09/11/2026)
ECO_PLANILHA_RESERVA = ("https://api.mziq.com/mzfilemanager/v2/d/7c109ecb-88c9-441f-91cb-66a8db417120/"
                        "0620750a-7d52-1c98-f2ce-ff2a1387d2a7?origin=2")
_TRI = re.compile(r"^([1-4])T(\d{2})$")


def link_planilha_ecorodovias() -> str:
    """URL da planilha 'Dados Operacionais e Financeiros' na página Fundamentos e Planilhas (reserva: link fixo)."""
    try:
        html = requests.get(ECO_FUNDAMENTOS, headers=UA, timeout=60).text
        for m in re.finditer(r"Dados Operacionais e Financeiros", html, flags=re.I):
            trecho = html[m.start(): m.start() + 3000]
            h = re.search(r'href="(https://api\.mziq\.com/mzfilemanager/[^"]+)"', trecho)
            if h:
                return h.group(1).replace("&amp;", "&")
    except Exception as e:  # noqa: BLE001
        print(f"aviso: página Fundamentos e Planilhas da Ecorodovias indisponível ({e}); usando o link de reserva")
    return ECO_PLANILHA_RESERVA


def _bloco_eco(a) -> str | None:
    n = _norm(a)
    if n.startswith("pesados"):
        return "pesado"
    if n.startswith("leves"):
        return "leve"
    if n.startswith("trafego") and "equivalentes" in n:
        return "total"
    return None


def ler_operacional_ecorodovias(rows: list[list]) -> tuple[pd.DataFrame, list[str]]:
    """Aba 'Operational' (lista de linhas) -> uma linha por concessão x trimestre com pesados, leves e total (mil).

    Blocos: linha de título ('Tráfego/Veículos Equivalentes', 'Pesados / Heavy', 'Leves / Light') com os rótulos dos
    trimestres (1T98...3T26, com colunas anuais intercaladas), depois uma linha por concessão até 'Total'."""
    vals: dict[tuple[str, str], dict[str, float]] = {}
    nomes: dict[str, str] = {}
    avisos = []
    bloco, cols = None, {}
    for r in rows:
        if not r:
            continue
        a = r[0]
        b = _bloco_eco(a)
        if b and any(isinstance(x, str) and _TRI.match(x.strip()) for x in r[1:]):
            bloco = b
            cols = {}
            for j, x in enumerate(r[1:], start=1):
                m = _TRI.match(str(x).strip()) if x is not None else None
                if m:
                    ano = int(m.group(2))
                    cols[j] = f"{1900 + ano if ano >= 90 else 2000 + ano}Q{m.group(1)}"
            continue
        if bloco is None or a is None:
            continue
        nome = re.sub(r"[¹²³⁴⁵\*]|\d+$", "", str(a)).strip()
        if _norm(nome) == "total":
            bloco = None
            continue
        if not nome or _norm(nome).startswith(("traffic", "contrato")) or not _norm(nome).startswith("eco"):
            continue
        for j, tri in cols.items():
            v = r[j] if j < len(r) else None
            if isinstance(v, (int, float)):
                vals.setdefault((nome, tri), {})[bloco] = float(v)
                nomes[nome] = nome
    linhas = []
    for (nome, tri), v in vals.items():
        if not all(k in v for k in ("pesado", "leve", "total")) or v["total"] <= 0:
            continue
        if abs(v["pesado"] + v["leve"] - v["total"]) > 1:
            avisos.append(f"{nome} {tri}: pesados + leves ({v['pesado'] + v['leve']:.0f}) <> total ({v['total']:.0f})")
            continue
        linhas.append({"nome_fonte": nome, "trimestre": tri, "veic_eq_leve": v["leve"] * 1000,
                       "veic_eq_pesado": v["pesado"] * 1000, "veic_eq": v["total"] * 1000})
    return pd.DataFrame(linhas), avisos


def coletar_ecorodovias_trimestral() -> pd.DataFrame:
    url = link_planilha_ecorodovias()
    try:
        r = requests.get(url, headers=UA, timeout=900)      # servidor lento: ~1,7 MB podem levar minutos
        r.raise_for_status()
        if not r.content.startswith(b"PK"):
            print("Ecorodovias trimestral: arquivo não é xlsx")
            return pd.DataFrame()
        wb = load_workbook(io.BytesIO(r.content), data_only=True, read_only=True)
        ws = next((w for w in wb.worksheets if _norm(w.title).startswith("operational")), wb.worksheets[0])
        d, avisos = ler_operacional_ecorodovias([list(x) for x in ws.iter_rows(values_only=True)])
    except Exception as e:  # noqa: BLE001
        print(f"erro na planilha trimestral da Ecorodovias: {e}")
        return pd.DataFrame()
    for a in avisos:
        print("fora (não confere):", a)
    if d.empty:
        return d
    # "Ecovia" (Caminho do Mar, PR, encerrada em 2021) não é a "Ecovias" (Imigrantes): fica fora do mapa por semelhança
    d["id_concessao"] = d.nome_fonte.map(lambda s: "" if _norm(s) == "ecovia" else (_id_eco(s) or ""))
    fora = sorted(set(d.loc[d.id_concessao == "", "nome_fonte"]))
    if fora:
        print("Ecorodovias trimestral — nomes não mapeados (fora):", ", ".join(fora))
    d = d[d.id_concessao != ""].copy()
    dup = d.duplicated(["id_concessao", "trimestre"], keep=False)
    if dup.any():
        print("Ecorodovias trimestral — SPE x trimestre com mais de um nome (fora):",
              ", ".join(sorted(set(d.loc[dup, "nome_fonte"]))))
        d = d[~dup]
    d["grupo"] = "Ecorodovias"
    d["fonte"] = "Ecorodovias RI — Dados Operacionais e Financeiros (planilha trimestral)"
    d["url"] = url
    d["obs"] = "Veículos equivalentes pagantes; pesados convertidos por eixo conforme cada contrato"
    print(f"Ecorodovias trimestral: {len(d)} linhas, {d.id_concessao.nunique()} SPEs, até {d.trimestre.max()}")
    return d


def gravar_trimestral(d: pd.DataFrame) -> None:
    if d.empty:
        print("trimestral: nada coletado — arquivo anterior mantido")
        return
    cols = ["id_concessao", "nome_fonte", "grupo", "trimestre", "veic_eq_leve", "veic_eq_pesado", "veic_eq", "fonte",
            "url", "obs", "coletado_em"]
    d = d.assign(coletado_em=dt.date.today().isoformat())[cols].sort_values(["id_concessao", "trimestre"])
    if SAIDA_TRI.exists():
        ant = pd.read_csv(SAIDA_TRI, sep=";", dtype=str, keep_default_na=False)
        if list(ant.columns) == cols:
            ant = ant[~(ant.id_concessao + ant.trimestre).isin(set(d.id_concessao + d.trimestre))]
            if len(ant):
                d = pd.concat([d.astype(str), ant], ignore_index=True).sort_values(["id_concessao", "trimestre"])
            def _base(x: pd.DataFrame) -> pd.DataFrame:
                x = pd.read_csv(io.StringIO(x.to_csv(sep=";", index=False, float_format="%.1f")), sep=";")
                return x.drop(columns="coletado_em").sort_values(["id_concessao", "trimestre"]).reset_index(drop=True)
            if _base(pd.read_csv(SAIDA_TRI, sep=";")).equals(_base(d)):
                print("trimestral: sem mudança")
                return
    SAIDA_TRI.parent.mkdir(parents=True, exist_ok=True)
    d.to_csv(SAIDA_TRI, sep=";", index=False, float_format="%.1f")
    print(f"gravado {SAIDA_TRI} ({len(d)} linhas)")


# ================================================================== Triunfo — mensal (pagantes; passantes leves x pesados)
TRIUNFO_HOME = "https://www.triunfo.com/"
# reserva (link lido em 09/12/2026)
TRIUNFO_RESERVA = ("https://apicatalog.mziq.com/filemanager/v2/d/c544de26-0715-4600-99da-fca65b96d961/"
                   "befc5c2f-4637-1685-6efd-2fe5936c9149?origin=2")
TRIUNFO_IDS = {"concebra": "F-CONCEBRA", "concer": "F-CONCER", "concepa": "F-CONCEPA", "transbrasiliana": "F-TBRA"}


def link_triunfo() -> str:
    """URL da planilha 'Dados Operacionais' na home do RI da Triunfo (o link vem antes do texto, dentro do <a>)."""
    try:
        html = requests.get(TRIUNFO_HOME, headers=UA, timeout=60).text
        i = html.find("Dados Operacionais")
        if i > 0:
            hrefs = re.findall(r'href="(https://(?:apicatalog|api)\.mziq\.com/[^"]+)"', html[max(0, i - 1500): i])
            if hrefs:
                return hrefs[-1].replace("&amp;", "&")
    except Exception as e:  # noqa: BLE001
        print(f"aviso: home do RI da Triunfo indisponível ({e}); usando o link de reserva")
    return TRIUNFO_RESERVA


def _mes_excel(v) -> str | None:
    """Cabeçalho de mês da planilha (data ou número serial do Excel) -> 'AAAA-MM-01'."""
    if isinstance(v, (dt.datetime, dt.date)):
        return f"{v.year}-{v.month:02d}-01"
    if isinstance(v, (int, float)) and 20000 < v < 80000:
        d = dt.date(1899, 12, 30) + dt.timedelta(days=int(v))
        return f"{d.year}-{d.month:02d}-01"
    return None


def ler_planilha_triunfo(rows: list[list]) -> tuple[pd.DataFrame, list[str]]:
    """Aba 'Month' -> uma linha por concessão x mês: pagantes (total) e passantes leves/pesados (mil -> unidades)."""
    meses, bloco, cur = {}, None, None
    pag, pas = {}, {}
    for r in rows:
        if not r:
            continue
        a = _norm(r[0])
        if a == "empresa":
            meses = {j: m for j, v in enumerate(r) if j > 0 and (m := _mes_excel(v))}
            if len(set(meses.values())) < len(meses):
                print("Triunfo — aviso: mês repetido no cabeçalho (vale a coluna mais à direita)")
            continue
        if a.startswith("rodovias"):
            bloco = ("pag" if a == "rodoviasveiculosequivalentespagantes" else
                     "pas" if a == "rodoviasveiculosequivalentespassantes" else None)
            cur = None
            continue
        if a.startswith(("energia", "portos", "viracopos", "variacao")):
            break                       # fim dos volumes de rodovias; depois vêm outros negócios e as variações %
        if bloco is None or not meses:
            continue
        if a in TRIUNFO_IDS:
            cur = a
            alvo = pag if bloco == "pag" else pas
            for j, m in meses.items():
                v = r[j] if j < len(r) else None
                if isinstance(v, (int, float)):
                    alvo.setdefault((cur, m), {})["total"] = float(v)
            continue
        if a not in ("veiculopesado", "veiculoleve"):
            cur = None                                   # concessão fora do cadastro (ex.: Econorte)
            continue
        if bloco == "pas" and cur:
            for j, m in meses.items():
                v = r[j] if j < len(r) else None
                if isinstance(v, (int, float)):
                    pas.setdefault((cur, m), {})["pesado" if a == "veiculopesado" else "leve"] = float(v)
    linhas, avisos = [], []
    for (spe, m), v in pag.items():
        if v.get("total", 0) <= 0:
            continue
        p = pas.get((spe, m), {})
        leve = pesado = None
        if all(k in p for k in ("total", "leve", "pesado")) and p["total"] > 0:
            if abs(p["leve"] + p["pesado"] - p["total"]) <= 1 and min(p["leve"], p["pesado"]) >= 0:
                leve, pesado = p["leve"] * 1000, p["pesado"] * 1000
            else:
                avisos.append(f"{spe} {m}: passantes leve + pesado <> total (abertura fora)")
        linhas.append({"nome_fonte": spe.capitalize(), "id_concessao": TRIUNFO_IDS[spe], "mes": m,
                       "veic_eq_passeio": leve, "veic_eq_comercial": pesado, "veic_eq": v["total"] * 1000})
    return pd.DataFrame(linhas), avisos


def coletar_triunfo() -> pd.DataFrame:
    url = link_triunfo()
    try:
        r = requests.get(url, headers=UA, timeout=600)
        r.raise_for_status()
        if not r.content.startswith(b"PK"):
            print("Triunfo: arquivo não é xlsx")
            return pd.DataFrame()
        wb = load_workbook(io.BytesIO(r.content), data_only=True, read_only=True)
        ws = next((w for w in wb.worksheets if _norm(w.title) == "month"), None)
        if ws is None:
            print("Triunfo: aba 'Month' não encontrada")
            return pd.DataFrame()
        d, avisos = ler_planilha_triunfo([list(x) for x in ws.iter_rows(values_only=True)])
    except Exception as e:  # noqa: BLE001
        print(f"erro na planilha da Triunfo: {e}")
        return pd.DataFrame()
    for a in avisos[:20]:
        print("Triunfo — fora:", a)
    if d.empty:
        return d
    d["grupo"] = "Triunfo"
    d["fonte"] = "Triunfo RI — Dados Operacionais (planilha mensal)"
    d["coluna"] = ""
    d["ano_arquivo"] = ""
    d["url"] = url
    d["obs"] = ("Total = veículos equivalentes pagantes; leves e pesados = veículos equivalentes passantes (base "
                "diferente do total)")
    print(f"Triunfo: {len(d)} linhas, {d.id_concessao.nunique()} SPEs, até {d.mes.max()}")
    return d


# ================================================================== Arteris — trimestral (total x % pesados/leves)
ARTERIS_EMPRESA = "40bb053e-2412-4a1c-b417-f9bb9cd532d6"
ARTERIS_RESERVA = ("https://api.mziq.com/mzfilemanager/v2/d/40bb053e-2412-4a1c-b417-f9bb9cd532d6/"
                   "f0c6e06b-3424-3fd8-df3e-89f6c502335c?origin=2")      # arquivo de 01/12/2026
ARTERIS_IDS = {"fluminense": "F-AFL", "litoralsul": "F-ALS", "planaltosul": "F-APS", "regisbittencourt": "F-ARB",
               "fernaodias": "F-AFD", "intervias": "S-L06", "viapaulista": "S-L29"}


def link_arteris() -> str:
    """Planilha mais recente da categoria 'fundamentos_planilhas' no file manager do RI da Arteris."""
    api = f"https://apicatalog.mziq.com/filemanager/company/{ARTERIS_EMPRESA}/filter/categories/year/meta"
    docs = []
    for ano in (dt.date.today().year, dt.date.today().year - 1):
        try:
            r = requests.post(api, json={"year": str(ano), "categories": ["fundamentos_planilhas"], "language": "pt_BR",
                                         "published": True}, headers=UA, timeout=60)
            dados = r.json().get("data") or []
            dados = dados.get("document_metas", dados) if isinstance(dados, dict) else dados
            docs += [d for d in dados if "operaciona" in _norm(d.get("file_title", ""))]
        except Exception as e:  # noqa: BLE001
            print(f"aviso: lista de planilhas da Arteris {ano} indisponível ({e})")
    docs = [d for d in docs if d.get("file_url") or d.get("permalink")]
    if docs:
        d = max(docs, key=lambda x: x.get("file_date") or "")
        return d.get("file_url") or d.get("permalink")
    return ARTERIS_RESERVA


def ler_operacional_arteris(rows: list[list]) -> tuple[pd.DataFrame, list[str]]:
    """Aba 'Operacional' -> concessão x trimestre: total (mil) e participação de pesados/leves -> volumes."""
    tot, shr = {}, {}
    bloco, cols, cur = None, {}, None
    for r in rows:
        if not r:
            continue
        a = _norm(r[0])
        rot = [(j, _TRI.match(str(x).strip())) for j, x in enumerate(r) if j > 0 and isinstance(x, str)]
        rot = {j: m for j, m in rot if m}
        if rot and (a.startswith("veiculosequivalentes") or a.startswith("composicaotrafego")):
            bloco = "tot" if a.startswith("veiculosequivalentes") else "shr"
            cols = {j: f"{2000 + int(m.group(2))}Q{m.group(1)}" for j, m in rot.items()}
            cur = None
            continue
        if a.startswith(("tarifamedia", "averagetariff")):
            bloco = None
            continue
        if bloco is None or not a:
            continue
        if a in ARTERIS_IDS:
            cur = a
            if bloco == "tot":
                for j, tri in cols.items():
                    v = r[j] if j < len(r) else None
                    if isinstance(v, (int, float)):
                        tot[(a, tri)] = float(v)
            continue
        if bloco == "shr" and cur and a in ("pesados", "leves"):
            for j, tri in cols.items():
                v = r[j] if j < len(r) else None
                if isinstance(v, (int, float)):
                    shr.setdefault((cur, tri), {})[a] = float(v)
        elif bloco == "shr" and a not in ("pesados", "leves"):
            cur = None                                   # concessão fora do cadastro ou subtotal
    linhas, avisos = [], []
    for (spe, tri), t in tot.items():
        s = shr.get((spe, tri), {})
        if t <= 0 or not all(k in s for k in ("pesados", "leves")):
            continue
        if abs(s["pesados"] + s["leves"] - 1) > 0.01 or min(s["pesados"], s["leves"]) < 0:
            avisos.append(f"{spe} {tri}: pesados + leves = {s['pesados'] + s['leves']:.3f}")
            continue
        linhas.append({"nome_fonte": spe, "id_concessao": ARTERIS_IDS[spe], "trimestre": tri,
                       "veic_eq_leve": t * s["leves"] * 1000, "veic_eq_pesado": t * s["pesados"] * 1000,
                       "veic_eq": t * 1000})
    return pd.DataFrame(linhas), avisos


def coletar_arteris_trimestral() -> pd.DataFrame:
    url = link_arteris()
    try:
        r = requests.get(url, headers=UA, timeout=900)
        r.raise_for_status()
        if not r.content.startswith(b"PK"):
            print("Arteris: arquivo não é xlsx")
            return pd.DataFrame()
        wb = load_workbook(io.BytesIO(r.content), data_only=True, read_only=True)
        ws = next((w for w in wb.worksheets if _norm(w.title).startswith("operacional")), None)
        if ws is None:
            print("Arteris: aba 'Operacional' não encontrada")
            return pd.DataFrame()
        d, avisos = ler_operacional_arteris([list(x) for x in ws.iter_rows(values_only=True)])
    except Exception as e:  # noqa: BLE001
        print(f"erro na planilha da Arteris: {e}")
        return pd.DataFrame()
    for a in avisos:
        print("Arteris — fora:", a)
    if d.empty:
        return d
    d["grupo"] = "Arteris"
    d["fonte"] = "Arteris RI — Dados Operacionais e Financeiros (planilha trimestral)"
    d["url"] = url
    d["obs"] = "Leves e pesados = total x participação % divulgada (cálculo próprio)"
    print(f"Arteris trimestral: {len(d)} linhas, {d.id_concessao.nunique()} SPEs, até {d.trimestre.max()}")
    return d


def main() -> int:
    tri = [p for p in (coletar_ecorodovias_trimestral(), coletar_arteris_trimestral()) if len(p)]
    gravar_trimestral(pd.concat(tri, ignore_index=True) if tri else pd.DataFrame())
    partes = [p for p in (coletar_motiva(), coletar_ecorodovias(), coletar_triunfo()) if len(p)]
    d = pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()
    if d.empty:
        print("nada coletado — arquivo anterior mantido")
        return 0 if SAIDA.exists() else 1
    d["coletado_em"] = dt.date.today().isoformat()
    cols = ["id_concessao", "nome_fonte", "grupo", "mes", "veic_eq_passeio", "veic_eq_comercial", "veic_eq", "fonte",
            "coluna", "ano_arquivo", "url", "obs", "coletado_em"]
    d = d[cols].sort_values(["id_concessao", "mes"])
    if SAIDA.exists():            # não apaga histórico que saiu do RI (ex.: planilha antiga retirada)
        ant = pd.read_csv(SAIDA, sep=";", dtype=str, keep_default_na=False)
        ant = ant[~(ant.id_concessao + ant.mes).isin(set(d.id_concessao + d.mes))]
        if len(ant):
            d = pd.concat([d.astype(str), ant[cols]], ignore_index=True).sort_values(["id_concessao", "mes"])
        # sem mudança nos números: não regrava (a data de coleta não gera commit)
        def _base(x: pd.DataFrame) -> pd.DataFrame:
            x = pd.read_csv(io.StringIO(x.to_csv(sep=";", index=False, float_format="%.1f")), sep=";")
            return x.drop(columns="coletado_em").sort_values(["id_concessao", "mes"]).reset_index(drop=True)
        velho = pd.read_csv(SAIDA, sep=";")
        if list(velho.columns) == cols and _base(velho).equals(_base(d)):
            print("sem mudança")
            return 0
    SAIDA.parent.mkdir(parents=True, exist_ok=True)
    d.to_csv(SAIDA, sep=";", index=False, float_format="%.1f")
    print(f"gravado {SAIDA} ({len(d)} linhas; {d.id_concessao.nunique()} SPEs; até {d.mes.max()})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
