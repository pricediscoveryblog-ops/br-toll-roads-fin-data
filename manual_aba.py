"""manual_aba.py — aba "Manual do usuário" do BR Toll Roads Fin Data.

Manual de uso (o que cada aba mostra, como usar os controles e que análises dá para fazer) e, no fim, a metodologia:
fórmulas dos indicadores e a fonte de cada informação.
Texto em raw strings: "R\\$" evita que o Streamlit leia pares de "$" como LaTeX.
"""

INTRO = r"""
O **BR Toll Roads Fin Data** reúne, em um só lugar, dados públicos de tráfego, financeiro, dívida, prazos contratuais e
estrutura societária das SPEs de concessões rodoviárias brasileiras — federais (ANTT, incluindo os lotes do Paraná),
São Paulo (ARTESP), Minas Gerais (Agência Minas/Artemig), Mato Grosso do Sul (AGEMS), Rio Grande do Sul (AGERGS), Mato Grosso (AGER-MT) e Piauí (ARSEPI) —,
além do pipeline de novos leilões, curvas de juros e indicadores macro.

**Como ler este manual.** Cada aba tem três blocos: *o que mostra*, *como usar* (controles) e *análises possíveis*.
A seção **Metodologia**, no fim da página, traz as fórmulas de cada indicador e a fonte de cada informação.
Tudo o que está marcado como **cálculo próprio** no app é uma métrica calculada aqui, não um número divulgado pela empresa
ou pelo regulador.
"""

BARRA = r"""
Os filtros da barra lateral valem para **todas as abas**.

| Controle | O que faz |
|---|---|
| **Mês de referência do tráfego** | Último mês da janela de 12 meses (LTM) do tráfego. Meses posteriores ficam fora. Mostra quantas SPEs têm série até aquele mês. Escolha um fim de trimestre (mar/jun/set/dez) para casar o tráfego com o LTM dos ITRs da CVM. |
| **Agência** | ANTT, ARTESP, Artemig, AGEMS, AGERGS, AGER-MT, ARSEPI. |
| **Região** | Regiões do Brasil (pela UF principal da SPE). |
| **Grupo controlador** | Restringe a um ou mais grupos. Com grupo selecionado, os gráficos consolidados passam a empilhar por SPE. |
| **Esconder SPEs sem tráfego nos últimos 12 meses** | Tira da lista contratos encerrados. SPEs sem série de tráfego publicada (Artemig, AGEMS, AGERGS, AGER-MT, ARSEPI) continuam. |

O rodapé da barra avisa quais SPEs do filtro ainda não publicaram o mês de referência: nas métricas por SPE, o LTM delas
vai até o último mês publicado; nos consolidados de janela única, elas ficam fora.
"""

ABAS = [
    ("1. Visão geral e mapa", r"""
**O que mostra.** Mapa das rodovias concedidas (traçado por grupo controlador), o pipeline de novos leilões, a linha do
tempo dos contratos, o consolidado financeiro e de tráfego das SPEs do filtro, a participação de cada grupo/SPE, o
custo da dívida em debêntures e o capex que ainda falta realizar segundo o modelo do leilão (MEF).

**Como usar.**
- *Mapa*: ligue/desligue o traçado das rodovias; escolha as camadas do pipeline (**pipeline edital** = leilão com data;
  **pipeline estudo** = estudos em andamento, sem data) e, se quiser, inclua as otimizações contratuais. Passe o mouse
  para ver agência, lote e data prevista do leilão.
- *Prazo das concessões*: com grupos selecionados, mostra a linha do tempo (início do prazo vigente → término) e as médias
  de tempo restante (simples e ponderada pelo EBITDA ajustado).
- *Consolidado*: escolha **Anos fechados** ou **Anos fechados + LTM**. Gráficos de tráfego, receita e EBITDA ajustados,
  capex, capex de manutenção e dívida bruta/líquida, empilhados por grupo (ou por SPE, com grupo filtrado).
- *Participação por período*: escolha o indicador e veja a fatia de cada grupo/SPE (cada barra soma 100%).
- *Custo da dívida*: tabela por indexador (CDI+, IPCA+, prefixada) com custo de emissão, de mercado e spreads.
- *Capex a realizar (MEF ANTT)*: compromissos de investimento remanescentes por grupo (por SPE quando há grupo filtrado).
- Botões **Baixar CSV / XLSX** exportam as tabelas.

**Análises possíveis.**
- Tamanho e concentração do setor por grupo e por região; quem ganhou ou perdeu participação ao longo dos anos.
- Exposição geográfica de cada grupo e onde estão os próximos leilões (oportunidade e competição por região).
- Perfil de vencimento das carteiras (quanto prazo de contrato resta a cada grupo).
- Custo do funding do setor e prêmio de crédito sobre o soberano; comparação entre custo contratado e custo de
  refinanciar hoje.
- Necessidade de investimento remanescente por grupo — sinal de pressão futura sobre caixa e alavancagem.
"""),
    ("2. Pipeline — financeiro", r"""
**O que mostra.** Os números dos estudos de viabilidade (EVTEA/MEF) de cada leilão do pipeline — novas concessões e
otimizações contratuais ainda não leiloadas: capex, opex, receita, EBITDA e tráfego previstos, por projeto, somados ou
por região. Calcula também o IR/CSLL desalavancado, o fluxo de caixa livre do projeto (FCFF), o **furo de caixa**
durante o ciclo de investimento, o payback e a TIR.

**Como usar.**
- Filtros (botões): agência, status (edital/estudo), tipo (nova concessão/otimização), região e projeto.
- **Real/Nominal**: real a preços de um mês escolhido (último IPCA, dezembros anteriores ou, com um projeto só, a
  data-base do estudo); nominal com IPCA realizado + Focus + IPCA de longo prazo.
- **Depreciação e amortização**: modelada no MEF (quando existe) ou estimada linear até o fim do contrato.
- Opção de alíquota reduzida SUDAM/SUDENE (15,25%) no lugar de 34%.
- **Agrupar por** projeto ou região; deslizadores de **deságio na tarifa** (até 18%) e **sobrecusto de capex** (até 15%).

**Análises possíveis.**
- Tamanho do pipeline de investimento por região e por ano — demanda futura por capital (dívida e equity).
- Furo de caixa máximo de cada projeto: quanto equity/dívida-ponte é preciso até o projeto se pagar.
- Sensibilidade da TIR ao deságio do lance e ao sobrecusto de obras (margem de segurança do projeto).
- Comparar a TIR própria do FCFF com a TIR publicada no edital/estudo.
"""),
    ("3. Resultados dos leilões", r"""
**O que mostra.** O resultado de cada leilão do pipeline cuja data já passou: se ocorreu, vencedor, critério (desconto
na tarifa básica de pedágio ou outorga), estrutura da oferta (comentário padronizado: deságio na tarifa, lance de
outorga com tarifa fixada, combinação dos dois ou desconto na contraprestação de PPP), oferta vencedora, aporte de recursos, número de proponentes, 2º colocado e a
proposta de cada participante (proposta escrita e oferta final no viva-voz). Inclui também, como histórico (marcado "Histórico
(fora do pipeline)"), os leilões de concessões rodoviárias realizados desde a 1ª etapa federal (1994-95): federais
(DNER/ANTT: concessões novas, relicitações e otimizações) e estaduais de SP, MG, MS, RS, PR, MT, BA, ES, RJ e PE. A coluna
Agência mostra o regulador atual do poder concedente (DNER -> ANTT, DER-SP -> ARTESP, DER-MG -> Artemig, DER-PR ->
AGEPAR, DAER-RS -> AGERGS, Sinfra-MT -> AGER-MT). Nos federais recentes, as propostas vêm das atas da ANTT; nos federais de 2007 a 2026, do
quadro "Participantes - Leilões 2007-2026" do Road Show do Ministério dos Transportes; nos estaduais e nos antigos, da
nota da B3 ou do noticiário, por curadoria (fonte na tabela). Nos leilões dos anos 1990 a data pode ter só o ano (data
do contrato) e as ofertas em geral não foram levantadas: a linha aparece na tabela e na contagem, mas fica fora dos
gráficos que dependem do dado que falta. Leilão antigo sem SPE no cadastro (contrato encerrado ou caduco) fica só no
histórico, sem virar SPE provisória.

**Como funciona.** A partir do dia seguinte à data prevista do leilão, um robô verifica, duas vezes por dia, as atas da
Comissão de Outorga / Comissão de Processo Competitivo na página do projeto na ANTT e as notícias de leilões da B3. Com
o leilão confirmado, o lote **sai do pipeline** (mapa, tabela do pipeline e aba Pipeline — financeiro) e fica só aqui.
Leilão deserto, adiado ou ainda sem confirmação continua no pipeline. A SPE vencedora **entra sozinha** no mapa e no
Operacional por SPE, já no grupo do vencedor e com o aviso "aguardando homologação da ANTT e assinatura do contrato":
nova concessão vira uma SPE provisória (traçado do lote, sem dados operacionais/financeiros); otimização passa o
contrato vigente para o grupo do vencedor. O aviso sai quando a SPE é cadastrada no coletor (cite o nome do lote ou o
id do pipeline no cadastro, ou preencha `id_concessao`).

**O cadastro do pipeline também é automático.** Todo dia o robô lê as páginas da ANTT (Novos projetos — Editais e
Estudos em andamento; Reestruturação de contratos — Editais de Processo Competitivo e Consulta Pública): projeto novo
entra no pipeline com a situação "Cadastro automático — validar", mudança de estudo para edital atualiza o status e a
data do leilão é relida da página do projeto (adiamento atualiza a data). Projetos da SPI-SP (ARTESP) seguem por
curadoria.

**Como usar.**
- Filtros (botões): agência, tipo (nova concessão/otimização) e origem (pipeline/histórico).
- Coluna **Proponentes e ofertas**: todos os que deram lance, com a oferta final de cada um (viva-voz quando houve).
- As quatro primeiras colunas da tabela (data, agência, lote, tipo) ficam fixas ao rolar para a direita.
- **Concorrência**: número de propostas por leilão, ou a média por ano, década, região, UF, tipo de leilão ou agência
  (lote em mais de uma UF/região entra em cada uma). O seletor **Período** restringe o gráfico aos leilões entre dois
  anos.
- **Distância entre o vencedor e os concorrentes**: oferta final do vencedor menos a do 2º colocado ou menos a média
  dos demais (p.p. de desconto), ou o próprio desconto vencedor, por lote ou agrupado por ano, região, UF, tipo,
  agência, nº de proponentes ou grupo do vencedor (caixa com mediana, quartis, média e cada leilão como ponto). Tem
  também o seletor **Período** (ano inicial e final), independente do primeiro gráfico.
- **Propostas por leilão**: escolha um leilão para ver a tabela e o gráfico das ofertas de cada proponente.
- Avisos no topo listam leilões com data passada e resultado ainda não confirmado (aguardando ata, sem confirmação,
  possível adiamento).

**Análises possíveis.**
- Apetite do mercado por projeto: número de proponentes e quem disputou.
- Agressividade do lance: desconto vencedor e vantagem sobre o 2º colocado (quanto o vencedor "deixou na mesa").
- Se a concorrência (nº de propostas) muda com a região, o ano ou o tipo de leilão, e se leilões mais disputados
  terminam com o vencedor mais próximo do 2º colocado.
- Ligar o desconto vencedor à aba Pipeline — financeiro (deslizador de deságio na tarifa) para ver a TIR implícita do
  lance vencedor frente à do estudo — a margem de segurança do vencedor.
"""),
    ("4. Operacional por SPE", r"""
**O que mostra.** Ficha completa de uma SPE: contrato, tráfego, financeiro ajustado (CVM), dívida e debêntures,
capex, ICSD e alavancagem, tráfego de equilíbrio, estrutura societária, peso no grupo, realizado × estudo do leilão e
tempo restante da concessão frente às demais do grupo.

**Como usar.** Escolha a SPE no seletor do topo (a lista respeita os filtros da barra lateral). Seções:
- **Contrato de concessão**: início, término, prazo, tempo restante, fonte.
- **Tráfego — Volume**: frequência mensal, trimestral (trimestres de calendário completos), LTM ou anual; distribuição
  por praça (todas ou as maiores + "outras").
- **Tráfego — Crescimento**: medida LTM a/a, LTM base zero, mensal a/a ou m/m; opção **apenas mesmas praças**
  (neutraliza praça nova, desativada ou renomeada); comparação com o **PIB real**; **decomposição por praça**;
  comparação com medianas (grupo, região, UF, agência) e com uma **cesta de SPEs** escolhida; barra **Prazo analisado**.
- **Fonte do tráfego** (só para SPEs cujo grupo divulga tráfego por SPE ao mercado — Motiva, Ecorodovias e Triunfo
  por mês; Arteris só por trimestre): troca a série da seção de tráfego entre a agência (ANTT/ARTESP, por praça) e a
  concessionária (RI, total da SPE em veículos equivalentes, sem praças nem veículos físicos). Com a fonte da
  concessionária aparece a **abertura por categoria** (leves × pesados ou passeio × comercial), na frequência que o
  grupo divulga. Na Arteris, volume e crescimento seguem com a agência. Com a fonte da agência, nas SPEs da ANTT, o
  mesmo bloco mostra leves (passeio + moto) × pesados (comercial) em veículos equivalentes pela base da ANTT (a ARTESP
  não abre veículos equivalentes por categoria). O bloco financeiro e as abas de comparação seguem com a agência.
- **Concessionária × agência reguladora**: conciliação mês a mês das duas séries — agência decomposta em praças
  convencionais, free flow por pórtico e free flow por trecho (entrada × saída) na ANTT, ou pagantes × isentos/evasões
  na ARTESP —, razão concessionária ÷ agência (total, sem free flow por trecho, passeio e comercial), crescimento a/a
  nas duas fontes, aviso de mês provavelmente incompleto na agência, diagnóstico e notas metodológicas; tabela de
  todas as SPEs com as duas séries. Na Arteris a conciliação é trimestral (soma de três meses da agência × planilha do
  RI), por total e por categoria, com marcação dos meses atípicos na base da agência.
- **Financeiro (CVM)**: periodicidade anual ou LTM; painel de comparação (medianas e cesta) válido para todos os
  gráficos: receita e EBITDA ajustados, margens, receita e EBITDA por unidade (escolha **por veículo equivalente** ou
  **por km de rodovia**), crescimento contra
  PIB nominal, IPCA e dólar (a/a ou base 100), conversão do EBITDA em FCO, prazos médios e ciclo financeiro, dívida de
  curto × longo prazo, debêntures (saldo por vencimento, taxas e spreads), capex e capex de manutenção (total, por
  veículo equivalente e por km), ICSD e DL/EBITDA, **tráfego de equilíbrio** para ICSD 1,0x, 1,2x e 1,3x.
- **Estrutura societária**: esquema de quem investe em quem (níveis acima da SPE e participação mínima ajustáveis),
  com as tabelas de origem.
- **Peso da SPE no grupo**: fatia da SPE em receita, EBITDA, dívida etc. e evolução no tempo.
- **Realizado × estudo (MEF do leilão)**: receita, EBITDA, capex e tráfego realizados contra o modelo do leilão, em
  termos reais ou nominais.
- **Tempo restante da concessão × grupo** e **dados econômicos reportados à ANTT**.
- **Tabela financeira completa** com download.

**Análises possíveis.**
- Qualidade do crescimento: tráfego orgânico (mesmas praças) × efeito de praça nova; elasticidade ao PIB.
- Poder de preço: tarifa média por veículo equivalente contra IPCA (reajuste contratual efetivo).
- Produtividade do ativo: receita e EBITDA por km de rodovia, comparáveis entre SPEs de extensões diferentes.
- Qualidade do EBITDA: conversão em caixa (FCO) e peso do capital de giro, IR e provisão de manutenção.
- Capacidade de pagamento: ICSD nas duas fórmulas, com e sem provisão de manutenção, e **quanto o tráfego pode cair**
  até o ICSD chegar a 1,0x/1,2x/1,3x — a margem de segurança do credor.
- Risco de refinanciamento: concentração de vencimentos e % da dívida no curto prazo.
- Prêmio de crédito pago na emissão × hoje (o mercado reprecificou o risco da SPE?).
- Execução de investimentos: capex realizado × MEF (atraso ou adiantamento de obras) e tráfego realizado × projetado
  no leilão (risco de demanda).
- Onde está a SPE na cadeia societária (holding, subholding, mezanino) e quanto ela pesa no grupo.
"""),
    ("5. Comparar SPEs", r"""
**O que mostra.** Ranking de todas as SPEs do filtro por qualquer indicador, com medianas de referência, evolução no
tempo, tabela com percentis e gráfico de dispersão entre dois indicadores.

**Como usar.**
- **Financeiro**: último LTM ou último exercício.
- **Prazo contratual a transcorrer** (restringe toda a aba): todas as SPEs, mesma faixa de prazo (em % do prazo total
  ou anos restantes) ou prazo parecido com uma SPE de referência — compara concessões na mesma fase do ciclo.
- **Comparação por indicador**: escolha o indicador, a ordem, a cor das barras (grupo, região, UF, agência), SPEs
  individuais e as **medianas de referência** (barras cinza hachuradas). Valores extremos podem ser cortados no eixo.
- **Evolução no tempo**: série histórica do **mesmo indicador** escolhido na comparação por indicador (seletor único),
  em nível ou base 100, com horizonte ajustável.
- **Tabela e percentis**: percentil de cada SPE dentro da região, UF, agência, grupo ou de todas.
- **Dispersão**: escolha os eixos X e Y e a cor; o tamanho da bolha é o tráfego LTM.

**Análises possíveis.**
- Benchmarking de performance entre SPEs e entre regiões (prioridade do app): crescimento, margem, ICSD, alavancagem,
  custo da dívida, capex por km.
- Identificar SPEs fora da curva (positiva ou negativamente) dentro da mesma região ou do mesmo grupo.
- Comparar concessões em fase parecida do contrato (início com obras pesadas × fim de contrato).
- Relações entre variáveis — ex.: densidade de tráfego (VDM por km) × crescimento; margem × % de pesados.
"""),
    ("6. Juros (ETTJ)", r"""
**O que mostra.** Curvas prefixada, real (IPCA) e inflação implícita da ANBIMA, em qualquer data da base, e o histórico
de vértices.

**Como usar.** Escolha a curva e a data; compare com datas anteriores (1 mês, 1 ano antes ou datas avulsas); ajuste o
prazo máximo. No histórico, escolha os vértices (anos) e baixe o CSV.

**Análises possíveis.** Taxa livre de risco para descontar fluxos de concessões (real para fluxos indexados ao IPCA);
movimento da curva entre datas; inflação implícita para projetar reajustes tarifários; referência para spreads de
debêntures.
"""),
    ("7. Macro (inflação, PIB, câmbio)", r"""
**O que mostra.** IPCA, PIB real e nominal, câmbio (PTAX), expectativas do Focus, contas públicas (resultado primário e
nominal, dívida), despesas e receitas do Governo Central, reservas internacionais e balança comercial.

**Como usar.** Cada bloco tem seletores de periodicidade/medida e de datas inicial e final; os gráficos e as
variações acompanham o período escolhido. No Focus, compare as expectativas entre datas.

**Análises possíveis.** Contexto para o tráfego (PIB), para o reajuste das tarifas (IPCA) e para o custo da dívida
(Selic/expectativas); risco fiscal e cambial que afeta o prêmio soberano e, por consequência, o custo de capital das
concessões.
"""),
]

METODOLOGIA_FONTES = r"""
#### Fontes de cada informação

| Informação | Fonte |
|---|---|
| Tráfego federal (veículos equivalentes por praça e mês) | ANTT — Dados Abertos (volume de tráfego por praça de pedágio) |
| Tráfego SP (tráfego diário agregado por mês, pagante) | ARTESP — Dados Abertos |
| Tráfego divulgado pela concessionária (total da SPE por mês, passeio e comercial, veículos equivalentes) | RI do grupo — Motiva: "Dados e Movimentação nas Concessões", planilhas "Movimentação Mensal"; Ecorodovias: "Comunicado ao Mercado – Desempenho Operacional" (PDF; OCR quando é imagem) (scripts/coletar_trafego_concessionarias.py, semanal) |
| Tráfego MS, RS, MT e PI | AGEMS, AGERGS, AGER-MT e ARSEPI não publicam séries em dados abertos; quando há, vem de curadoria (cadastro de tráfego) |
| Dados econômicos reportados à ANTT | ANTT — Dados Abertos |
| Cadastro das SPEs, grupo controlador, km, modalidade | Curadoria sobre ANTT, ARTESP, Agência Minas/Artemig, AGEMS, AGERGS, Sinfra/AGER-MT, Governo do PI e documentos das empresas; grupo marcado "validar" ainda sem documento |
| Prazos contratuais | Curadoria: ANTT ("Início da Concessão"), ARTESP (mês de início), MG (autorização de início ou FRE), MS/RS (assunção divulgada pela agência ou pelo governo estadual) |
| Demonstrações financeiras das SPEs | CVM — Dados Abertos (DFP anual e ITR trimestral) |
| Debêntures (cadastro, saldo, emissão, vencimento, remuneração) | SND — Sistema Nacional de Debêntures |
| Taxa indicativa e duration das debêntures | ANBIMA — mercado secundário de debêntures |
| Acionistas e estrutura societária | CVM — Formulário de Referência (posição acionária) e curadoria |
| Curva de juros (ETTJ prefixada e real) | ANBIMA — parâmetros Svensson |
| Soberano na data de emissão | Tesouro Direto — taxas históricas (NTN-B/NTN-B Principal; LTN/NTN-F), desde 2005 |
| IPCA | IBGE, via BCB (SGS 433) |
| PIB (volume e nominal) | IBGE — Contas Nacionais Trimestrais (SIDRA, tabela 5932) |
| Câmbio (R\$/US\$) | BCB — PTAX venda (SGS 1) |
| Expectativas | BCB — Sistema de Expectativas de Mercado (Focus), API Olinda |
| Contas públicas, reservas, balança comercial | BCB — SGS (NFSP, DBGG/DLSP, reservas 13982, BPM6 22708/22709) |
| Despesas do Governo Central | Tesouro Nacional — Resultado do Tesouro Nacional (RTN) |
| Pipeline de leilões (cadastro) | ANTT — "Novos projetos de concessão" (Editais = pipeline edital; Estudos em andamento = pipeline estudo); SPI-SP — projetos qualificados do PPI-SP (eixo Rodovias); Ministério dos Transportes (otimizações em estudo). Leilão suspenso ou cancelado volta para pipeline estudo, sem data, até o órgão publicar nova data (curadoria) |
| Resultado dos leilões (propostas, viva-voz, vencedor, aporte) | ANTT — atas da Comissão de Outorga / Comissão de Processo Competitivo na página de cada projeto; B3 — notícias de leilões; curadoria (geo/resultados_curadoria.csv) |
| Capex/opex/receita/tráfego dos estudos | Páginas dos projetos (totais publicados) e MEF de referência no data room público da ANTT |
| Traçado das rodovias | DNIT — SNV; ANTT — trechos concedidos (km); ARTESP — malha rodoviária (KMZ); DER-PR (SRE); AGESUL-MS (SRE 2024); DAER/IEDE-RS; OpenStreetMap (traçados preliminares do pipeline e dos lotes estaduais de MT e do PI, sem base oficial aberta com km) |
"""

METODOLOGIA_FORMULAS = r"""
#### Ajustes de concessão (cálculo próprio)

- **Receita líquida ajustada** = receita líquida − receita de construção (ICPC 01). O custo de construção sai do custo e a
  margem de construção sai do EBITDA. A receita de construção vem, em ordem de preferência:
  1. *Identificada* na DRE, na DVA ou na DFC do período.
  2. *Pelo ano fechado*: trimestre em que o ITR não traz a linha, num ano em que a DFP traz → construção do ano (DFP) −
     trimestres identificados; com mais de um trimestre sem a linha, o restante (e a margem) é rateado pelo capex desses
     trimestres. Os trimestres passam a somar o ano. Limite: até 90% da receita do trimestre.
  3. *Estimada*: sem DFP que identifique (ex.: ano corrente ainda sem DFP) → capex orgânico da DFC × fator (mediana de
     construção ÷ capex nas SPEs em que ela é identificada). Não estima quando passaria de 90% da receita (pré-operação).
  O LTM é a soma dos 4 trimestres com esses valores.
- **EBITDA ajustado** = EBIT + D&A − margem de construção + constituição da provisão de manutenção (ajuste não caixa da
  DFC). Linhas mistas "provisão e atualização monetária" entram inteiras (a DFC não separa); atualização/AVP pura fica fora.
- **EBITDA ajustado pós-arrendamento** = EBITDA ajustado − pagamentos de arrendamento (principal + juros, DFC).
- **Capex** = investimento em imobilizado e intangível pago no período (DFC), sem aquisições.
- **Capex de manutenção** = pagamento/utilização da provisão de manutenção na DFC. Sem a linha, aproximado por
  saldo inicial da provisão + ajuste da DFC (0 se não identificado) − saldo final, marcado como aproximado.

#### Fórmulas dos indicadores

| Indicador | Fórmula |
|---|---|
| Margem EBITDA ajustada | EBITDA ajustado ÷ receita líquida ajustada (também na versão pós-arrendamento) |
| CFADS (1) | EBITDA aj. pós-arrendamento − IR/CS pagos − capex de manutenção |
| **ICSD (1) regra geral** | CFADS (1) ÷ (juros + principal da dívida pagos, DFC) |
| ICSD (1) sem provisão | (EBITDA aj. pós-arrendamento − IR/CS pagos) ÷ (juros + principal pagos) |
| **ICSD (2) arrendamento no denominador** | (EBITDA ajustado − IR/CS pagos − capex de manutenção) ÷ (juros + principal da dívida + pagamentos de arrendamento). Quando a DFC só traz uma linha que mistura dívida e arrendamento, só esta fórmula é calculável |
| ICSD (2) sem provisão | (EBITDA ajustado − IR/CS pagos) ÷ (juros + principal + arrendamento) |
| Tráfego de equilíbrio (ICSD alvo *k*) | VEQ de equilíbrio = VEQ atual − (CFADS − *k* × serviço da dívida) ÷ tarifa média; variação tolerada = VEQ de equilíbrio ÷ VEQ atual − 1. Hipótese: receita proporcional ao tráfego; custos, IR, arrendamento e capex de manutenção fixos |
| Dívida bruta | Empréstimos, financiamentos e debêntures (CP + LP), sem arrendamento |
| Dívida líquida | Dívida bruta − caixa e aplicações (versão IFRS 16 soma o passivo de arrendamento) |
| DL/EBITDA (IFRS 16) | Dívida líquida com arrendamento ÷ EBITDA ajustado |
| DL/EBITDA (pré-IFRS 16) | Dívida líquida sem arrendamento ÷ EBITDA ajustado pós-arrendamento |
| Custo implícito da dívida | Juros pagos em 12 meses ÷ média da dívida bruta (fim do período e um ano antes) |
| % da dívida no curto prazo | Dívida CP ÷ (dívida CP + dívida LP) |
| FCO comparável pós-arrendamento | FCO reportado sem juros e dividendos pagos/recebidos classificados no operacional − pagamentos de arrendamento |
| Conversão em caixa | FCO comparável pós-arrendamento ÷ EBITDA aj. pós-arrendamento |
| PMR (dias) | Clientes ÷ receita líquida ajustada × 365 (91,25 no trimestre) |
| PMP (dias) | Fornecedores ÷ custo (sem construção) × 365 (91,25 no trimestre) |
| Ciclo financeiro (dias) | PMR − PMP |
| Tarifa média por veíc. eq. | Receita líquida ajustada ÷ veículos equivalentes do mesmo período |
| EBITDA aj. por veíc. eq. | EBITDA ajustado ÷ veículos equivalentes do mesmo período |
| Capex (ou capex de manutenção) por veíc. eq. | Capex ÷ veículos equivalentes |
| Receita líquida aj. / EBITDA aj. / capex por km | Valor do período ÷ extensão concedida (km do cadastro), em R\$ mm por km |
| Veíc. eq. LTM | Soma dos 12 meses até o mês de referência (só com os 12 meses publicados) |
| Crescimento LTM | LTM ÷ LTM dos 12 meses anteriores − 1 |
| Crescimento LTM (mesmas praças) | Mesma conta só com praças com os 12 meses completos nas duas janelas |
| Crescimento mensal a/a e m/m | Mês ÷ mesmo mês do ano anterior − 1; mês ÷ mês anterior − 1 (mesmas praças: sem 1º e último mês de cada praça) |
| CAGR 3 anos | (LTM ÷ LTM de 36 meses antes)^(1/3) − 1 |
| % pesados | Veículos comerciais ÷ total de veículos (LTM) |
| VDM eq. por km | Veíc. eq. LTM ÷ 365 ÷ km |
| Pior queda anual | Menor variação anual do tráfego entre anos completos |
| % do prazo a transcorrer / anos restantes | (Término − hoje) ÷ prazo total; término − hoje |
| Média de tempo restante do grupo | Simples e ponderada pelo EBITDA ajustado do último exercício |
| Contribuição da praça ao crescimento | Variação da praça ÷ tráfego total da base comparável |

**Períodos.** Anual = DFP; trimestral = diferença dos acumulados dos ITRs (trimestres de calendário: mar/jun/set/dez);
LTM = soma dos 4 trimestres mais recentes. Saldos = posição na data de fim. O tráfego é casado com o mesmo período
(12 meses até a data de fim; 3 meses no trimestre). Medianas de comparação: cálculo por SPE primeiro, mediana depois,
sem contar a SPE analisada.

#### Custo da dívida (debêntures)

- **Taxa de emissão** = remuneração da escritura (SND); **taxa de mercado** = taxa indicativa ANBIMA. Médias ponderadas
  pelo saldo.
- **Spread sobre o soberano atual** = taxa − ETTJ ANBIMA de hoje no prazo (duration atual; sem duration, prazo até o
  vencimento): curva real para IPCA+, prefixada para prefixadas. No CDI+, o spread é o próprio spread sobre o CDI
  (% do DI convertido em spread equivalente).
- **Spread sobre o soberano na emissão** = taxa da escritura − taxa do Tesouro Direto (NTN-B para IPCA+; LTN/NTN-F
  para prefixadas; média de compra e venda) na data de emissão, interpolada linearmente no prazo original
  (vencimento − emissão).
- **Custo nominal equivalente** (curva de hoje): CDI+ = (1 + CDI)(1 + spread) − 1; IPCA+ = (1 + taxa real)(1 + inflação
  implícita) − 1; prefixada = a própria taxa. Inflação implícita = (1 + prefixada) ÷ (1 + real) − 1.
- **Curvas** reconstruídas pelos parâmetros Svensson da ANBIMA, taxas % a.a., base 252.

#### Realizado × estudo (MEF do leilão)

1. Deságio do leilão aplicado à receita tarifária do MEF (o MEF usa a tarifa-teto); deduções na mesma proporção; o EBITDA
   perde o mesmo valor líquido.
2. Ano de concessão → ano civil: o ano *k* vai de início + (k−1) anos a início + k anos − 1 dia; cada ano é dividido em
   12 meses iguais.
3. Preços: cada mês do MEF é levado da data-base ao nível de preços do mês pelo IPCA realizado.
4. Realizado: DFP da CVM (receita sem construção, EBITDA ajustado, capex) e tráfego ANTT somado no ano civil.
Para concessões que passaram por otimização contratual, o capex esperado vem do MEF de referência da otimização, depois
de assinada a transferência.

#### Pipeline — financeiro

- Ano civil = ano 1 presumido + ano de concessão − 1 (edital: ano seguinte ao leilão; estudo: ano escolhido na aba).
- Real: preços do mês escolhido pelo IPCA; nominal: IPCA realizado + Focus + IPCA de longo prazo.
- D&A: série do MEF quando há; senão, linear sobre o capex nominal até o fim do prazo.
- **IR/CSLL desalavancado** = 34% (ou 15,25% com SUDAM/SUDENE) × (EBITDA − D&A), com compensação de prejuízo limitada a
  30% do lucro, em termos nominais.
- **FCFF** = EBITDA − IR/CSLL desalavancado − capex. **Furo de caixa** = mínimo do FCFF acumulado. **Payback** = ano em
  em que o FCFF acumulado volta a ficar positivo. **TIR real do FCFF** comparada com a TIR do estudo.
- Rateio regional de projetos com mais de uma região pela extensão do traçado em cada UF.

#### Limites

SPEs sem registro na CVM aparecem com o aviso "sem registro na CVM" e sem dados financeiros. Consolidados por grupo são
somas de SPEs (sem holding, sem eliminações). PPPs (concessão patrocinada) têm contabilidade diferente por causa das
contraprestações do poder concedente e entram com aviso. Grupo e acionistas marcados "validar" ainda não têm documento.
A ANBIMA libera gratuitamente só os últimos dias úteis da ETTJ e das taxas indicativas: o histórico cresce com a coleta
diária. Nada neste app é recomendação de investimento.
"""


def render(st) -> None:
    st.header("Manual do usuário")
    st.markdown(INTRO)
    st.subheader("Barra lateral — filtros globais")
    st.markdown(BARRA)
    st.subheader("Abas")
    for i, (titulo, txt) in enumerate(ABAS):
        with st.expander(titulo, expanded=(i == 0)):
            st.markdown(txt)
    st.markdown("---")
    st.header("Metodologia")
    st.markdown(METODOLOGIA_FONTES)
    st.markdown(METODOLOGIA_FORMULAS)
