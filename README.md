# BR Toll Roads Fin Data

App Streamlit público do Price Discovery para concessões rodoviárias brasileiras (federais/ANTT, SP/ARTESP, MG/Artemig,
MS/AGEMS e RS/AGERGS).

AGEMS e AGERGS não publicam tráfego em dados abertos: as SPEs de MS (Way 306, Way 112, Caminhos da Celulose) e do RS
(Rota de Santa Maria, Caminhos da Serra Gaúcha) entram com cadastro, prazos, acionistas e financeiro da CVM; o tráfego
delas vem de `cadastro/trafego_curadoria.csv` do coletor, quando preenchido.

Abas: visão geral e mapa (legenda por grupo; consolidado de tráfego, receita e EBITDA ajustados, capex, capex de
manutenção, dívida bruta/líquida e custo da dívida com spread sobre o soberano), operacional por SPE (tráfego vs PIB,
financeiro ajustado vs PIB nominal/IPCA/dólar, prazos e ciclo, capex por veículo equivalente e por km, ICSD, DL/EBITDA
com e sem IFRS 16, estrutura societária e peso no grupo), comparar SPEs (ranking por indicador), Juros (ETTJ) e Macro.

Dados: coletor público `pricediscoveryblog-ops/coletor-concessoes` (branches `dados` e `dados-financeiro`, cadastro na
`main`) e séries de juros/macro do Price Discovery Scanning (`pricediscoveryblog-ops/universo-setorial`, `saidas/`).
`macro_aba.py` é cópia do módulo do Price Discovery Scanning. Métricas calculadas no app são cálculo próprio.

Mapa (traçado das rodovias): `geo/tracados.geojson`, gerado por `scripts/gerar_tracados.py` e atualizado pelo workflow
`.github/workflows/tracados.yml` (semanal, manual ou ao mudar o script). Federais: km inicial/final dos trechos concedidos
da ANTT (dataset `trecho-concedido`, via coletor) cortados sobre a geometria do SNV do DNIT (padrão: SNV 202604A,
espelho público `lucaasmeiraf/snv-geojson`; `SNV_URL` troca a fonte). Lotes do PR: rodovias estaduais delegadas (PR-xxx)
pelos km da ANTT sobre o SRE do DER-PR (WFS `der:sistema_rodoviario_lin_p31982` do GeoServer do Paraná, cópia de reserva
em `geo/der_pr_trechos.geojson`); contornos/acessos/travessias pelos segmentos auxiliares do SNV. SP: KMZ por lote do dataset `malha-rodoviaria` da
ARTESP. Contratos federais encerrados e BRs delegadas a MG: critérios em `geo/complementos_tracados.csv` (cálculo próprio).
MS (AGEMS): estaduais pelos km do SRE/2024 da AGESUL (ArcGIS Server do Governo de MS, `AGESUL/SRE_2024`) e BRs
delegadas pelo SNV, trechos de cada contrato em `geo/complementos_tracados.csv` (base `agesul`); cópia de reserva em
`geo/agesul_ms_trechos.geojson`. RS (AGERGS): camada `DAER/Rodovias_concedidas_no_RS` da IEDE-RS, que já atribui cada
segmento à concessionária (SACYR = Rota de Santa Maria, CSG = Caminhos da Serra Gaúcha); cópia em
`geo/daer_rs_concedidas.geojson`.
Pipeline de leilões (novas concessões, no mapa da Visão geral): cadastro em `geo/pipeline_leiloes.csv` (ANTT — página
"Rodovias > Novos projetos de concessão", grupos "Editais" = **pipeline edital**, com data de leilão, e "Estudos em
andamento" = **pipeline estudo**, sem data; otimizações contratuais ficam fora; ARTESP — projetos qualificados do PPI-SP
da SPI-SP, eixo Rodovias). Traçado em `geo/pipeline.geojson`, gerado por `scripts/gerar_pipeline.py` (workflow
`.github/workflows/pipeline.yml`, semanal, manual ou ao mudar o cadastro): federais pelos km de
`geo/pipeline_trechos.csv` sobre o SNV/DNIT; Polo Goiânia (GO) e Circuito das Águas (SP) pelo OpenStreetMap (traçado
preliminar). O mesmo workflow lê a página da ANTT e grava `geo/pipeline_monitor.json`; o app avisa quando a página
tem projeto novo, que mudou de grupo ou que saiu (leiloado) e o cadastro precisa ser atualizado.

Ainda sem traçado: lotes antigos da ARTESP sem KMZ (TEBE, Triângulo do Sol, ViaOeste).
