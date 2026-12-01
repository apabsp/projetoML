# Manual: monitoramento estatístico (AV2 Parte 2)

Este manual explica como reproduzir as três análises da Parte 2 da AV2 sobre `POST /estimar_risco`:

1. **Percentis do tempo de resposta** (p50, p90, p95, p99) e verificação do SLA, com boxplot e violino;
2. **Conjuntos de referência e de produção** (300 inputs válidos cada);
3. **Drift** entre os dois conjuntos: **PSI** de `fase_dia` (entrada) e **KS** de `prob_alto` (saída).

Há duas formas de fazer tudo: os **scripts** de linha de comando (seções 2 a 5) ou o **dashboard Streamlit** (seção 6), que faz o mesmo numa tela só. O resultado é o relatório [RELATORIO_AV2_P2.md](RELATORIO_AV2_P2.md) ([PDF](RELATORIO_AV2_P2.pdf)).

---

## 1. Pré-requisitos

| Item | Detalhe |
|---|---|
| Projeto instalado | ver [README → Do `git clone` à primeira predição](../README.md#do-git-clone-à-primeira-predição) |
| Dependências de análise | `uv sync --locked --group analise` (instala `scipy`, `matplotlib` e `streamlit`; não entram na imagem Docker do serviço) |
| Serviço no ar | `uv run bentoml serve src.service:DetectaRiscoService --port 3000`, em outro terminal. Só é necessário para **submeter** (passo 3); os relatórios leem os CSVs já gerados |
| Rastro acessível | o script de submissão lê `logs/inferencia.jsonl`, gravado pelo serviço. Rode os dois **na mesma máquina** (ou use o volume `./logs` do Docker, ver §7). Se o serviço usa `DETECTARISCO_LOG_DIR`, exporte a mesma variável no terminal dos scripts |
| Exclusividade | durante a submissão, **ninguém mais deve chamar o serviço** (nem o `gerar_carga.py`): o script casa cada pedido com a linha do rastro pela janela de tempo e aborta se sobrarem linhas |

Os resultados da coleta de 30/11/2026 já estão versionados em `conjuntos/` e `resultados/`, então os passos 4 e 5 rodam sem o serviço.

## 2. Fluxo completo (resumo)

```bash
uv sync --locked --group analise
uv run bentoml serve src.service:DetectaRiscoService --port 3000      # terminal A

# terminal B
uv run python scripts/montar_conjuntos.py                               # passo 2: conjuntos
uv run python scripts/submeter_conjunto.py conjuntos/referencia.csv     # passos 1 e 3: submissão
uv run python scripts/submeter_conjunto.py conjuntos/producao.csv
uv run python scripts/relatorio_latencia.py resultados/referencia.csv resultados/producao.csv --graficos docs/img
uv run python scripts/calcular_drift.py --graficos docs/img
uv run streamlit run dashboard/app.py                                   # opcional: dashboard
```

Tempo total: ~1 min (cada conjunto de 300 pedidos leva ~5 s para ser submetido).

---

## 3. `scripts/montar_conjuntos.py`: conjuntos de referência e de produção

```bash
uv run python scripts/montar_conjuntos.py [--n 300] [--frac-exploratoria 0.30] [--seed 2026] [--saida conjuntos]
```

| Opção | Padrão | Significado |
|---|---|---|
| `--n` | 300 | pedidos por conjunto (o enunciado exige ≥ 100; o script recusa menos) |
| `--frac-exploratoria` | 0.30 | fração do conjunto de produção sorteada de forma uniforme |
| `--seed` | 2026 | semente; a mesma seed gera exatamente os mesmos CSVs |
| `--saida` | `conjuntos/` | pasta de destino |

**Como cada conjunto é construído:**

- **Referência:** amostra uniforme do **conjunto de treino**. O split é recriado chamando a mesma função do treino, `dividir()` de `src/train.py`, com `test_size` e `seed` lidos de `models/metadata.json` (`GroupShuffleSplit` por trecho, 0.25 e 42). Assim, nenhum trecho da referência pertence ao teste.
- **Produção:** simula o uso real. O gestor da PRF consulta sobretudo onde e quando já houve acidente: 70 % dos pedidos são sorteados com peso igual a `tp_n_acidentes` (acidentes 2020–24 naquele trecho, dia e fase), e 30 % são consultas exploratórias uniformes. O sorteio usa a malha inteira (`perfis.parquet`), inclusive trechos do teste.

Todas as linhas são **válidas e dentro da malha**: nenhuma resposta será `INSUFICIENTE` nem HTTP 400. O `km` recebe um deslocamento aleatório dentro do trecho de 10 km, e dia e fase vão com acento e maiúscula, como um cliente real mandaria (a API normaliza).

**Saída:** `conjuntos/referencia.csv` e `conjuntos/producao.csv`, com as colunas `uf, br, km, dia_semana, fase_dia` (o payload de `/estimar_risco`). O terminal mostra a distribuição de `fase_dia` de cada conjunto e quantos pedidos de produção caem em trechos que o modelo não viu.

---

## 4. `scripts/submeter_conjunto.py`: submissão e tempo de resposta

```bash
uv run python scripts/submeter_conjunto.py <conjunto.csv> [--saida resultados/<nome>.csv] [--url http://127.0.0.1:3000]
                                           [--log logs/inferencia.jsonl] [--aquecimento 5] [--timeout 10]
```

| Opção | Padrão | Significado |
|---|---|---|
| `conjunto` | (obrigatório) | CSV gerado no passo anterior |
| `--saida` | `resultados/<nome do conjunto>.csv` | CSV de resultado |
| `--url` | `http://127.0.0.1:3000` | endereço do serviço |
| `--log` | `logs/inferencia.jsonl` (ou `$DETECTARISCO_LOG_DIR`) | rastro gravado pelo serviço |
| `--aquecimento` | 5 | pedidos enviados antes da medição e descartados (o primeiro paga conexão e caches frios) |
| `--timeout` | 10 | segundos por pedido |

**Como mede:**
- envio **sequencial**, um pedido por vez: o tempo medido é o de atendimento, não o de espera em fila;
- `latencia_cliente_ms`: `time.perf_counter()` em volta do pedido HTTP inteiro, do ponto de vista de quem chama. É o tempo que um SLA mede;
- depois do envio, o script lê o rastro, pega as linhas da janela de tempo da execução e casa cada uma com o pedido correspondente, conferindo os 5 campos da entrada. Daí vêm `latencia_servidor_ms` (medida no middleware), `fase_dia` normalizada e as probabilidades, que **não** voltam na resposta HTTP.

**Colunas do CSV de resultado:**

| Coluna | Origem | Descrição |
|---|---|---|
| `uf, br, km, dia_semana, fase_dia` | conjunto | entrada enviada |
| `http_status`, `nivel`, `score` | resposta HTTP | código e resposta da API |
| `latencia_cliente_ms` | cliente | tempo de resposta ponta a ponta |
| `status` | rastro | `ok`, `insuficiente` ou `erro_*` |
| `latencia_servidor_ms` | rastro | tempo dentro do serviço (middleware ASGI) |
| `inferencia_ms` | rastro | só a busca do perfil + `predict_proba` |
| `fase_dia_norm` | rastro | `fase_dia` normalizada: **variável de entrada monitorada** |
| `prob_baixo, prob_medio, prob_alto` | rastro | probabilidades; `prob_alto` é a **variável de saída monitorada** |
| `ts` | rastro | data e hora do pedido |

**Erros comuns:**

| Mensagem | Causa e solução |
|---|---|
| `O servico nao respondeu em ...` | o serviço não está no ar ou a `--url` está errada |
| `o rastro tem N linhas na janela desta execucao, esperado M` | outro cliente usou o serviço ao mesmo tempo (rode de novo, sozinho) ou o `--log` não é o arquivo do serviço |
| `rastro e pedidos nao casam no campo ...` | o log lido é de outro serviço/pasta; confira `DETECTARISCO_LOG_DIR` |

---

## 5. Relatórios

### 5.1 `scripts/relatorio_latencia.py`: percentis, SLA, boxplot e violino

```bash
uv run python scripts/relatorio_latencia.py <resultado.csv> [<resultado2.csv> ...] [--sla-ms 400] [--graficos docs/img] [--csv tabela.csv]
```

| Opção | Padrão | Significado |
|---|---|---|
| `resultados` | (obrigatório, 1 ou mais) | CSVs do passo 4; com mais de um, também calcula o **total** |
| `--sla-ms` | 400 | limite do SLA aplicado ao **p95 do cliente** |
| `--graficos` | (desligado) | pasta onde salvar `latencia_boxplot.png` e `latencia_violino.png` |
| `--csv` | (desligado) | salva a tabela de percentis em CSV |

Pedidos sem HTTP 200 são excluídos, com aviso. Para cada conjunto e para o total, e separadamente para **cliente** e **servidor**, o script imprime n, mín., p25, p50, p75, p90, p95, p99, máx., IQR e p99/p50, seguidos do veredito do SLA e de uma leitura em texto.

**Como ler:**
- **pNN** = tempo abaixo do qual ficam NN % dos pedidos. p50 é o pedido típico; p95 e p99 descrevem a cauda, que é o que o usuário mais lento sente. São estatísticas **não paramétricas**: não supõem distribuição normal. A média aparece no CSV só para comparação, porque é puxada pelos picos.
- Percentil por interpolação linear (`numpy.percentile`, igual ao `PERCENTIL.INC` do Excel).
- **SLA:** o contrato típico exige p95 abaixo de um limite (ex.: 400 ms). O script diz se cumpre e com que folga.
- **Confiabilidade:** com n pedidos, acima do p99 ficam só n/100 pontos. Com 600 pedidos, são 6, e basta um pico para mudar o p99. O p95 é mais estável.
- **p99/p50:** perto de 1 significa tempo estável; muito acima de 1, picos esporádicos.
- **cliente − servidor:** custo de HTTP, rede local, serialização e agendador do sistema operacional. Se a cauda aparece só no cliente, a causa não é o modelo.
- **Boxplot:** caixa = Q1 a Q3 (50 % centrais), traço = mediana, bigodes até 1,5×IQR, pontos = outliers.
- **Violino:** a largura é a densidade estimada. Mostra se há **mais de um modo** (ex.: um grupo de pedidos rápidos e outro de lentos), algo que o boxplot esconde. Os pontilhados marcam Q1, Q3 e p95.

### 5.2 `scripts/calcular_drift.py`: KS e PSI entre referência e produção

```bash
uv run python scripts/calcular_drift.py [--ref resultados/referencia.csv] [--prod resultados/producao.csv] [--graficos docs/img] [--seed 0]
```

| Opção | Padrão | Significado |
|---|---|---|
| `--ref` / `--prod` | `resultados/referencia.csv` / `resultados/producao.csv` | CSVs do passo 4 |
| `--graficos` | (desligado) | salva `drift_fase_dia_prob_alto.png` (barras de `fase_dia` + ECDFs de `prob_alto`) |
| `--seed` | 0 | semente do cálculo do ruído do PSI |

**Variáveis e método.** São as escolhidas na Parte 1 ([RASTRO.md §3](RASTRO.md)). A regra do enunciado está em `estatisticas.eh_continua()`: variável real, ou inteira com range > 100, é contínua e usa KS; o resto usa PSI.

| Variável | Papel | Tipo | Método |
|---|---|---|---|
| `fase_dia` | entrada (feature mais importante do modelo) | categórica, 4 valores | **PSI** |
| `prob_alto` | saída (ordena a priorização de viaturas) | contínua em [0, 1] | **KS** |

**Como ler:**
- **PSI** (Population Stability Index) = Σ (q − p)·ln(q/p) sobre as categorias, com p = proporção na referência e q = na produção. Faixas usuais: **< 0,10 estável**, **0,10–0,25 moderado**, **> 0,25 drift**. O script mostra a contribuição de cada categoria (quem puxa o PSI) e o **ruído p95**: o PSI que aparece só por acaso, sorteando n pedidos da própria referência 200 vezes. Um PSI abaixo do ruído não permite concluir nada.
- **KS** (Kolmogorov–Smirnov): **D** é a maior distância vertical entre as duas distribuições acumuladas (ECDFs), indo de 0 (iguais) a 1 (sem sobreposição). O script diz **onde** essa distância ocorre. Se p < 0,05, a diferença não se explica pelo acaso. A leitura usada é D < 0,1 fraca, 0,1–0,2 moderada e > 0,2 forte.
- A distribuição de `nivel` (BAIXO/MEDIO/ALTO) por conjunto é impressa como contexto.

`scripts/estatisticas.py` reúne as funções usadas pelos dois relatórios e pelo dashboard (`resumo_latencia`, `ks`, `psi_detalhado`, `eh_continua`). O PSI reaproveita a mesma implementação da Parte 1 (`scripts/analisar_rastro.py`).

---

## 6. Dashboard Streamlit (`dashboard/app.py`)

```bash
uv run streamlit run dashboard/app.py          # abre em http://localhost:8501
```

| Onde | O que faz |
|---|---|
| **Barra lateral** | URL do serviço, pastas de conjuntos e resultados, caminho do rastro, limite do SLA |
| **Aba Coleta** | *Montar conjuntos* (com n e seed escolhidos), pré-visualização dos CSVs e *Submeter referência e produção*, com barra de progresso. Exige o serviço no ar. Grava em `resultados/` |
| **Aba Latência** | p50, p90, p95, p99 e máximo; veredito do SLA (verde ou vermelho); boxplot e violino interativos (passe o mouse); tabela completa |
| **Aba Drift** | PSI de `fase_dia` com barras lado a lado e a contribuição de cada categoria; KS de `prob_alto` com as ECDFs sobrepostas e o segmento D desenhado onde a distância é máxima |

As abas Latência e Drift só leem `resultados/*.csv`, então funcionam sem o serviço. A coleta de estatísticas de uso do Streamlit está desligada em `.streamlit/config.toml`.

Se o Streamlit encerrar com `OpenBLAS error: Memory allocation still failed`, rode com `OPENBLAS_NUM_THREADS=1` (no PowerShell: `$env:OPENBLAS_NUM_THREADS=1`).

---

## 7. Com Docker

O serviço roda no container, e os scripts rodam no **host**, que enxerga o rastro pelo volume `./logs`:

```bash
docker compose up --build -d
uv sync --locked --group analise
uv run python scripts/submeter_conjunto.py conjuntos/referencia.csv --url http://localhost:3000
```

As dependências de análise não estão na imagem, então não use `docker compose exec` para estes scripts.

## 8. Arquivos

```
conjuntos/referencia.csv, producao.csv     # passo 2 (versionados)
resultados/referencia.csv, producao.csv    # passos 1 e 3: uma linha por pedido (versionados)
resultados/latencia_percentis.csv          # tabela de percentis
docs/img/latencia_boxplot.png, latencia_violino.png, drift_fase_dia_prob_alto.png
scripts/montar_conjuntos.py  submeter_conjunto.py  relatorio_latencia.py  calcular_drift.py  estatisticas.py
dashboard/app.py
```
