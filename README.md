# DetectaRisco

API que estima o **nível de risco (BAIXO / MEDIO / ALTO)** de um trecho de rodovia federal (10 km) num dado dia da semana e fase do dia, a partir do histórico de acidentes da PRF (2020–2024). Servida com [BentoML](https://www.bentoml.com/).

- **Decisão apoiada:** onde e quando priorizar o policiamento/fiscalização (quem decide: gestão da PRF por regional/delegacia).
- **Abstenção:** trechos com menos de 10 acidentes no histórico respondem `INSUFICIENTE` em vez de chutar.

## Requisitos

| Item | Versão |
|---|---|
| Python | **3.12** (fixado em `.python-version`; se você não tiver, o `uv` baixa sozinho). 3.14 não é suportado: o `pandas==2.2.3` exigido pelo modelo não tem pacote para ele |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | qualquer versão recente |
| Internet | só na 1ª vez, para baixar as dependências (~1–2 min). Depois tudo roda offline |

O modelo (`models/model.pkl`) **já está no repositório** — não é preciso baixar dados nem treinar nada para servir a API.

## Do `git clone` à primeira predição

```bash
git clone https://github.com/apabsp/projetoML.git
cd projetoML

uv sync --locked                       # instala dependências exatas do uv.lock (~1–2 min na 1ª vez)
uv run bentoml serve src.service:DetectaRiscoService --port 3000   # sobe em ~10 s
```

Quando aparecer `Service detectarisco initialized`, abra **outro terminal** (na pasta do projeto) e rode:

```bash
curl -s -X POST http://localhost:3000/estimar_risco \
  -H "Content-Type: application/json" \
  -d '{"trecho":{"uf":"AC","br":364,"km":125,"dia_semana":"Domingo","fase_dia":"Pleno dia"}}'
```

Resposta esperada:

```json
{"nivel": "ALTO", "score": 0.5266, "fatores": ["horário do dia (fase_dia)", "histórico de acidentes neste trecho-período", "histórico de acidentes neste trecho", "feridos graves acumulados no trecho", "pista dupla"], "jurisdicao": {"uop": "UOP01-DEL01-AC", "delegacia": "DEL01-AC", "regional": "SPRF-AC", "municipio": "RIO BRANCO"}, "model_version": "2026.09.22"}
```

Swagger (documentação interativa, gerada automaticamente): <http://localhost:3000>. Se não subir, os exemplos escritos abaixo bastam.

### Alternativa com Docker (sem instalar Python/uv)

```bash
docker compose up --build
```

Sobe no mesmo endereço (`http://localhost:3000`).

## Contrato da API

### `POST /estimar_risco`

**Entrada** (JSON):

| Campo | Tipo | Exemplo | Observação |
|---|---|---|---|
| `trecho.uf` | string | `"AC"` | sigla da UF |
| `trecho.br` | int | `364` | número da BR |
| `trecho.km` | float | `125` | km da rodovia (agrupado em trechos de 10 km) |
| `trecho.dia_semana` | string | `"Domingo"` | maiúsculas/minúsculas e acentos são normalizados |
| `trecho.fase_dia` | string | `"Pleno dia"` | `Amanhecer`, `Pleno dia`, `Anoitecer`, `Plena noite` |

**Saída — sucesso:**

| Campo | Descrição |
|---|---|
| `nivel` | `BAIXO`, `MEDIO` ou `ALTO` |
| `score` | probabilidade da classe prevista (0–1) |
| `fatores` | 5 fatores mais importantes do modelo (importância global, não explicação individual) |
| `jurisdicao` | UOP, delegacia, regional e município responsáveis pelo trecho |
| `model_version` | versão do modelo que respondeu |

**Saída — abstenção (`INSUFICIENTE`):** `score: null`, `fatores: []`, `jurisdicao: null` e um campo `motivo`. Exemplo (trecho com pouco histórico):

```bash
curl -s -X POST http://localhost:3000/estimar_risco \
  -H "Content-Type: application/json" \
  -d '{"trecho":{"uf":"AC","br":364,"km":25,"dia_semana":"Terça-feira","fase_dia":"Pleno dia"}}'
```

```json
{"nivel": "INSUFICIENTE", "score": null, "motivo": "menos de 10 acidentes registrados neste trecho no historico 2020-2024", "fatores": [], "jurisdicao": null, "model_version": "2026.09.22"}
```

**Entrada inválida:** campo faltando devolve HTTP 400 com a lista dos campos ausentes (validação do pydantic).

Mais dois casos de sucesso:

```bash
# MEDIO
curl -s -X POST http://localhost:3000/estimar_risco -H "Content-Type: application/json" \
  -d '{"trecho":{"uf":"AC","br":317,"km":285,"dia_semana":"Sexta-feira","fase_dia":"Plena noite"}}'
# BAIXO
curl -s -X POST http://localhost:3000/estimar_risco -H "Content-Type: application/json" \
  -d '{"trecho":{"uf":"AC","br":317,"km":65,"dia_semana":"Domingo","fase_dia":"Amanhecer"}}'
```

Respostas completas e screenshots do Swagger em [`evidencias/`](evidencias/).

### Outras rotas

| Rota | Uso |
|---|---|
| `GET /livez`, `GET /readyz` | probes padrão do BentoML |
| `GET /metrics` | métricas no formato Prometheus (ver [Monitoramento](#monitoramento)) |
| `POST /treinar` | retreina o modelo (opcional, ver abaixo) |

## Monitoramento

O serviço registra o que recebe e o que devolve de duas formas:

- **Rastro em arquivo:** `logs/inferencia.jsonl`, append-only, **uma linha JSON por pedido** (inclusive pedidos inválidos). Guarda a entrada, as 10 features mais importantes que o modelo usou, as 3 probabilidades de saída, a latência e a data e hora com microssegundos e fuso. Ao chegar a 10 MB, o arquivo é rotacionado (`.1`…`.5`). Formato e justificativa de cada variável: **[docs/RASTRO.md](docs/RASTRO.md)**.
- **`GET /metrics`:** formato Prometheus, com as métricas do BentoML (latência e contagem por código HTTP) e métricas próprias (`detectarisco_*`: nível previsto, `prob_alto`, tempo do modelo e erros). Como calcular histograma, boxplot e taxa de erros, e por quanto tempo os dados ficam guardados: **[docs/METRICAS.md](docs/METRICAS.md)** e a planilha **[docs/metricas.xlsx](docs/metricas.xlsx)**.

### Gerar carga e ver o rastro evoluir

Com o serviço no ar (seção anterior), abra **dois terminais** na pasta do projeto.

**Terminal A: acompanhar o rastro ao vivo**

```bash
tail -F logs/inferencia.jsonl                          # Linux / macOS / Git Bash (-F segue a rotação)
Get-Content logs\inferencia.jsonl -Wait -Tail 5        # Windows PowerShell
```

**Terminal B: gerar carga**

```bash
uv run python scripts/gerar_carga.py                   # 300 pedidos, mesma distribuição do treino
uv run python scripts/gerar_carga.py --modo drift      # 300 pedidos com padrão de uso deslocado
uv run python scripts/gerar_carga.py --n 0 --taxa 2    # sem fim, 2 pedidos/s (Ctrl+C para parar)
```

Os pedidos são sorteados do conjunto de treino (`models/perfis.parquet`). Em todos os modos, ~5 % caem fora da malha avaliável (`INSUFICIENTE`) e ~3 % são inválidos de propósito (HTTP 400), para que a taxa de erros não fique vazia. Opções: `--n`, `--taxa`, `--concorrencia`, `--seed`, `--url` (`--help` para todas).

**Ver as métricas**

```bash
curl -s http://localhost:3000/metrics | grep -E "^(detectarisco_predicoes|bentoml_service_request_total)"
```

No PowerShell, use `curl.exe` em vez de `curl` e troque o `grep -E` por `Select-String "^(detectarisco_predicoes|bentoml_service_request_total)"`.

**Verificar o rastro contra a referência (KS / PSI)**

```bash
uv run python scripts/analisar_rastro.py --ultimos 300
```

A saída mostra, para cada variável de entrada e saída, KS, PSI e o ruído esperado do PSI para o N coletado. Depois do `--modo drift`, as variáveis deslocadas aparecem como `DRIFT`.

**Com Docker:** o rastro aparece em `./logs` no host (volume), e os scripts rodam dentro do container:

```bash
docker compose exec detectarisco python scripts/gerar_carga.py
docker compose exec detectarisco python scripts/analisar_rastro.py --ultimos 300
```

## Monitoramento estatístico (AV2 Parte 2)

Percentis do tempo de resposta de `POST /estimar_risco` e drift entre um conjunto de **referência** (amostra do treino) e um de **produção** (uso realista), nas variáveis escolhidas na Parte 1: **PSI** de `fase_dia` (entrada) e **KS** de `prob_alto` (saída).

- **Relatório (1 página):** [docs/RELATORIO_AV2_P2.md](docs/RELATORIO_AV2_P2.md) ([PDF](docs/RELATORIO_AV2_P2.pdf))
- **Manual detalhado dos scripts e do dashboard:** [docs/MONITORAMENTO_AV2.md](docs/MONITORAMENTO_AV2.md)

Resultado (600 pedidos): p50 11,9 ms, p90 14,2 ms, **p95 23,4 ms**, p99 30,6 ms. Cumpre um SLA de p95 < 400 ms com folga. Drift de uso detectado: PSI(`fase_dia`) = 0,53 e KS(`prob_alto`) D = 0,41.

```bash
uv sync --locked --group analise                                       # scipy, matplotlib, streamlit
# com o serviço no ar:
uv run python scripts/montar_conjuntos.py                              # conjuntos/referencia.csv e producao.csv
uv run python scripts/submeter_conjunto.py conjuntos/referencia.csv    # -> resultados/referencia.csv
uv run python scripts/submeter_conjunto.py conjuntos/producao.csv      # -> resultados/producao.csv
# não precisam do serviço (usam os CSVs versionados):
uv run python scripts/relatorio_latencia.py resultados/referencia.csv resultados/producao.csv --graficos docs/img
uv run python scripts/calcular_drift.py --graficos docs/img
uv run streamlit run dashboard/app.py                                  # dashboard: coleta, latência e drift
```

## Retreinar (opcional)

`POST /treinar` roda o pipeline completo (`build_dataset.py normalize` → `build_dataset.py build` → `train.py`) e recarrega o modelo sem reiniciar o serviço. Requer os CSVs brutos da PRF (variante `todas_causas_tipos`) em `csvs/`.

```bash
curl -s -X POST http://localhost:3000/treinar -H "Content-Type: application/json" -d '{}'
```

Parâmetros opcionais: `forcar_normalizacao`, `km_bin`, `limiar`, `anos_historico`, `ano_alvo`, `test_size`, `seed`. Bloqueia até terminar (segundos se `data/` já tem os parquets; alguns minutos se for reprocessar os CSVs). Chamadas concorrentes recebem "já existe um treinamento em andamento".

## Origem do modelo servido

Modelo: `HistGradientBoostingClassifier` (scikit-learn 1.9.1), versão `2026.09.22`, treinado em 22/09/2026 com `src/train.py` sobre os dados abertos da PRF. Features construídas com acidentes de 2020–2024 e rótulo de risco derivado de 2025; split por trecho (`GroupShuffleSplit`, `test_size=0.25`, `seed=42`). Detalhes, métricas e limitações em `models/metadata.json`.

Limitação declarada: sem dado de exposição (VMDA do DNIT) o modelo mede volume de acidentes, não taxa por veículo-km. Veja também o [guia de arquitetura](docs/ARQUITETURA.md).

## Dados e privacidade

Os dados vêm do portal de dados abertos da PRF. O repositório **não contém dado pessoal**: `models/perfis.parquet` e `models/jurisdicao.parquet` são agregados por trecho (UF, BR, km, dia, fase do dia, contagens e unidades da PRF). Os CSVs brutos (`csvs/`, ~1,2 GB) ficam fora do git.

## Segredos

O projeto não usa chaves, tokens nem senhas. Mesmo assim, `.env` está no `.gitignore` e `.env.example` documenta o padrão (nenhum valor versionado).

## Estrutura

```
src/
├─ service.py         # BentoML: rotas HTTP (/estimar_risco, /treinar, /metrics)
├─ risco.py           # motor de inferência
├─ monitoramento.py   # rastro em arquivo (JSONL) + métricas Prometheus próprias
├─ pipeline.py        # orquestra o retreino
├─ build_dataset.py   # csvs/ -> data/*.parquet
└─ train.py           # data/ -> models/
scripts/
├─ gerar_carga.py               # carga sorteada do conjunto de treino (referência / drift)
├─ analisar_rastro.py           # KS / PSI do rastro contra a referência
├─ gerar_planilha_metricas.py   # dois scrapes do /metrics -> docs/metricas.xlsx
├─ montar_conjuntos.py          # AV2 P2: conjuntos de referência e de produção
├─ submeter_conjunto.py         # AV2 P2: envia um conjunto, mede o tempo e casa com o rastro
├─ relatorio_latencia.py        # AV2 P2: p50/p90/p95/p99, SLA, boxplot e violino
├─ calcular_drift.py            # AV2 P2: PSI(fase_dia) e KS(prob_alto)
└─ estatisticas.py              # funções compartilhadas pelos scripts e pelo dashboard
dashboard/app.py      # Streamlit: coleta, latência e drift
conjuntos/            # conjuntos de referência e de produção (CSV)
resultados/           # uma linha por pedido submetido (CSV)
models/               # model.pkl, metadata.json, perfis.parquet, jurisdicao.parquet
docs/                 # ARQUITETURA.md, RASTRO.md, METRICAS.md, metricas.xlsx, MONITORAMENTO_AV2.md, RELATORIO_AV2_P2.*
logs/                 # inferencia.jsonl (gerado pelo serviço, fora do git)
evidencias/           # curls e screenshots do Swagger
```

CI (`.github/workflows/ci.yml`): a cada push, sobe o serviço com Docker, roda os smoke tests e confere o formato do rastro e as métricas do `/metrics`.

## Uso de IA

| Item | Descrição |
|---|---|
| **Ferramenta** | Claude (Anthropic), via Claude Code |
| **O que foi pedido** | Revisar o repositório a partir da lista de itens obrigatórios e requisitos da entrega. Ajustes no README. |
| **AV2 Parte 2** | Avaliar o estado do projeto frente ao enunciado, planejar e implementar os scripts de conjuntos, submissão, percentis e KS/PSI, o dashboard Streamlit e os gráficos, executar a coleta e redigir o relatório e o manual. A escolha das variáveis monitoradas (`fase_dia`, `prob_alto`) e dos extras foi confirmada pela equipe. |

## Licença

[MIT](LICENSE)
