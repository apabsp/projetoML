"""
DetectaRisco - AV2 Parte 2, passos 1 e 3: submete um conjunto (CSV de
montar_conjuntos.py) a POST /estimar_risco e registra, para cada pedido, o
tempo de resposta e a resposta.

Como mede:
  - envio SEQUENCIAL (um pedido por vez), para o tempo medido ser o de
    atendimento e nao o de espera em fila;
  - alguns pedidos de AQUECIMENTO antes (descartados): o primeiro pedido paga
    conexao e caches frios;
  - latencia_cliente_ms: time.perf_counter() em volta do pedido HTTP inteiro
    (ponta a ponta, o que o cliente sente).

A resposta HTTP traz so nivel e score. As variaveis monitoradas (fase_dia
normalizada e prob_alto) e a latencia medida dentro do servidor estao no
rastro (logs/inferencia.jsonl). Depois do envio, o script le o rastro, pega as
linhas da janela de tempo desta execucao e casa uma a uma, na ordem,
conferindo que a entrada e a mesma. Por isso o servico tem de gravar o rastro
numa pasta que este script enxergue (mesma maquina ou volume do Docker).

Exemplos:
    uv run python scripts/submeter_conjunto.py conjuntos/referencia.csv
    uv run python scripts/submeter_conjunto.py conjuntos/producao.csv --url http://127.0.0.1:3000
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

from analisar_rastro import DIR_LOGS, achatar, ler_rastro

RAIZ = Path(__file__).resolve().parents[1]
CAMPOS = ["uf", "br", "km", "dia_semana", "fase_dia"]


def enviar(url: str, trecho: dict, timeout: float) -> tuple[int, dict, float]:
    corpo = json.dumps({"trecho": trecho}, ensure_ascii=False).encode("utf-8")
    pedido = urllib.request.Request(url, data=corpo, method="POST",
                                    headers={"Content-Type": "application/json; charset=utf-8"})
    inicio = time.perf_counter()
    try:
        with urllib.request.urlopen(pedido, timeout=timeout) as r:
            dados = json.loads(r.read())
            codigo = r.status
    except urllib.error.HTTPError as erro:
        erro.read()
        codigo, dados = erro.code, {}
    return codigo, dados, (time.perf_counter() - inicio) * 1000


def submeter(conjunto: pd.DataFrame, url: str, log: Path, aquecimento: int = 5,
             timeout: float = 10.0, progresso: Callable[[int, int], None] | None = None) -> pd.DataFrame:
    """Envia todas as linhas e devolve um DataFrame com uma linha por pedido."""
    url = url.rstrip("/") + "/estimar_risco"
    trechos = [{**linha, "br": int(linha["br"]), "km": float(linha["km"])}
               for linha in conjunto[CAMPOS].to_dict("records")]
    try:
        for trecho in trechos[:aquecimento]:
            enviar(url, trecho, timeout)
    except urllib.error.URLError as erro:
        raise SystemExit(f"O servico nao respondeu em {url} ({erro.reason}). Ele esta no ar?") from None
    # O middleware grava a linha do rastro DEPOIS de mandar a resposta: espera a
    # ultima do aquecimento chegar ao disco para ela nao cair na janela medida.
    time.sleep(0.5)

    t0 = time.time()
    linhas = []
    for i, trecho in enumerate(trechos, 1):
        codigo, dados, ms = enviar(url, trecho, timeout)
        linhas.append({**trecho, "http_status": codigo, "nivel": dados.get("nivel"),
                       "score": dados.get("score"), "latencia_cliente_ms": round(ms, 3)})
        if progresso:
            progresso(i, len(trechos))
    t1 = time.time()
    time.sleep(0.5)  # o middleware grava a linha ao fim do pedido; da folga ao disco

    return casar_com_rastro(pd.DataFrame(linhas), log, t0, t1)


def casar_com_rastro(resultado: pd.DataFrame, log: Path, t0: float, t1: float) -> pd.DataFrame:
    rastro = ler_rastro(log)
    rastro = rastro[(rastro.ts_epoch >= t0) & (rastro.ts_epoch <= t1 + 1)]
    if len(rastro) != len(resultado):
        raise SystemExit(f"o rastro tem {len(rastro)} linhas na janela desta execucao, esperado "
                         f"{len(resultado)}. Outro cliente usou o servico ao mesmo tempo, ou o log "
                         f"lido ({log}) nao e o do servico (ver DETECTARISCO_LOG_DIR).")
    entradas = pd.json_normalize(rastro["entrada"].tolist())
    for campo in CAMPOS:
        a, b = entradas[campo].to_numpy(), resultado[campo].to_numpy()
        # pd.read_json le floats sem precisao total (0.6 -> 0.6000000000000001)
        iguais = np.isclose(a.astype(float), b.astype(float)) if campo in ("br", "km") else a == b
        if not iguais.all():
            raise SystemExit(f"rastro e pedidos nao casam no campo {campo}; abortando.")

    plano = achatar(rastro)
    resultado["status"] = plano["status"].to_numpy()
    resultado["latencia_servidor_ms"] = plano["latencia_ms"].to_numpy()
    resultado["inferencia_ms"] = rastro["inferencia_ms"].to_numpy() if "inferencia_ms" in rastro else None
    resultado["fase_dia_norm"] = pd.json_normalize(rastro["entrada_norm"].tolist())["fase_dia"].to_numpy()
    for col in ("prob_baixo", "prob_medio", "prob_alto"):
        resultado[col] = plano[col].to_numpy() if col in plano else None
    resultado["ts"] = rastro["ts"].to_numpy()
    return resultado


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("conjunto", type=Path, help="CSV com uf,br,km,dia_semana,fase_dia")
    parser.add_argument("--saida", type=Path, default=None,
                        help="CSV de resultado (padrao: resultados/<nome do conjunto>.csv)")
    parser.add_argument("--url", default="http://127.0.0.1:3000")
    parser.add_argument("--log", type=Path, default=DIR_LOGS / "inferencia.jsonl")
    parser.add_argument("--aquecimento", type=int, default=5, help="pedidos descartados antes de medir")
    parser.add_argument("--timeout", type=float, default=10.0)
    args = parser.parse_args(argv)

    conjunto = pd.read_csv(args.conjunto)
    saida = args.saida or RAIZ / "resultados" / args.conjunto.name
    print(f"{args.conjunto}: {len(conjunto)} pedidos sequenciais -> {args.url} "
          f"(+{args.aquecimento} de aquecimento)")

    def progresso(i, n):
        if i % 50 == 0 or i == n:
            print(f"  {i}/{n}")

    resultado = submeter(conjunto, args.url, args.log, args.aquecimento, args.timeout, progresso)
    saida.parent.mkdir(parents=True, exist_ok=True)
    resultado.to_csv(saida, index=False, encoding="utf-8")
    print(f"\nsalvo em {saida}")
    print("http:", resultado.http_status.value_counts().to_dict(),
          "| status:", resultado.status.value_counts().to_dict())
    lat = resultado.latencia_cliente_ms
    print(f"latencia cliente: mediana {lat.median():.1f} ms | p95 {lat.quantile(.95):.1f} ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
