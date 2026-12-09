"""Tráfego mensal divulgado ao mercado pelas próprias concessionárias (fonte: RI do grupo), por SPE.

Hoje: Motiva (ex-CCR). A página "Dados e Movimentação nas Concessões" do RI publica, no 7º dia útil de cada mês,
uma planilha por ano ("Movimentação Mensal") com os veículos equivalentes (mil) de cada concessão, abertos em passeio e
comercial, no mês do ano corrente e no mesmo mês do ano anterior.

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

import pandas as pd
import requests
from openpyxl import load_workbook

RAIZ = Path(__file__).resolve().parents[1]
SAIDA = RAIZ / "trafego_divulgado" / "trafego_concessionarias.csv"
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


def main() -> int:
    d = coletar_motiva()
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
        # data de coleta só muda se o número mudou
        velho = pd.read_csv(SAIDA, sep=";", dtype=str, keep_default_na=False)
        if len(velho) == len(d):
            a_ = velho.drop(columns="coletado_em").reset_index(drop=True)
            b_ = d.astype(str).drop(columns="coletado_em").reset_index(drop=True)
            for c in ("veic_eq_passeio", "veic_eq_comercial", "veic_eq"):
                a_[c] = pd.to_numeric(a_[c]).round(3)
                b_[c] = pd.to_numeric(b_[c]).round(3)
            if a_.astype(str).equals(b_.astype(str)):
                print("sem mudança")
                return 0
    SAIDA.parent.mkdir(parents=True, exist_ok=True)
    d.to_csv(SAIDA, sep=";", index=False, float_format="%.1f")
    print(f"gravado {SAIDA} ({len(d)} linhas; {d.id_concessao.nunique()} SPEs; até {d.mes.max()})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
