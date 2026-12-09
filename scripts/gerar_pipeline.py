"""Gera geo/pipeline.geojson: traçado preliminar dos leilões de NOVAS concessões (pipeline), para o mapa do app.

Cadastro (curadoria, fontes públicas):
- geo/pipeline_leiloes.csv — um lote por linha: órgão (ANTT / ARTESP), nome, status (`edital` = edital publicado,
  com data de leilão; `estudo` = estudos em andamento, sem data), data do leilão, situação e link da fonte.
  ANTT: página "Rodovias > Novos projetos de concessão" (grupos "Editais" e "Estudos em andamento"; as otimizações
  contratuais ficam fora). ARTESP: carteira de projetos qualificados da SPI-SP (PPI-SP), eixo Rodovias.
- geo/pipeline_trechos.csv — critério de traçado de cada lote:
  `snv`    = km inicial/final cortados sobre o SNV/DNIT (mesma base do mapa das concessões vigentes). Os km vêm da
             página da ANTT quando publicados; senão, das descrições de local do SNV que batem com os pontos inicial e
             final da ANTT (cálculo próprio).
  `osm`    = rodovias estaduais sem base oficial aberta com km (Polo Goiânia): vias do OpenStreetMap com a `ref` da
             rodovia, recortadas na caixa (bbox = lat_sul,lon_oeste,lat_norte,lon_leste) entre os pontos do projeto.
  `concessao` = otimização contratual: copia o traçado do contrato vigente (coluna `rodovia` = id do cadastro).
  `osm-sp` = lote da ARTESP sem km publicados (Circuito das Águas): vias do OpenStreetMap com as refs citadas pela
             SPI dentro da caixa da região, descontados os trechos já concedidos no mapa (geo/tracados.geojson).
  Os traçados `osm`/`osm-sp` são preliminares e assim aparecem no app.

Monitoramento: lê a página da ANTT e grava em geo/pipeline_monitor.json os projetos listados em "Editais" e
"Estudos em andamento"; o app avisa quando a página tem projeto que não está no cadastro (ou mudou de grupo).

Uso:  python scripts/gerar_pipeline.py [--snv caminho_ou_url] [--sem-osm]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from shapely.geometry import LineString, MultiLineString, shape
from shapely.ops import linemerge, unary_union

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gerar_tracados import SNV, TOL, URL_SNV, baixar, br_num, feature  # noqa: E402

RAIZ = Path(__file__).resolve().parents[1]
LEILOES = RAIZ / "geo" / "pipeline_leiloes.csv"
TRECHOS = RAIZ / "geo" / "pipeline_trechos.csv"
TRACADOS = RAIZ / "geo" / "tracados.geojson"
SAIDA = RAIZ / "geo" / "pipeline.geojson"
MONITOR = RAIZ / "geo" / "pipeline_monitor.json"
URL_ANTT = "https://www.gov.br/antt/pt-br/assuntos/rodovias/novos-projetos-em-rodovias"
GRUPOS_ANTT = {"editais": "edital", "estudos em andamento": "estudo"}


def bbox(txt: str) -> tuple[float, float, float, float]:
    s, w, n, e = (float(v) for v in txt.split(","))
    return s, w, n, e


UA_OSM = "price-discovery-br-toll-roads/1.0 (github.com/pricediscoveryblog-ops/br-toll-roads-fin-data)"
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter",
            "https://maps.mail.ru/osm/tools/overpass/api/interpreter"]


def overpass(pedidos: list[tuple[list[str], tuple]], log: list) -> list[dict]:
    """Uma única consulta ao Overpass com todas as (refs, caixa) — os servidores públicos limitam a frequência."""
    partes = []
    for refs, (s, w, n, e) in pedidos:
        nomes = [r[5:] for r in refs if r.startswith("nome:")]   # "nome:Rodoanel" = via pelo nome (sem ref no OSM)
        refs = [r for r in refs if not r.startswith("nome:")]
        if refs:
            rx = "|".join(refs)  # só letras, dígitos e hífen (sem escapes: a string do Overpass não aceita "\-")
            partes.append(f'way["highway"]["ref"~"(^|[; ])({rx})([; ]|$)"]({s},{w},{n},{e});')
        for nm in nomes:
            partes.append(f'way["highway"]["name"~"{nm}",i]({s},{w},{n},{e});')
    q = "[out:json][timeout:240];(" + "".join(partes) + ");out geom;"
    for tentativa in range(2):
        for url in OVERPASS:
            try:
                req = urllib.request.Request(url, data=("data=" + urllib.parse.quote(q)).encode(),
                                             headers={"User-Agent": UA_OSM, "Accept": "application/json",
                                                      "Content-Type": "application/x-www-form-urlencoded"})
                with urllib.request.urlopen(req, timeout=300) as r:
                    els = json.loads(r.read()).get("elements", [])
                log.append(f"Overpass ok ({url}): {len(els)} vias")
                return els
            except Exception as ex:  # noqa: BLE001
                log.append(f"Overpass falhou ({url}, tentativa {tentativa + 1}): {ex}")
                time.sleep(20)
    return []


def linhas_osm(elems: list[dict], ref: str, caixa: tuple, recorte=None) -> list[LineString]:
    s, w, n, e = caixa
    out = []
    for el in elems:
        tags = el.get("tags", {})
        refs = [r.strip().upper() for r in str(tags.get("ref", "")).split(";")]
        if ref.startswith("nome:"):
            ok = ref[5:].lower() in str(tags.get("name", "")).lower()
        else:
            ok = ref.upper() in refs
        if not ok or len(el.get("geometry", [])) < 2:
            continue
        ln = LineString([(p["lon"], p["lat"]) for p in el["geometry"]])
        g = ln.intersection(shape({"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}))
        if recorte is not None and not g.is_empty:
            g = g.difference(recorte)
        for p in ([g] if g.geom_type == "LineString" else list(getattr(g, "geoms", []))):
            if p.geom_type == "LineString" and not p.is_empty:
                out.append(p)
    if not out:
        return []
    m = linemerge(MultiLineString(out))
    partes = [m] if m.geom_type == "LineString" else list(m.geoms)
    # descarta restos curtos (pistas paralelas, alças): < ~1 km
    return [p.simplify(TOL) for p in partes if p.length > 0.009]


def concedidas() -> object | None:
    """Faixa de ~400 m em torno dos traçados das concessões vigentes (para não repetir trecho já concedido)."""
    try:
        g = json.loads(TRACADOS.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    linhas = [LineString(c) for f in g["features"] for c in f["geometry"]["coordinates"] if len(c) >= 2]
    return unary_union([ln.buffer(0.004) for ln in linhas]) if linhas else None


def monitor_antt(log: list) -> dict:
    """Projetos listados nos grupos 'Editais' e 'Estudos em andamento' da página da ANTT (slug do link -> grupo)."""
    try:
        html = baixar(URL_ANTT, timeout=60).decode("utf-8", "ignore")
    except Exception as ex:  # noqa: BLE001
        log.append(f"página da ANTT indisponível: {ex}")
        return {}
    achados = {}
    partes = re.split(r"<h2[^>]*>(.*?)</h2>", html, flags=re.S | re.I)
    for i in range(1, len(partes) - 1, 2):
        titulo = re.sub(r"<[^>]+>|\s+", " ", partes[i]).strip().lower()
        grupo = GRUPOS_ANTT.get(titulo)
        if not grupo:
            continue
        for href, txt in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', partes[i + 1], flags=re.S | re.I):
            if "novos-projetos-em-rodovias/" not in href:
                continue
            slug = urllib.parse.unquote(href.split("novos-projetos-em-rodovias/")[1].split("/")[0]).strip()
            nome = re.sub(r"<[^>]+>|\s+", " ", txt).strip()
            if slug and nome:
                achados[slug] = {"nome": nome, "grupo": grupo, "url": href}
    if not achados:
        log.append("página da ANTT lida, mas sem os grupos 'Editais'/'Estudos em andamento' (layout mudou?)")
    return achados


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snv", default=URL_SNV)
    ap.add_argument("--sem-osm", action="store_true")
    args = ap.parse_args()
    log: list[str] = []
    lei = pd.read_csv(LEILOES, sep=";", dtype=str, keep_default_na=False)
    tr = pd.read_csv(TRECHOS, sep=";", dtype=str, keep_default_na=False)
    snv = SNV(json.loads(baixar(args.snv, timeout=600)))
    fonte_snv = f"SNV {snv.versao} (DNIT)"
    feats = []
    for r in tr[tr.base.eq("snv")].itertuples():
        br, ki, kf = br_num(r.rodovia), float(r.km_ini), float(r.km_fim)
        linhas = [ln.simplify(TOL) for ln in snv.trecho(br, r.uf, ki, kf)]
        if not linhas:
            log.append(f"sem geometria SNV: {r.id_pipeline} {r.rodovia}/{r.uf} km {ki}-{kf}")
            continue
        f = feature(r.id_pipeline, f"BR-{br}", r.uf, ki, kf, linhas, f"{fonte_snv}; critério: {r.criterio}")
        f["properties"]["preliminar"] = False
        feats.append(f)
    # otimizações contratuais: o traçado é o do contrato vigente (geo/tracados.geojson)
    conc = tr[tr.base.eq("concessao")]
    if len(conc):
        try:
            vig = json.loads(TRACADOS.read_text(encoding="utf-8"))["features"]
        except Exception:  # noqa: BLE001
            vig = []
        for r in conc.itertuples():
            achou = [f for f in vig if f["properties"]["id_concessao"] == r.rodovia]
            if not achou:
                log.append(f"sem traçado do contrato vigente: {r.id_pipeline} {r.rodovia}")
            for f in achou:
                p = dict(f["properties"], id_concessao=r.id_pipeline, preliminar=False,
                         fonte=f"{f['properties'].get('fonte', '')}; critério: {r.criterio}")
                feats.append({"type": "Feature", "properties": p, "geometry": f["geometry"]})
    if not args.sem_osm:
        osm = tr[tr.base.isin(["osm", "osm-sp"])]
        pedidos = [([x.strip() for x in r.rodovia.split("|")], bbox(r.bbox)) for r in osm.itertuples()]
        elems = overpass(pedidos, log) if pedidos else []
        recorte = concedidas() if osm.base.eq("osm-sp").any() else None
        for r, (refs, caixa) in zip(osm.itertuples(), pedidos):
            for ref in refs:
                linhas = linhas_osm(elems, ref, caixa, recorte if r.base == "osm-sp" else None)
                if not linhas:
                    brutas = linhas_osm(elems, ref, caixa, None)   # diagnóstico: sem o desconto dos já concedidos
                    log.append(f"sem geometria OSM: {r.id_pipeline} {ref} (sem desconto: {len(brutas)} linhas)")
                    continue
                f = feature(r.id_pipeline, ref.replace("nome:", ""), r.uf, None, None, linhas,
                            f"OpenStreetMap (© colaboradores do OSM, ODbL); critério: {r.criterio}")
                f["properties"]["preliminar"] = True
                feats.append(f)
    SAIDA.write_text(json.dumps({"type": "FeatureCollection", "snv": snv.versao,
                                 "gerado_em": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "features": feats},
                                ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    mon = monitor_antt(log)
    if mon:  # só regrava o monitor quando a página foi lida (senão mantém a última leitura boa)
        MONITOR.write_text(json.dumps({"lido_em": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "url": URL_ANTT,
                                       "projetos": mon}, ensure_ascii=False, indent=1), encoding="utf-8")
    ids = sorted({f["properties"]["id_concessao"] for f in feats})
    print(f"{len(feats)} trechos, {len(ids)} lotes, {SAIDA.stat().st_size / 1e3:.0f} kB -> {SAIDA}")
    print("Sem traçado:", ", ".join(sorted(set(lei.id_pipeline) - set(ids))) or "nenhum")
    print("\n".join(log))


if __name__ == "__main__":
    sys.exit(main())
