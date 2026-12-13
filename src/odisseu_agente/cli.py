"""CLI do odisseu-agente.

Exemplos:
    odisseu-agente executar preparar-habilitacao
    odisseu-agente executar --tarefa "triagem das intimações de hoje"
    odisseu-agente status <id> | aprovar <id> | rejeitar <id>
    odisseu-agente listar-tarefas | historico <id> | playbooks

Banco e pasta de trabalho: --db/--trabalho ou variáveis
ODISSEU_AGENTE_DB / ODISSEU_AGENTE_TRABALHO.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from .agente import Agente
from .planejador import planejador_padrao
from .playbooks import PLAYBOOKS, montar


def _agente(args) -> Agente:
    return Agente(db=args.db, pasta_trabalho=args.trabalho)


def _imprimir(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="odisseu-agente")
    parser.add_argument("--db", default=os.environ.get(
        "ODISSEU_AGENTE_DB", "odisseu-agente.db"))
    parser.add_argument("--trabalho", default=os.environ.get(
        "ODISSEU_AGENTE_TRABALHO", "trabalho-agente"))
    sub = parser.add_subparsers(dest="comando", required=True)

    p_exec = sub.add_parser("executar", help="executa um playbook/tarefa")
    p_exec.add_argument("playbook", nargs="?", choices=sorted(PLAYBOOKS))
    p_exec.add_argument("--tarefa", help="texto livre; o planejador "
                        "escolhe o playbook")
    p_exec.add_argument("--parametros", help="JSON com parâmetros")
    p_exec.add_argument("--interativo", action="store_true",
                        help="pergunta no terminal antes de ação "
                             "definitiva (padrão: pausa a tarefa)")

    sub.add_parser("playbooks", help="lista os playbooks")
    sub.add_parser("listar-tarefas", help="lista tarefas registradas")
    for nome in ("status", "aprovar", "rejeitar", "historico"):
        p = sub.add_parser(nome)
        p.add_argument("id")

    args = parser.parse_args(argv)
    agente = _agente(args)

    if args.comando == "playbooks":
        _imprimir({n: d["descricao"] for n, d in PLAYBOOKS.items()})
        return 0
    if args.comando == "listar-tarefas":
        _imprimir(agente.listar())
        return 0
    if args.comando in ("status", "historico"):
        tarefa = agente.obter(args.id)
        if tarefa is None:
            print(f"tarefa não encontrada: {args.id}", file=sys.stderr)
            return 1
        _imprimir(tarefa if args.comando == "historico" else
                  {k: tarefa[k] for k in
                   ("id", "playbook", "status", "passo_atual",
                    "resultado")})
        return 0
    if args.comando == "aprovar":
        _imprimir(agente.aprovar(args.id))
        return 0
    if args.comando == "rejeitar":
        _imprimir(agente.rejeitar(args.id))
        return 0

    # executar
    playbook = args.playbook
    if not playbook and args.tarefa:
        playbook = planejador_padrao().planejar(args.tarefa)
        if not playbook:
            print("planejador não reconheceu a tarefa; use um playbook: "
                  + ", ".join(sorted(PLAYBOOKS)), file=sys.stderr)
            return 2
    if not playbook:
        parser.error("informe um playbook ou --tarefa")
    parametros = json.loads(args.parametros) if args.parametros else None
    dados = montar(playbook, parametros)

    aprovador = None
    if args.interativo:
        def aprovador(passo):  # pragma: no cover - interativo
            resposta = input(
                f"Ação definitiva {passo['ferramenta']!r} "
                f"{passo.get('argumentos', {})}. Aprovar? [s/N] ")
            return resposta.strip().lower() in ("s", "sim")

    tarefa = agente.executar(playbook, dados["descricao"], dados["plano"],
                             dados["parametros"], dados["allowlist"],
                             aprovador=aprovador)
    _imprimir(tarefa)
    if tarefa["status"] == "aguardando_aprovacao":
        print(f"\n⏸  Tarefa {tarefa['id']} aguardando aprovação. "
              f"Rode: odisseu-agente aprovar {tarefa['id']}  "
              f"(ou rejeitar {tarefa['id']})", file=sys.stderr)
    return 0 if tarefa["status"] in ("concluida",
                                     "aguardando_aprovacao") else 1


if __name__ == "__main__":
    raise SystemExit(main())
