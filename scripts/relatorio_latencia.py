"""
DetectaRisco - AV2 Parte 2, passo 1: relatorio NAO parametrico do tempo de
resposta de POST /estimar_risco, a partir dos CSVs de submeter_conjunto.py.

Imprime, para cada conjunto e para o total, min, p25, p50 (mediana), p75,
p90, p95, p99, max, IQR e a cauda (p99/p50), separando:
  cliente   ponta a ponta, medido por quem chama (o que o SLA enxerga);
  servidor  medido dentro do servico, no middleware (sem rede nem cliente).
Depois confere o p95 do cliente contra o SLA (--sla-ms) e, se --graficos,
salva boxplot e grafico de violino em PNG.

Exemplos:
    uv run python scripts/relatorio_latencia.py resultados/referencia.csv resultados/producao.csv
    uv run python scripts/relatorio_latencia.py resultados/referencia.csv --sla-ms 50 --graficos docs/img
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from estatisticas import COR, GRADE, TINTA, TINTA_2, tabela_latencia, veredito_sla  # noqa: E402


def carregar(caminhos: list[Path]) -> dict[str, pd.DataFrame]:
    resultados = {}
    for c in caminhos:
        df = pd.read_csv(c)
        ok = df[df["http_status"] == 200]
        if len(ok) < len(df):
            print(f"aviso: {c.name}: {len(df) - len(ok)} pedidos sem HTTP 200 ficaram de fora")
        resultados[c.stem] = ok
    return resultados


def _eixo(ax, titulo: str) -> None:
    ax.set_title(titulo, loc="left", fontsize=10, color=TINTA)
    ax.set_xlabel("tempo de resposta (ms)", color=TINTA_2, fontsize=9)
    ax.grid(axis="x", color=GRADE, linewidth=0.8)
    ax.set_axisbelow(True)
    for lado in ("top", "right", "left"):
        ax.spines[lado].set_visible(False)
    ax.tick_params(colors=TINTA_2, labelsize=9, length=0)


def graficos(resultados: dict[str, pd.DataFrame], destino: Path, sla_ms: float | None) -> list[Path]:
    """Boxplot e violino lado a lado: uma linha por conjunto, um painel por medida."""
    destino.mkdir(parents=True, exist_ok=True)
    nomes = list(resultados)
    cores = [COR.get(n, TINTA_2) for n in nomes]
    medidas = [("latencia_cliente_ms", "cliente (ponta a ponta)"),
               ("latencia_servidor_ms", "servidor (middleware)")]
    salvos = []
    for tipo in ("boxplot", "violino"):
        fig, eixos = plt.subplots(1, 2, figsize=(10, 1.2 + 0.9 * len(nomes)), sharex=True)
        topo = max(resultados[n][c].max() for n in nomes for c, _ in medidas)
        for ax, (coluna, rotulo) in zip(eixos, medidas):
            dados = [resultados[n][coluna].dropna() for n in nomes]
            pos = list(range(1, len(nomes) + 1))
            if tipo == "boxplot":
                b = ax.boxplot(dados, positions=pos, orientation="horizontal", widths=0.5, patch_artist=True,
                               whis=1.5, showfliers=True,
                               medianprops={"color": TINTA, "linewidth": 2},
                               flierprops={"marker": "o", "markersize": 4, "alpha": 0.6,
                                           "markeredgewidth": 0})
                for caixa, flier, cor in zip(b["boxes"], b["fliers"], cores):
                    caixa.set(facecolor=cor + "55", edgecolor=cor, linewidth=1.5)
                    flier.set(markerfacecolor=cor)
                for parte in ("whiskers", "caps"):
                    for linha, cor in zip(b[parte], [c for c in cores for _ in (0, 1)]):
                        linha.set(color=cor, linewidth=1.5)
            else:
                v = ax.violinplot(dados, positions=pos, orientation="horizontal", widths=0.8,
                                  showmedians=True, showextrema=False, quantiles=[[.25, .75, .95]] * len(dados))
                for corpo, cor in zip(v["bodies"], cores):
                    corpo.set(facecolor=cor, edgecolor=cor, alpha=0.45)
                v["cmedians"].set(color=TINTA, linewidth=2)
                v["cquantiles"].set(color=TINTA_2, linewidth=1, linestyle=":")
            ax.set_yticks(pos, nomes)
            ax.set_xlim(0, topo * 1.08)
            if sla_ms and coluna == "latencia_cliente_ms":
                if sla_ms <= topo * 1.08:
                    ax.axvline(sla_ms, color="#ec4647", linewidth=1.5, linestyle="--")
                    ax.text(sla_ms, len(nomes) + 0.45, f" SLA {sla_ms:.0f} ms", color=TINTA,
                            fontsize=8, va="bottom")
                else:  # desenhar a linha espremeria a distribuicao contra o zero
                    ax.text(0.99, 1.02, f"SLA de {sla_ms:.0f} ms fora da escala →", color=TINTA_2,
                            fontsize=8, ha="right", transform=ax.transAxes)
            _eixo(ax, rotulo)
        legenda = ("caixa = Q1–Q3, traço = mediana, bigodes = 1,5×IQR, pontos = outliers"
                   if tipo == "boxplot" else
                   "largura = densidade, traço cheio = mediana, pontilhados = Q1, Q3 e p95")
        fig.suptitle(f"Tempo de resposta de POST /estimar_risco: {tipo}\n{legenda}",
                     x=0.01, ha="left", fontsize=10, color=TINTA)
        fig.tight_layout()
        arquivo = destino / f"latencia_{tipo}.png"
        fig.savefig(arquivo, dpi=150, facecolor="white")
        plt.close(fig)
        salvos.append(arquivo)
    return salvos


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("resultados", type=Path, nargs="+", help="CSVs de submeter_conjunto.py")
    parser.add_argument("--sla-ms", type=float, default=400.0, help="limite do SLA para o p95")
    parser.add_argument("--graficos", type=Path, default=None, help="pasta para boxplot e violino (PNG)")
    parser.add_argument("--csv", type=Path, default=None, help="salva a tabela de percentis em CSV")
    args = parser.parse_args(argv)

    resultados = carregar(args.resultados)
    tabela = tabela_latencia(resultados)
    colunas = ["conjunto", "medida", "n", "min", "p25", "p50", "p75", "p90", "p95", "p99", "max", "IQR", "p99/p50"]
    pd.set_option("display.width", 200)
    print("Tempo de resposta (ms) de POST /estimar_risco\n")
    print(tabela[colunas].round(2).to_string(index=False))

    print("\nSLA (p95 do tempo visto pelo cliente):")
    for _, linha in tabela[tabela.medida == "cliente"].iterrows():
        print(f"  {linha.conjunto:<11} {veredito_sla(linha.p95, args.sla_ms)}")

    total = tabela[tabela.medida == "cliente"].iloc[-1]
    print("\nLeitura:")
    print(f"  p50 = {total.p50:.1f} ms: metade dos pedidos responde em ate esse tempo (pedido tipico).")
    print(f"  p90 = {total.p90:.1f} ms, p95 = {total.p95:.1f} ms, p99 = {total.p99:.1f} ms: "
          f"so 10 %, 5 % e 1 % dos pedidos demoram mais que isso.")
    print(f"  p99/p50 = {total['p99/p50']:.1f}: o quanto a cauda se afasta do tipico "
          f"(perto de 1 = tempo estavel; muito acima = picos esporadicos).")
    print(f"  Com n = {int(total.n)}, acima do p99 ficam so {int(total.acima_p99)} pedidos: o p99 e a "
          f"estatistica menos estavel; o p95 ({int(total.acima_p95)} pedidos acima) e mais confiavel.")
    print("  A diferenca cliente - servidor e o custo de HTTP/rede/serializacao fora do handler.")

    if args.csv:
        tabela.to_csv(args.csv, index=False)
        print(f"\ntabela salva em {args.csv}")
    if args.graficos:
        for arquivo in graficos(resultados, args.graficos, args.sla_ms):
            print(f"grafico salvo em {arquivo}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
