# BR Toll Roads Fin Data

App Streamlit público para concessões rodoviárias brasileiras (federais/ANTT, SP/ARTESP, MG/Artemig,
MS/AGEMS e RS/AGERGS).

AGEMS e AGERGS não publicam tráfego em dados abertos: as SPEs de MS (Way 306, Way 112, Caminhos da Celulose) e do RS
(Rota de Santa Maria, Caminhos da Serra Gaúcha) entram com cadastro, prazos, acionistas e financeiro da CVM; o tráfego
delas vem de `cadastro/trafego_curadoria.csv` do coletor, quando preenchido.

Abas: visão geral e mapa (pipeline de leilões; legenda por grupo; consolidado de tráfego, receita e EBITDA ajustados, capex, capex de
manutenção, dívida bruta/líquida e custo da dívida com spread sobre o soberano), pipeline — financeiro (capex, opex, receita e tráfego dos estudos dos leilões), operacional por SPE (tráfego vs PIB,
financeiro ajustado vs PIB nominal/IPCA/dólar, prazos e ciclo, capex por veículo equivalente e por km, ICSD, DL/EBITDA
com e sem IFRS 16, estrutura societária e peso no grupo), comparar SPEs (ranking por indicador), Juros (ETTJ), Macro e
Manual do usuário (`manual_aba.py`: uso de cada aba, fórmulas dos indicadores e fonte de cada informação).

Dados: coletor público `pricediscoveryblog-ops/coletor-concessoes` (branches `dados` e `dados-financeiro`, cadastro na
`main`) e séries de juros/macro de `pricediscoveryblog-ops/universo-setorial` (`saidas/`). Métricas calculadas no app são cálculo próprio.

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

Aba "Pipeline — financeiro" (`pipeline_fin.py`): capex, opex, receita e tráfego previstos nos estudos de cada leilão do
pipeline (novas concessões e otimizações contratuais ainda não leiloadas), com filtros de agência, status (edital/estudo),
tipo (nova/otimização), região e projeto. Dados em `pipeline/`:
- `financeiro_resumo.csv`: totais publicados nas páginas dos projetos (ANTT, SPI-SP; otimizações em estudo pela carteira
  do Ministério dos Transportes), com data-base e fonte.
- `mef_anual.csv` / `mef_meta.csv`: séries anuais do Modelo Econômico-Financeiro de referência (MEF) de cada projeto, lidas
  do data room público da ANTT (SharePoint, pasta compartilhada de cada projeto) no navegador: modelo "Lotes Rodoviários"
  (aba FluxoCaixa + CronFinanAtivos) ou modelo Infra S.A. (aba FS/1.1 FS + Tráfego/2.1 Receita), linhas achadas pelo
  rótulo; R$ milhões a preços da data-base do estudo, por ano de concessão. Atualizar quando sair MEF novo (pós-AP/edital).
A aba também calcula (cálculo próprio) o IR/CSLL desalavancado — EBIT = EBITDA − D&A (D&A modelada do MEF, série
`da`, ou estimada linear sobre o capex nominal até o fim do prazo), alíquota de 34% (ou 15,25% com redução SUDAM/SUDENE,
opcional), compensação de prejuízo limitada a 30% do lucro, em termos nominais —, o FCFF (EBITDA − IR − capex) e o furo de
caixa (mínimo do FCFF acumulado), o payback e a TIR real do FCFF para comparar com a do estudo. Botão Real/Nominal: real
a preços de um mês escolhido (último IPCA, dezembros anteriores ou, com um projeto só, a data-base do estudo).
Cálculo próprio: ano civil = ano 1 presumido + ano de concessão − 1 (edital: ano seguinte ao leilão; estudo: ano escolhido
na aba), preços de hoje pelo IPCA, nominal com IPCA realizado + Focus + IPCA de longo prazo, rateio regional pela extensão
do traçado em cada UF.

Ainda sem traçado: lotes antigos da ARTESP sem KMZ (TEBE, Triângulo do Sol, ViaOeste).

## Resultados dos leilões (workflow `resultados-leiloes`)

`scripts/coletar_resultados.py` roda duas vezes por dia. Para cada lote de `geo/pipeline_leiloes.csv` (e de
`geo/leiloes_historico.csv`) com data de leilão já passada (a partir de D+1), lê as atas da Comissão de Outorga /
Comissão de Processo Competitivo na página do projeto na ANTT (proposta escrita de cada proponente, viva-voz, vencedor,
aporte; inabilitação na ata de julgamento) e as notícias de leilões da B3. Grava `geo/resultados_leiloes.csv`,
`geo/resultados_propostas.csv` e `geo/resultados_log.json`. Lote com leilão realizado sai do pipeline no app (mapa,
tabela e aba Pipeline — financeiro) e aparece na aba "Resultados dos leilões". Correções manuais:
`geo/resultados_curadoria.csv` (campos não vazios substituem o automático) e `geo/resultados_propostas_curadoria.csv`
(substitui todas as propostas do lote).

## Tráfego divulgado pelas concessionárias (workflow `trafego-divulgado`)

`scripts/coletar_trafego_concessionarias.py` (semanal e manual) lê no RI da Motiva a página "Dados e Movimentação nas
Concessões" e as planilhas "Movimentação Mensal" (veículos equivalentes por concessão, passeio e comercial; desde
07/2022) e, no RI da Ecorodovias, os PDFs "Comunicado ao Mercado – Desempenho Operacional" (veículos equivalentes
pagantes por concessão; lista pela API do file manager MZIQ; texto via pdfplumber ou OCR com tesseract, conferido com
a variação impressa e o "Total Comparável") e grava `trafego_divulgado/trafego_concessionarias.csv` (uma linha por SPE x mês, ligada ao cadastro por
`id_concessao`). Na aba "Operacional por SPE" (`trafego_divulgado.py`): seletor da fonte do tráfego (agência ou
concessionária) e a seção "Concessionária × agência reguladora" (conciliação, decomposição da série da agência,
diferenças metodológicas). Outros grupos entram acrescentando um coletor no mesmo script e no mesmo formato.
