# DetectaRisco: AV2 Parte 2, monitoramento estatístico

**Endpoint estudado:** `POST /estimar_risco` (BentoML, máquina local, Windows 10). **Coleta:** 30/11/2026, 600 pedidos sequenciais com 5 de aquecimento descartados. Scripts e manual: [MONITORAMENTO_AV2.md](MONITORAMENTO_AV2.md).

## 1. Tempo de resposta: percentis e SLA

O tempo de cada pedido foi medido no **cliente** (ponta a ponta, `perf_counter`) e no **servidor** (middleware do rastro). Estatísticas não paramétricas, em ms:

| Medida (n = 600) | p50 | p90 | p95 | p99 | máx | IQR |
|---|---|---|---|---|---|---|
| cliente | 11,9 | 14,2 | **23,4** | 30,6 | 35,7 | 1,2 |
| servidor | 10,6 | 12,0 | 13,0 | 17,7 | 23,3 | 1,0 |

**Leitura.** Metade dos pedidos responde em até 11,9 ms, 90 % em até 14,2 ms e 95 % em até 23,4 ms. Com um SLA de **p95 < 400 ms**, o serviço **cumpre com folga de 376 ms**, e o mesmo vale para cada conjunto isoladamente (p95 de 23,5 e 22,9 ms). O salto entre p90 e p95 (14 → 23 ms) mostra uma cauda: 6 % dos pedidos levam de 20 a 36 ms. Essa cauda **não aparece no servidor** (p95 de 13 ms), então não é custo do modelo. Nesses pedidos, a diferença cliente − servidor tem mediana de 16 ms, perto dos 15,6 ms, o tick do agendador do Windows, somado à abertura de uma conexão TCP por pedido. O p99 se apoia em só 6 pedidos e é instável: uma segunda coleta idêntica deu p99 de 37,8 ms e máximo de 171 ms. Para o SLA, o p95 (30 pedidos acima) é o número confiável.

![boxplot](img/latencia_boxplot.png)

**Boxplot e violino.** No boxplot, a caixa (Q1–Q3) é estreita (IQR ≈ 1 ms) e todos os pontos além de 15 ms aparecem como outliers. No cliente, a referência mostra dois grupos separados (11–16 ms e 23–36 ms). O violino ([img/latencia_violino.png](img/latencia_violino.png)) confirma a **bimodalidade**: um corpo denso em ~12 ms e um "fio" fino até ~35 ms, que o boxplot sozinho reduz a pontos soltos. No servidor, o violino é unimodal e compacto.

## 2. Conjuntos de referência e de produção (300 inputs válidos cada)

- **Referência:** amostra uniforme do **conjunto de treino**. O split foi recriado com o mesmo `GroupShuffleSplit` por trecho do treino (`test_size=0.25`, `seed=42`).
- **Produção (uso realista):** 70 % das consultas ponderadas pelo histórico de acidentes do trecho-período (o gestor consulta onde e quando já houve acidente) e 30 % exploratórias, uniformes. Sorteio na malha inteira: 24 % dos pedidos caem em trechos que o modelo não viu no treino.

## 3. Drift: referência × produção

| Variável (Parte 1) | Tipo → método | Resultado | Leitura |
|---|---|---|---|
| `fase_dia` (entrada, feature mais importante) | categórica, 4 valores → **PSI** | **0,532** (ruído p95 para n = 300: 0,027) | > 0,25: **drift** |
| `prob_alto` (saída, ordena a priorização) | contínua em [0, 1] → **KS** | **D = 0,413**, p = 2,5 × 10⁻²³ | diferença forte |

![drift](img/drift_fase_dia_prob_alto.png)

**Interpretação.** Em produção, *pleno dia* sobe de 27 % para 47 % e *plena noite* de 20 % para 33 %, enquanto *amanhecer* e *anoitecer* caem para cerca de 10 %: é onde os acidentes se concentram. Como o modelo foi treinado com a malha uniforme, a entrada está fora do perfil de treino (PSI 20 vezes o ruído). Na saída, a mediana de `prob_alto` vai de 0,16 para 0,41 e a parcela de respostas ALTO, de 15 % para 46 %. O D = 0,41 é a maior distância entre as curvas acumuladas, em `prob_alto` ≈ 0,20: 60 % da referência fica abaixo desse valor, contra 19 % da produção. É um **drift de uso**, não do mundo: os gestores consultam os trechos críticos, e a saída responde de forma coerente com a entrada. Ainda assim, o monitoramento contínuo de KS e PSI acusaria a mudança, o que justifica revalidar o modelo nesse recorte. **Controle:** metade da referência contra a outra metade dá KS D = 0,11 (p = 0,29) e PSI = 0,06, ou seja, sem drift, como esperado.
