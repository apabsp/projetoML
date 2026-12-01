"""
DetectaRisco - dashboard de monitoramento da AV2 Parte 2 (Streamlit).

Faz o mesmo que os scripts de scripts/, numa tela so:
  Coleta    monta os conjuntos e submete referencia e producao ao servico;
  Latencia  percentis (p50/p90/p95/p99), SLA, boxplot e violino;
  Drift     PSI de fase_dia (entrada) e KS de prob_alto (saida).

Uso (com o servico no ar para a aba Coleta; as outras so leem resultados/):
    uv run streamlit run dashboard/app.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))

import montar_conjuntos  # noqa: E402
from analisar_rastro import DIR_LOGS  # noqa: E402
from calcular_drift import analisar  # noqa: E402
from estatisticas import COR, ecdf, tabela_latencia, veredito_sla  # noqa: E402
from submeter_conjunto import submeter  # noqa: E402

NOMES = ["referencia", "producao"]
ESCALA_COR = alt.Scale(domain=NOMES, range=[COR[n] for n in NOMES])
MEDIDAS = {"latencia_cliente_ms": "cliente (ponta a ponta)", "latencia_servidor_ms": "servidor (middleware)"}

st.set_page_config(page_title="DetectaRisco: monitoramento", layout="wide")
st.title("DetectaRisco: monitoramento de POST /estimar_risco")

with st.sidebar:
    st.header("Configuração")
    url = st.text_input("URL do serviço", "http://127.0.0.1:3000")
    dir_conj = Path(st.text_input("Pasta dos conjuntos", str(RAIZ / "conjuntos")))
    dir_res = Path(st.text_input("Pasta dos resultados", str(RAIZ / "resultados")))
    log = Path(st.text_input("Rastro do serviço", str(DIR_LOGS / "inferencia.jsonl")))
    sla = st.number_input("SLA do p95 (ms)", min_value=1.0, value=400.0, step=10.0)


@st.cache_data
def ler(caminho: str, mtime: float) -> pd.DataFrame:  # mtime invalida o cache quando o CSV muda
    return pd.read_csv(caminho)


def resultados() -> dict[str, pd.DataFrame]:
    achados = {}
    for n in NOMES:
        c = dir_res / f"{n}.csv"
        if c.exists():
            df = ler(str(c), c.stat().st_mtime)
            achados[n] = df[df.http_status == 200]
    return achados


aba_coleta, aba_lat, aba_drift = st.tabs(["Coleta", "Latência", "Drift (KS / PSI)"])

# ------------------------------------------------------------------ coleta
with aba_coleta:
    st.markdown("**1. Conjuntos.** Referência = amostra uniforme do conjunto de treino. Produção = 70 % "
                "ponderado pelo histórico de acidentes do trecho-período, 30 % exploratório.")
    c1, c2, c3 = st.columns(3)
    n = c1.number_input("pedidos por conjunto", min_value=100, value=300, step=50)
    seed = c2.number_input("seed", value=2026, step=1)
    if c3.button("Montar conjuntos"):
        montar_conjuntos.main(["--n", str(n), "--seed", str(seed), "--saida", str(dir_conj)])
        st.success(f"conjuntos gravados em {dir_conj}")
    for nome in NOMES:
        c = dir_conj / f"{nome}.csv"
        if c.exists():
            with st.expander(f"{nome}.csv ({len(pd.read_csv(c))} pedidos)"):
                st.dataframe(pd.read_csv(c), height=220, width="stretch")

    st.markdown("**2. Submissão.** Envio sequencial, com 5 pedidos de aquecimento descartados. O tempo é medido "
                "no cliente, e `prob_alto` e a latência do servidor vêm do rastro.")
    if st.button("Submeter referência e produção", type="primary"):
        for nome in NOMES:
            barra = st.progress(0.0, text=f"{nome}: enviando...")
            try:
                df = submeter(pd.read_csv(dir_conj / f"{nome}.csv"), url, log,
                              progresso=lambda i, tot, b=barra, nm=nome: b.progress(i / tot, f"{nm}: {i}/{tot}"))
            except SystemExit as erro:
                st.error(str(erro))
                st.stop()
            dir_res.mkdir(parents=True, exist_ok=True)
            df.to_csv(dir_res / f"{nome}.csv", index=False, encoding="utf-8")
            barra.progress(1.0, f"{nome}: {len(df)} respostas, HTTP {df.http_status.value_counts().to_dict()}")
        st.success("Pronto. Veja as abas Latência e Drift.")

dados = resultados()
if not dados:
    for aba in (aba_lat, aba_drift):
        aba.info(f"Nenhum resultado em {dir_res}. Use a aba Coleta (com o serviço no ar).")
    st.stop()

# ------------------------------------------------------------------ latencia
with aba_lat:
    tab = tabela_latencia(dados)
    total = tab[(tab.medida == "cliente")].iloc[-1]
    st.subheader(f"Tempo de resposta visto pelo cliente ({int(total.n)} pedidos)")
    cols = st.columns(5)
    for col, (rot, chave) in zip(cols, [("p50 (mediana)", "p50"), ("p90", "p90"), ("p95", "p95"),
                                       ("p99", "p99"), ("máximo", "max")]):
        col.metric(rot, f"{total[chave]:.1f} ms")
    (st.success if total.p95 < sla else st.error)(veredito_sla(total.p95, sla))

    longo = pd.concat([df.assign(conjunto=n) for n, df in dados.items()])
    longo = longo.melt(id_vars=["conjunto"], value_vars=list(MEDIDAS), var_name="medida", value_name="ms")
    longo["medida"] = longo["medida"].map(MEDIDAS)
    x = alt.X("ms:Q", title="tempo de resposta (ms)", scale=alt.Scale(zero=True))

    st.markdown("**Boxplot**: caixa = Q1 a Q3, traço = mediana, bigodes = 1,5×IQR, pontos = outliers.")
    box = (alt.Chart(longo).mark_boxplot(size=26, extent=1.5, median={"color": "#191919", "strokeWidth": 2},
                                         outliers={"size": 18, "opacity": 0.6})
           .encode(x=x, y=alt.Y("conjunto:N", title=None, sort=NOMES),
                   color=alt.Color("conjunto:N", scale=ESCALA_COR, legend=alt.Legend(orient="top", title=None)))
           .properties(height=130).facet(column=alt.Column("medida:N", title=None, sort=list(MEDIDAS.values()))))
    st.altair_chart(box, width="content")

    st.markdown("**Violino**: a largura é a densidade, ou seja, onde os tempos se concentram. "
                "Mostra modas e caudas que o boxplot resume.")
    violino = (alt.Chart(longo)
               .transform_density("ms", groupby=["medida", "conjunto"], as_=["ms", "densidade"],
                                  bandwidth=0.6, extent=[float(longo.ms.min()) * 0.9, float(longo.ms.max()) * 1.02])
               .mark_area(orient="vertical", opacity=0.55, interpolate="monotone")
               .encode(x=alt.X("ms:Q", title="tempo de resposta (ms)"),
                       y=alt.Y("densidade:Q", stack="center", axis=None),
                       color=alt.Color("conjunto:N", scale=ESCALA_COR, legend=alt.Legend(orient="top", title=None)),
                       tooltip=[alt.Tooltip("conjunto:N"), alt.Tooltip("ms:Q", format=".1f"),
                                alt.Tooltip("densidade:Q", format=".3f")])
               .properties(height=90, width=420)
               .facet(row=alt.Row("conjunto:N", title=None, sort=NOMES),
                      column=alt.Column("medida:N", title=None, sort=list(MEDIDAS.values()))))
    st.altair_chart(violino, width="content")

    st.markdown("**Tabela completa (ms)**")
    st.dataframe(tab.drop(columns=["acima_p90"]).round(2), width="stretch", hide_index=True)
    st.caption(f"Percentis não paramétricos (interpolação linear, a mesma do numpy). Com n = {int(total.n)}, "
               f"só {int(total.acima_p99)} pedidos ficam acima do p99, por isso ele é a estatística mais instável. "
               "A diferença entre cliente e servidor é o custo de HTTP, rede local e agendador do sistema operacional.")

# ------------------------------------------------------------------ drift
with aba_drift:
    if len(dados) < 2:
        st.info("São necessários os dois conjuntos (referência e produção).")
        st.stop()
    ref, prod = dados["referencia"].query("status == 'ok'"), dados["producao"].query("status == 'ok'")
    a_psi, a_ks = analisar(ref, prod)
    c1, c2 = st.columns(2)

    with c1:
        st.subheader("Entrada: fase_dia → PSI")
        st.metric("PSI", f"{a_psi['valor']:.3f}", help="< 0,10 estável | 0,10 a 0,25 moderado | > 0,25 drift")
        st.write(f"**{a_psi['leitura']}**. O ruído p95 para n = {len(prod)} é {a_psi['ruido_p95']:.3f} "
                 "(o PSI que surge só por acaso, sem drift).")
        t = a_psi["detalhe"].reset_index(names="fase_dia")
        barras = (alt.Chart(t.melt(id_vars="fase_dia", value_vars=NOMES, var_name="conjunto", value_name="fração"))
                  .mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
                  .encode(x=alt.X("fase_dia:N", title=None, sort=list(t.fase_dia)),
                          xOffset=alt.XOffset("conjunto:N", sort=NOMES),
                          y=alt.Y("fração:Q", axis=alt.Axis(format="%"), title=None),
                          color=alt.Color("conjunto:N", scale=ESCALA_COR, legend=alt.Legend(orient="top", title=None)),
                          tooltip=["fase_dia", "conjunto", alt.Tooltip("fração:Q", format=".1%")])
                  .properties(height=280))
        st.altair_chart(barras, width="stretch")
        st.dataframe(t.assign(referencia=t.referencia.map("{:.1%}".format),
                              producao=t.producao.map("{:.1%}".format),
                              contribuicao_psi=t.contribuicao_psi.round(4)),
                     hide_index=True, width="stretch")

    with c2:
        st.subheader("Saída: prob_alto → KS")
        k = a_ks["detalhe"]
        st.metric("Distância KS (D)", f"{k['D']:.3f}", help="maior distância vertical entre as ECDFs")
        st.write(f"**{a_ks['leitura']}**: p = {k['p_valor']:.1e}. Medianas: referência "
                 f"{ref.prob_alto.median():.3f}, produção {prod.prob_alto.median():.3f}.")
        grade = np.linspace(0, 1, 401)
        curvas = pd.concat([pd.DataFrame({"prob_alto": grade, "fração acumulada": ecdf(d.prob_alto, grade),
                                          "conjunto": n}) for n, d in (("referencia", ref), ("producao", prod))])
        hover = alt.selection_point(fields=["prob_alto"], nearest=True, on="pointerover", empty=False)
        base = alt.Chart(curvas).encode(x=alt.X("prob_alto:Q", scale=alt.Scale(domain=[0, 1])))
        linhas = base.mark_line(interpolate="step-after", strokeWidth=2).encode(
            y=alt.Y("fração acumulada:Q", scale=alt.Scale(domain=[0, 1])),
            color=alt.Color("conjunto:N", scale=ESCALA_COR, legend=alt.Legend(orient="top", title=None)))
        regua = base.mark_rule(color="#999999").encode(
            opacity=alt.condition(hover, alt.value(1), alt.value(0)),
            tooltip=[alt.Tooltip("prob_alto:Q", format=".3f")]).add_params(hover)
        pontos = linhas.mark_point(size=50, filled=True).encode(
            opacity=alt.condition(hover, alt.value(1), alt.value(0)),
            tooltip=["conjunto", alt.Tooltip("prob_alto:Q", format=".3f"),
                     alt.Tooltip("fração acumulada:Q", format=".2f")])
        fr = float(ecdf(ref.prob_alto, np.array([k["onde"]]))[0])
        fp = float(ecdf(prod.prob_alto, np.array([k["onde"]]))[0])
        d_regua = alt.Chart(pd.DataFrame({"x": [k["onde"]], "y": [min(fr, fp)], "y2": [max(fr, fp)]})).mark_rule(
            color="#191919", strokeWidth=2).encode(x="x:Q", y="y:Q", y2="y2:Q")
        d_texto = alt.Chart(pd.DataFrame({"x": [k["onde"]], "y": [(fr + fp) / 2], "t": [f" D = {k['D']:.3f}"]})) \
            .mark_text(align="left", dx=4, color="#191919").encode(x="x:Q", y="y:Q", text="t:N")
        st.altair_chart((linhas + regua + pontos + d_regua + d_texto).properties(height=320),
                        width="stretch")

    st.caption("Regra do enunciado: variável real, ou inteira com range > 100 → contínua → KS; caso contrário → PSI. "
               "fase_dia é categórica (4 valores) e prob_alto é contínua em [0, 1]. "
               "Distribuição de nível: referência "
               f"{ref.nivel.value_counts(normalize=True).round(2).to_dict()}, produção "
               f"{prod.nivel.value_counts(normalize=True).round(2).to_dict()}.")
