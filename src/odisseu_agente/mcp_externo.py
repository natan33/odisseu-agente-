"""Ferramentas externas via MCP: os irmãos da suíte Odisseu.

Se ``odisseu-jud-mcp`` e/ou ``odisseu-rag`` estiverem instalados, o
agente pode chamá-los como ferramentas — ex.: consultar andamento real
(DataJud) ou buscar no corpus de leis com citação. Configuração por
variável de ambiente com o comando do servidor:

    ODISSEU_MCP_JUD="odisseu-jud-mcp"
    ODISSEU_MCP_RAG="odisseu-rag-mcp"

Cada ferramenta externa entra no registro com risco declarado
(``leitura`` por padrão; escrita/definitiva só se você declarar).
Sem os irmãos instalados, o agente roda só com as ferramentas
embutidas — nada aqui é obrigatório.
"""

from __future__ import annotations

import asyncio
import os
import shlex
from typing import Any, Callable

from .ferramentas import Ferramenta

# transporte injetável para teste: (comando, ferramenta, argumentos) -> dict
Transporte = Callable[[list[str], str, dict], dict]


def _transporte_mcp(comando: list[str], ferramenta: str,
                    argumentos: dict) -> dict:
    """Chama uma tool MCP via stdio usando o SDK oficial."""
    async def _chamar() -> dict:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        # env herdado: ODISSEU_RAG_DB, DATAJUD_API_KEY etc. precisam
        # chegar ao servidor irmão.
        params = StdioServerParameters(command=comando[0],
                                       args=comando[1:],
                                       env=dict(os.environ))
        async with stdio_client(params) as (leitura, escrita):
            async with ClientSession(leitura, escrita) as sessao:
                await sessao.initialize()
                resultado = await sessao.call_tool(ferramenta, argumentos)
                textos = [c.text for c in resultado.content
                          if getattr(c, "type", "") == "text"]
                erro = getattr(resultado, "is_error", None)
                if erro is None:  # SDK MCP 1.x
                    erro = getattr(resultado, "isError", False)
                return {"conteudo": textos, "erro": bool(erro)}

    return asyncio.run(_chamar())


def ferramenta_externa(nome_local: str, comando: str, tool_mcp: str,
                       risco: str = "leitura",
                       transporte: Transporte | None = None) -> Ferramenta:
    """Cria uma Ferramenta que delega para um servidor MCP externo."""
    argv = shlex.split(comando)
    chamar = transporte or _transporte_mcp

    def _funcao(**argumentos: Any) -> dict:
        return chamar(argv, tool_mcp, argumentos)

    return Ferramenta(nome_local, risco, _funcao,
                      f"Externa via MCP ({comando} → {tool_mcp})")


def ferramentas_dos_irmaos(
        transporte: Transporte | None = None) -> dict[str, Ferramenta]:
    """Monta ferramentas dos irmãos a partir do ambiente (se houver)."""
    ferramentas: dict[str, Ferramenta] = {}
    jud = os.environ.get("ODISSEU_MCP_JUD")
    if jud:
        ferramentas["consultar_processo"] = ferramenta_externa(
            "consultar_processo", jud, "consultar_processo",
            transporte=transporte)
        ferramentas["ultimas_movimentacoes"] = ferramenta_externa(
            "ultimas_movimentacoes", jud, "ultimas_movimentacoes",
            transporte=transporte)
    rag = os.environ.get("ODISSEU_MCP_RAG")
    if rag:
        ferramentas["perguntar_documentos"] = ferramenta_externa(
            "perguntar_documentos", rag, "perguntar",
            transporte=transporte)
        ferramentas["buscar_trechos"] = ferramenta_externa(
            "buscar_trechos", rag, "buscar_trechos",
            transporte=transporte)
    return ferramentas
