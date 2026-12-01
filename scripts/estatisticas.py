"""
DetectaRisco - AV2 Parte 2: funcoes estatisticas compartilhadas pelos scripts
de relatorio (relatorio_latencia.py, calcular_drift.py) e pelo dashboard.

Nao e um script: importe as funcoes.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import ks_2samp

from analisar_rastro import leitura_psi, psi, ruido_psi  # mesma conta da Parte 1

RAIZ = Path(__file__).resolve().parents[1]

PERCENTIS = [25, 50, 75, 90, 95, 99]
ORDEM_FASES = ["amanhecer", "pleno dia", "anoitecer", "plena noite"]
COR = {"referencia": "#257de0", "producao": "#f47230"}  # slots 1 e 2 da paleta validada
TINTA, TINTA_2, GRADE = "#191919", "#666666", "#e6e6e6"


# ---------------------------------------------------------------- latencia
def resumo_latencia(serie: pd.Series) -> dict:
    """Estatisticas NAO parametricas: ordem e posicao, sem supor distribuicao.

    Percentil pelo metodo 'linear' (padrao do numpy, o mesmo do Excel
    PERCENTIL.INC). 'acima_pNN' e quantos pedidos ficaram acima de cada
    percentil - com n=300, o p99 se apoia em so 3 pedidos.
    """
    x = serie.dropna().to_numpy(dtype=float)
    q = dict(zip(PERCENTIS, np.percentile(x, PERCENTIS)))
    return {
        "n": len(x),
        "min": x.min(),
        **{f"p{p}": v for p, v in q.items()},
        "max": x.max(),
        "IQR": q[75] - q[25],
        "p99/p50": q[99] / q[50],
        "media": x.mean(),  # parametrica: so para comparar com a mediana
        **{f"acima_p{p}": int((x > q[p]).sum()) for p in (90, 95, 99)},
    }


def tabela_latencia(resultados: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Uma linha por (conjunto, medida): cliente = ponta a ponta, servidor = middleware."""
    linhas = []
    grupos = dict(resultados)
    if len(resultados) > 1:
        grupos["total"] = pd.concat(resultados.values(), ignore_index=True)
    for nome, df in grupos.items():
        for coluna, medida in (("latencia_cliente_ms", "cliente"), ("latencia_servidor_ms", "servidor")):
            if coluna in df:
                linhas.append({"conjunto": nome, "medida": medida, **resumo_latencia(df[coluna])})
    return pd.DataFrame(linhas)


def veredito_sla(p95: float, sla_ms: float) -> str:
    folga = sla_ms - p95
    return (f"p95 = {p95:.1f} ms {'<' if folga > 0 else '>='} SLA de {sla_ms:.0f} ms -> "
            f"{'CUMPRE' if folga > 0 else 'VIOLA'} (folga de {folga:.1f} ms)")


# ---------------------------------------------------------------- drift
def eh_continua(serie: pd.Series) -> bool:
    """Regra do enunciado: real, ou inteira com range > 100 -> continua (KS).
    Caso contrario (texto, ou inteira com poucos valores) -> PSI."""
    if not pd.api.types.is_numeric_dtype(serie):
        return False
    if pd.api.types.is_float_dtype(serie) and not np.allclose(serie.dropna() % 1, 0):
        return True
    return (serie.max() - serie.min()) > 100


def ks(ref: pd.Series, prod: pd.Series) -> dict:
    """Distancia de Kolmogorov-Smirnov: maior distancia vertical entre as ECDFs."""
    r = ks_2samp(ref.dropna(), prod.dropna())
    grade = np.sort(np.concatenate([ref.dropna(), prod.dropna()]))
    dif = np.abs(ecdf(ref, grade) - ecdf(prod, grade))
    return {"D": float(r.statistic), "p_valor": float(r.pvalue), "onde": float(grade[dif.argmax()]),
            "n_ref": int(ref.notna().sum()), "n_prod": int(prod.notna().sum())}


def ecdf(serie: pd.Series, grade: np.ndarray) -> np.ndarray:
    x = np.sort(serie.dropna().to_numpy())
    return np.searchsorted(x, grade, side="right") / len(x)


def leitura_ks(d: float, p: float) -> str:
    if p >= 0.05:
        return "sem evidencia de diferenca (p >= 0,05)"
    return ("diferenca fraca" if d < 0.1 else "diferenca moderada" if d < 0.2 else "diferenca forte (drift)")


def psi_detalhado(ref: pd.Series, prod: pd.Series, seed: int = 0) -> tuple[float, float, pd.DataFrame]:
    """PSI total, ruido p95 para o N de producao e a contribuicao de cada categoria."""
    eps = 1e-4
    p = ref.value_counts(normalize=True)
    q = prod.value_counts(normalize=True)
    ordem = [c for c in ORDEM_FASES if c in p.index.union(q.index)] or list(p.index.union(q.index))
    ordem += [c for c in p.index.union(q.index) if c not in ordem]
    tab = pd.DataFrame({"referencia": p.reindex(ordem, fill_value=0),
                        "producao": q.reindex(ordem, fill_value=0)})
    pc, qc = tab.referencia.clip(lower=eps), tab.producao.clip(lower=eps)
    tab["contribuicao_psi"] = (qc - pc) * np.log(qc / pc)
    total = psi(ref, prod, categorica=True)
    ruido = ruido_psi(ref, len(prod), True, np.random.default_rng(seed))
    return total, ruido, tab


__all__ = ["resumo_latencia", "tabela_latencia", "veredito_sla", "eh_continua", "ks", "ecdf",
           "leitura_ks", "psi_detalhado", "leitura_psi", "PERCENTIS", "ORDEM_FASES", "COR"]
