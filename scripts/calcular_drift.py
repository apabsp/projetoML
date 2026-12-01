"""
DetectaRisco - AV2 Parte 2, passo 3: compara as respostas do conjunto de
REFERENCIA com as do conjunto de PRODUCAO nas duas variaveis monitoradas
escolhidas na Parte 1 (docs/RASTRO.md):

  entrada  fase_dia   categorica (4 valores)  -> PSI
           a feature mais importante do modelo (importancia por permutacao 0,062)
  saida    prob_alto  continua em [0, 1]      -> KS
           a probabilidade de ALTO, que ordena a priorizacao de viaturas

A escolha KS x PSI segue a regra do enunciado (estatisticas.eh_continua):
real, ou inteira com range > 100 -> continua -> KS; senao -> PSI.

Entrada: os CSVs de submeter_conjunto.py (os valores vem do rastro do servidor).

Exemplos:
    uv run python scripts/calcular_drift.py
    uv run python scripts/calcular_drift.py --ref resultados/referencia.csv --prod resultados/producao.csv --graficos docs/img
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from estatisticas import (COR, GRADE, TINTA, TINTA_2, ecdf, eh_continua, ks, leitura_ks,  # noqa: E402
                          leitura_psi, psi_detalhado)

RAIZ = Path(__file__).resolve().parents[1]
VARIAVEIS = {"fase_dia_norm": ("fase_dia", "entrada"), "prob_alto": ("prob_alto", "saida")}


def analisar(ref: pd.DataFrame, prod: pd.DataFrame, seed: int = 0) -> list[dict]:
    resultado = []
    for coluna, (nome, papel) in VARIAVEIS.items():
        r, p = ref[coluna].dropna(), prod[coluna].dropna()
        if eh_continua(r):
            k = ks(r, p)
            resultado.append({"variavel": nome, "papel": papel, "metodo": "KS", "valor": k["D"],
                              "p_valor": k["p_valor"], "detalhe": k,
                              "leitura": leitura_ks(k["D"], k["p_valor"])})
        else:
            total, ruido, tab = psi_detalhado(r, p, seed)
            resultado.append({"variavel": nome, "papel": papel, "metodo": "PSI", "valor": total,
                              "ruido_p95": ruido, "detalhe": tab, "leitura": leitura_psi(total)})
    return resultado


def _limpar(ax) -> None:
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    ax.tick_params(colors=TINTA_2, labelsize=9, length=0)
    ax.set_axisbelow(True)


def graficos(ref: pd.DataFrame, prod: pd.DataFrame, analise: list[dict], destino: Path) -> Path:
    destino.mkdir(parents=True, exist_ok=True)
    a_psi = next(a for a in analise if a["metodo"] == "PSI")
    a_ks = next(a for a in analise if a["metodo"] == "KS")
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10, 3.6))

    tab = a_psi["detalhe"]
    x = np.arange(len(tab))
    for i, nome in enumerate(("referencia", "producao")):
        barras = ax1.bar(x + (i - 0.5) * 0.38, tab[nome], width=0.36, color=COR[nome], label=nome,
                         edgecolor="white", linewidth=2)
        ax1.bar_label(barras, [f"{v:.0%}" for v in tab[nome]], fontsize=8, color=TINTA_2, padding=2)
    ax1.set_xticks(x, tab.index)
    ax1.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1, decimals=0))
    ax1.grid(axis="y", color=GRADE)
    ax1.set_title(f"Entrada fase_dia: PSI = {a_psi['valor']:.3f} ({a_psi['leitura']})",
                  loc="left", fontsize=10, color=TINTA)
    ax1.legend(frameon=False, fontsize=8, loc="upper left")
    _limpar(ax1)

    k = a_ks["detalhe"]
    grade = np.linspace(0, 1, 501)
    for nome, df in (("referencia", ref), ("producao", prod)):
        ax2.step(grade, ecdf(df["prob_alto"], grade), where="post", color=COR[nome], linewidth=2, label=nome)
    fr, fp = ecdf(ref["prob_alto"], np.array([k["onde"]]))[0], ecdf(prod["prob_alto"], np.array([k["onde"]]))[0]
    ax2.annotate("", xy=(k["onde"], fp), xytext=(k["onde"], fr),
                 arrowprops={"arrowstyle": "<->", "color": TINTA, "linewidth": 1.2})
    ax2.text(k["onde"] + 0.02, (fr + fp) / 2, f"D = {k['D']:.3f}", fontsize=9, color=TINTA, va="center")
    ax2.set_xlabel("prob_alto", color=TINTA_2, fontsize=9)
    ax2.set_ylabel("fração acumulada (ECDF)", color=TINTA_2, fontsize=9)
    ax2.grid(color=GRADE)
    ax2.set_title(f"Saída prob_alto: KS D = {k['D']:.3f} (p = {k['p_valor']:.1e})",
                  loc="left", fontsize=10, color=TINTA)
    ax2.legend(frameon=False, fontsize=8, loc="lower right")
    _limpar(ax2)

    fig.tight_layout()
    arquivo = destino / "drift_fase_dia_prob_alto.png"
    fig.savefig(arquivo, dpi=150, facecolor="white")
    plt.close(fig)
    return arquivo


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ref", type=Path, default=RAIZ / "resultados" / "referencia.csv")
    parser.add_argument("--prod", type=Path, default=RAIZ / "resultados" / "producao.csv")
    parser.add_argument("--graficos", type=Path, default=None, help="pasta para o PNG de barras + ECDF")
    parser.add_argument("--seed", type=int, default=0, help="semente do ruido do PSI")
    args = parser.parse_args(argv)

    ref = pd.read_csv(args.ref).query("status == 'ok'")
    prod = pd.read_csv(args.prod).query("status == 'ok'")
    print(f"referencia: {len(ref)} respostas ok ({args.ref.name}) | producao: {len(prod)} ({args.prod.name})\n")

    analise = analisar(ref, prod, args.seed)
    for a in analise:
        print(f"== {a['variavel']} ({a['papel']}) -> {a['metodo']}")
        if a["metodo"] == "PSI":
            tab = a["detalhe"].copy()
            print(tab.assign(referencia=tab.referencia.map("{:.1%}".format),
                             producao=tab.producao.map("{:.1%}".format),
                             contribuicao_psi=tab.contribuicao_psi.round(4)).to_string())
            print(f"PSI = {a['valor']:.4f} -> {a['leitura']}  "
                  f"(ruido p95 para n={len(prod)}: {a['ruido_p95']:.4f}; "
                  f"{'ACIMA' if a['valor'] > a['ruido_p95'] else 'abaixo'} do ruido)")
        else:
            k = a["detalhe"]
            print(f"mediana prob_alto: referencia {ref.prob_alto.median():.3f} | producao {prod.prob_alto.median():.3f}")
            print(f"KS D = {k['D']:.4f}, p = {k['p_valor']:.2e}  (maior distancia entre as ECDFs em "
                  f"prob_alto = {k['onde']:.3f}) -> {a['leitura']}")
        print()

    print("Leitura:")
    print("  PSI: < 0,10 estavel | 0,10-0,25 moderado | > 0,25 drift. Ruido p95 = PSI que aparece so por")
    print("       acaso com esse N, sorteando da propria referencia; abaixo dele nao se conclui nada.")
    print("  KS D: maior distancia vertical entre as duas distribuicoes acumuladas (0 = iguais, 1 = disjuntas);")
    print("       p < 0,05 -> a diferenca nao e explicada pelo acaso da amostragem.")
    print("  nivel (saida categorica) por conjunto:",
          {n: d.nivel.value_counts(normalize=True).round(2).to_dict() for n, d in (("ref", ref), ("prod", prod))})

    if args.graficos:
        print(f"\ngrafico salvo em {graficos(ref, prod, analise, args.graficos)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
