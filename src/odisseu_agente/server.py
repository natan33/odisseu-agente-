"""Servidor MCP (stdio) do odisseu-agente.

Expõe o agente como ferramentas para outro agente/LLM: executar
playbook, ver status e aprovar/rejeitar. A trava continua valendo —
ação definitiva pausa como ``aguardando_aprovacao`` mesmo via MCP.

Uso: `odisseu-agente-mcp` ou `python -m odisseu_agente.server`.
Banco/trabalho: ODISSEU_AGENTE_DB / ODISSEU_AGENTE_TRABALHO.
"""

from __future__ import annotations

import os

try:  # SDK MCP 2.x
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # SDK MCP 1.x
    from mcp.server.fastmcp import FastMCP

from .agente import Agente
from .esteira import registro_esteira
from .planejador import planejador_padrao
from .playbooks import PLAYBOOKS, montar

mcp = FastMCP("odisseu-agente")
_agente: Agente | None = None


def _obter_agente() -> Agente:
    global _agente
    if _agente is None:
        ferramentas = registro_esteira()
        _agente = Agente(
            db=os.environ.get("ODISSEU_AGENTE_DB", "odisseu-agente.db"),
            pasta_trabalho=os.environ.get("ODISSEU_AGENTE_TRABALHO",
                                          "trabalho-agente"),
            ferramentas=ferramentas)
    return _agente


@mcp.tool()
def executar_tarefa(playbook: str = "", tarefa: str = "") -> dict:
    """Executa um playbook (ou escolhe pela descrição da tarefa).

    Playbooks: preparar-habilitacao, triagem-intimacoes,
    relatorio-andamento. Ação definitiva pausa para aprovação humana.
    """
    escolhido = playbook or planejador_padrao().planejar(tarefa)
    if not escolhido:
        return {"erro": "tarefa não reconhecida",
                "playbooks": sorted(PLAYBOOKS)}
    dados = montar(escolhido)
    return _obter_agente().executar(
        escolhido, dados["descricao"], dados["plano"],
        dados["parametros"], dados["allowlist"])


@mcp.tool()
def status_tarefa(id: str) -> dict:
    """Status e histórico de passos de uma tarefa."""
    tarefa = _obter_agente().obter(id)
    return tarefa or {"erro": f"tarefa não encontrada: {id}"}


@mcp.tool()
def aprovar_tarefa(id: str, aprovador: str = "") -> dict:
    """Aprova a ação definitiva pendente (aprovador identificado)."""
    return _obter_agente().aprovar(id, aprovador=aprovador)


@mcp.tool()
def rejeitar_tarefa(id: str, motivo: str = "",
                    aprovador: str = "") -> dict:
    """Rejeita a ação definitiva pendente; nada é executado."""
    return _obter_agente().rejeitar(id, motivo, aprovador=aprovador)


def main() -> None:  # pragma: no cover
    mcp.run()


if __name__ == "__main__":
    main()
