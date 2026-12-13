"""Playbooks prontos com dados fictícios e allowlist por fluxo.

Cada playbook é um plano declarativo: passos com ferramenta e
argumentos (placeholders ``{param:x}`` e ``{trabalho}`` resolvidos
pelo agente). A allowlist limita o que o agente pode chamar naquele
fluxo — mesmo que um planejador (regras ou LLM) sugira outra coisa.
"""

from __future__ import annotations

# Dados FICTÍCIOS de exemplo — nenhum cliente/processo real.
CLIENTE_FICTICIO = {
    "cliente": "Maria Exemplo da Silva (fictícia)",
    "numero_cnj": "0000832-35.2018.4.01.3202",  # exemplo público da wiki CNJ
    "advogado": "Advogado Exemplo (fictício)",
    "oab": "BA 00.000 (fictícia)",
    "vara": "vara de exemplo (fictícia)",
    "pasta_documentos": "examples/documentos-ficticios",
    "data_referencia": None,
    "pergunta_checklist": "o que conferir para habilitar advogado "
                          "em processo e garantir exclusividade das "
                          "intimações?",
}

INTIMACOES_FICTICIAS = [
    {"processo": "exemplo-1", "texto": "Intimação para apresentar "
     "contestação no prazo de 15 dias (fictícia)."},
    {"processo": "exemplo-2", "texto": "Decisão liminar: cumprir em "
     "5 dias, sob pena de multa (fictícia)."},
    {"processo": "exemplo-3", "texto": "Juntada de petição da parte "
     "contrária, sem prazo (fictícia)."},
]

MOVIMENTACOES_FICTICIAS = [
    {"data": "2026-11-02", "nome": "Distribuição (fictícia)"},
    {"data": "2026-11-20", "nome": "Citação expedida (fictícia)"},
    {"data": "2026-12-04", "nome": "Audiência de conciliação "
     "realizada (fictícia)"},
    {"data": "2026-12-10", "nome": "Conclusos para decisão (fictícia)"},
]


def _habilitacao(p: dict) -> list[dict]:
    """Esteira v2: RAG → CNJ → andamento → documentos → minuta →
    pacote conferido → pausa para aprovação do protocolo."""
    return [
        {"ferramenta": "perguntar_rag_esteira",
         "argumentos": {"pergunta": "{param:pergunta_checklist}",
                        "tema": "habilitacao"}},
        {"ferramenta": "validar_cnj",
         "argumentos": {"numero": "{param:numero_cnj}"}},
        {"ferramenta": "explicar_cnj",
         "argumentos": {"numero": "{param:numero_cnj}"}},
        {"ferramenta": "consultar_processo_esteira",
         "argumentos": {"numero": "{param:numero_cnj}",
                        "data_referencia": "{param:data_referencia}"}},
        {"ferramenta": "analisar_documentos",
         "argumentos": {"pasta": "{param:pasta_documentos}",
                        "numero_cnj_esperado": "{param:numero_cnj}"}},
        {"ferramenta": "gerar_minuta_habilitacao",
         "argumentos": {"pasta_saida": "{trabalho}",
                        "cliente": "{param:cliente}",
                        "numero_cnj": "{param:numero_cnj}",
                        "advogado": "{param:advogado}",
                        "oab": "{param:oab}", "vara": "{param:vara}"}},
        {"ferramenta": "montar_pacote_habilitacao",
         "argumentos": {"pasta_saida": "{trabalho}",
                        "numero_cnj": "{param:numero_cnj}",
                        "vara": "{param:vara}", "oab": "{param:oab}"}},
        # Ação definitiva: o agente PARA aqui e pede aprovação humana.
        {"ferramenta": "protocolar_simulado",
         "argumentos": {"descricao": "protocolar petição de habilitação "
                        "(simulado)",
                        "arquivo": "pacote-habilitacao/"
                                   "minuta-habilitacao.md"}},
    ]


def _triagem(p: dict) -> list[dict]:
    return [
        {"ferramenta": "classificar_intimacoes",
         "argumentos": {"intimacoes": "{param:intimacoes}",
                        "data_base": "{param:data_base}"}},
        {"ferramenta": "consultar_checklist",
         "argumentos": {"tema": "diligencia"}},
    ]


def _relatorio(p: dict) -> list[dict]:
    return [
        {"ferramenta": "resumir_andamento",
         "argumentos": {"movimentacoes": "{param:movimentacoes}"}},
        {"ferramenta": "explicar_cnj",
         "argumentos": {"numero": "{param:numero_cnj}"}},
        {"ferramenta": "consultar_processo_esteira",
         "argumentos": {"numero": "{param:numero_cnj}"}},
    ]


PLAYBOOKS: dict[str, dict] = {
    "preparar-habilitacao": {
        "descricao": "Esteira de habilitação: checklist no RAG, "
                     "valida CNJ, consulta andamento, analisa "
                     "documentos, gera minuta e pacote conferido, e "
                     "pausa para aprovação antes do protocolo "
                     "(simulado).",
        "parametros_padrao": dict(CLIENTE_FICTICIO),
        "plano": _habilitacao,
        "allowlist": ["perguntar_rag_esteira", "validar_cnj",
                      "explicar_cnj", "consultar_processo_esteira",
                      "analisar_documentos",
                      "gerar_minuta_habilitacao",
                      "montar_pacote_habilitacao",
                      "protocolar_simulado"],
    },
    "triagem-intimacoes": {
        "descricao": "Classifica intimações fictícias por urgência/prazo "
                     "e monta a fila de trabalho.",
        "parametros_padrao": {"intimacoes": INTIMACOES_FICTICIAS,
                              "data_base": "2026-12-13"},
        "plano": _triagem,
        "allowlist": ["classificar_intimacoes", "consultar_checklist"],
    },
    "relatorio-andamento": {
        "descricao": "Relatório de andamento a partir de movimentações "
                     "fictícias em JSON.",
        "parametros_padrao": {"movimentacoes": MOVIMENTACOES_FICTICIAS,
                              "numero_cnj":
                              CLIENTE_FICTICIO["numero_cnj"]},
        "plano": _relatorio,
        "allowlist": ["resumir_andamento", "explicar_cnj",
                      "consultar_processo_esteira"],
    },
}


def montar(playbook: str, parametros: dict | None = None) -> dict:
    """Devolve {descricao, plano, parametros, allowlist} do playbook."""
    if playbook not in PLAYBOOKS:
        raise ValueError(f"playbook desconhecido: {playbook!r} "
                         f"(use um de {sorted(PLAYBOOKS)})")
    dados = PLAYBOOKS[playbook]
    params = {**dados["parametros_padrao"], **(parametros or {})}
    return {"descricao": dados["descricao"], "plano": dados["plano"](params),
            "parametros": params, "allowlist": list(dados["allowlist"])}
