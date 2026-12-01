"""
DetectaRisco - AV2 Parte 2, passo 2: monta os conjuntos de REFERENCIA e de
PRODUCAO que serao submetidos ao servidor.

Cada conjunto e um CSV com os 5 campos do payload de POST /estimar_risco
(uf, br, km, dia_semana, fase_dia), uma linha por pedido. Todas as linhas sao
validas e caem dentro da malha avaliavel (nenhuma resposta INSUFICIENTE nem
HTTP 400): o objetivo e comparar distribuicoes, nao testar erro.

  referencia  amostra UNIFORME do conjunto de TREINO. O split e recriado com a
              mesma funcao e os mesmos parametros do treino (src/train.py,
              dividir(), GroupShuffleSplit por trecho, test_size e seed lidos de
              models/metadata.json). E o "mundo que o modelo conhece".

  producao    simula o uso real: o gestor da PRF consulta sobretudo onde e
              quando ja houve acidente. Uma fracao (--frac-exploratoria, 30 %)
              e de consultas exploratorias, uniformes; o resto e sorteado com
              peso igual ao historico de acidentes do trecho-periodo
              (tp_n_acidentes). O sorteio usa o universo inteiro, inclusive os
              trechos do conjunto de teste, que o modelo nunca viu.

Exemplos:
    uv run python scripts/montar_conjuntos.py                 # 300 + 300, seed 2026
    uv run python scripts/montar_conjuntos.py --n 500 --seed 7
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

import pandas as pd

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from gerar_carga import montar_trecho  # noqa: E402  (mesma pasta)
from src.train import dividir  # noqa: E402

COLUNAS = ["uf", "br", "km", "dia_semana", "fase_dia"]


def split_treino() -> tuple[pd.DataFrame, pd.DataFrame]:
    metadata = json.loads((RAIZ / "models" / "metadata.json").read_text(encoding="utf-8"))
    # "GroupShuffleSplit por trecho, test_size=0.25, seed=42"
    params = dict(p.split("=") for p in metadata["split"].replace(",", " ").split() if "=" in p)
    perfis = pd.read_parquet(RAIZ / "models" / "perfis.parquet")
    treino, _ = dividir(perfis, float(params["test_size"]), int(params["seed"]))
    return perfis, treino


def para_payload(linhas: pd.DataFrame, rng: random.Random) -> pd.DataFrame:
    return pd.DataFrame([montar_trecho(linha, rng) for linha in linhas.itertuples()], columns=COLUNAS)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--n", type=int, default=300, help="pedidos por conjunto (minimo 100)")
    parser.add_argument("--frac-exploratoria", type=float, default=0.30,
                        help="fracao uniforme dentro do conjunto de producao")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--saida", type=Path, default=RAIZ / "conjuntos")
    args = parser.parse_args(argv)
    if args.n < 100:
        parser.error("o enunciado pede pelo menos 100 inputs por conjunto")

    rng = random.Random(args.seed)
    perfis, treino = split_treino()

    ref = treino.sample(args.n, random_state=args.seed)

    n_expl = round(args.n * args.frac_exploratoria)
    expl = perfis.sample(n_expl, random_state=args.seed + 1)
    focada = perfis.sample(args.n - n_expl, weights=perfis["tp_n_acidentes"], random_state=args.seed + 2)
    prod = pd.concat([expl, focada]).sample(frac=1, random_state=args.seed + 3)  # embaralha

    args.saida.mkdir(parents=True, exist_ok=True)
    for nome, linhas in (("referencia", ref), ("producao", prod)):
        destino = args.saida / f"{nome}.csv"
        para_payload(linhas, rng).to_csv(destino, index=False, encoding="utf-8")
        fases = (linhas["fase_dia"].value_counts(normalize=True).round(2).to_dict())
        print(f"{destino.relative_to(RAIZ)}: {len(linhas)} pedidos | fase_dia {fases}")

    chaves_treino = set(zip(treino.uf, treino.br, treino.km_bin))
    fora = sum((u, b, k) not in chaves_treino for u, b, k in zip(prod.uf, prod.br, prod.km_bin))
    print(f"producao: {fora} pedidos ({fora / len(prod):.0%}) em trechos que o modelo nao viu no treino")
    return 0


if __name__ == "__main__":
    sys.exit(main())
