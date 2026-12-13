"""CLI do odisseu-agente (esteira v0.2).

Exemplos:
    odisseu-agente executar preparar-habilitacao
    odisseu-agente executar --tarefa "prepare a habilitação do cliente"
    odisseu-agente executar preparar-habilitacao --enfileirar --prazo 2026-12-20
    odisseu-agente fila | processar-fila | rotina-diaria
    odisseu-agente aprovar <id> --aprovador "Natã"
    odisseu-agente auditoria [id] | status-geral

LLM (opcional): ODISSEU_LLM_PROVEDOR=ollama|openai|anthropic|gemini|
openrouter|compativel + chave na env do provedor. Nuvem com dado
interno/sigiloso exige --permitir-nuvem. Sem LLM, planejador por regras.

Banco e pasta de trabalho: --db/--trabalho ou variáveis
ODISSEU_AGENTE_DB / ODISSEU_AGENTE_TRABALHO.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date

from .agente import Agente
from .planejador import planejador_padrao
from .playbooks import PLAYBOOKS, montar


def _agente(args) -> Agente:
    return Agente(db=args.db, pasta_trabalho=args.trabalho)


def _imprimir(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _planejar_texto_livre(args) -> tuple[str | None, dict | None]:
    """LLM (local ou chave) se configurado; senão regras."""
    try:
        from .llm import planejar_com_llm, provedor_do_ambiente
        provedor = provedor_do_ambiente(
            permitir_nuvem=args.permitir_nuvem,
            classificacao=args.classificacao)
    except Exception as exc:
        print(f"LLM não usado ({exc}); planejador por regras",
              file=sys.stderr)
        provedor = None
    if provedor is not None:
        plano = planejar_com_llm(args.tarefa, provedor, PLAYBOOKS)
        if plano:
            return plano["playbook"], plano.get("parametros") or None
    return planejador_padrao().planejar(args.tarefa), None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="odisseu-agente")
    parser.add_argument("--db", default=os.environ.get(
        "ODISSEU_AGENTE_DB", "odisseu-agente.db"))
    parser.add_argument("--trabalho", default=os.environ.get(
        "ODISSEU_AGENTE_TRABALHO", "trabalho-agente"))
    sub = parser.add_subparsers(dest="comando", required=True)

    p_exec = sub.add_parser("executar", help="executa um playbook/tarefa")
    p_exec.add_argument("playbook", nargs="?", choices=sorted(PLAYBOOKS))
    p_exec.add_argument("--tarefa", help="texto livre; LLM/regras "
                        "escolhem o playbook")
    p_exec.add_argument("--parametros", help="JSON com parâmetros")
    p_exec.add_argument("--interativo", action="store_true",
                        help="pergunta no terminal antes de ação "
                             "definitiva (padrão: pausa a tarefa)")
    p_exec.add_argument("--enfileirar", action="store_true",
                        help="só coloca na fila, não executa")
    p_exec.add_argument("--prioridade", type=int, default=0)
    p_exec.add_argument("--prazo", help="prazo ISO (ex.: 2026-12-20); "
                        "ordena a fila")
    p_exec.add_argument("--permitir-nuvem", action="store_true",
                        help="permite LLM em nuvem mesmo com dado "
                             "interno/sigiloso (mascarado antes)")
    p_exec.add_argument("--classificacao", default="interno",
                        choices=("publico", "interno", "sigiloso"))

    sub.add_parser("playbooks", help="lista os playbooks")
    sub.add_parser("listar-tarefas", help="lista tarefas registradas")
    sub.add_parser("fila", help="tarefas pendentes na ordem da fila")
    p_fila = sub.add_parser("processar-fila",
                            help="executa pendentes da fila")
    p_fila.add_argument("--limite", type=int, default=10)
    sub.add_parser("rotina-diaria",
                   help="triagem + relatório + resumo de status")
    sub.add_parser("status-geral", help="contagem por status e alertas")
    p_aud = sub.add_parser("auditoria", help="trilha com hash encadeado")
    p_aud.add_argument("id", nargs="?")
    for nome in ("status", "historico"):
        p = sub.add_parser(nome)
        p.add_argument("id")
    for nome in ("aprovar", "rejeitar"):
        p = sub.add_parser(nome)
        p.add_argument("id")
        p.add_argument("--aprovador", default="",
                       help="quem aprovou/rejeitou (fica na auditoria)")
        if nome == "rejeitar":
            p.add_argument("--motivo", default="")

    args = parser.parse_args(argv)
    agente = _agente(args)

    if args.comando == "playbooks":
        _imprimir({n: d["descricao"] for n, d in PLAYBOOKS.items()})
        return 0
    if args.comando == "listar-tarefas":
        _imprimir(agente.listar())
        return 0
    if args.comando == "fila":
        _imprimir(agente.fila())
        return 0
    if args.comando == "processar-fila":
        _imprimir(agente.processar_fila(limite=args.limite))
        return 0
    if args.comando == "status-geral":
        _imprimir(agente.resumo_status())
        return 0
    if args.comando == "auditoria":
        _imprimir({"verificacao": agente.verificar_auditoria(),
                   "eventos": agente.auditoria(args.id)})
        return 0
    if args.comando == "rotina-diaria":
        hoje = date.today().isoformat()
        resultados = []
        for playbook, params in (
                ("triagem-intimacoes", {"data_base": hoje}),
                ("relatorio-andamento", None)):
            dados = montar(playbook, params)
            resultados.append(agente.executar(
                playbook, dados["descricao"], dados["plano"],
                dados["parametros"], dados["allowlist"]))
        _imprimir({"data": hoje, "tarefas": resultados,
                   "resumo": agente.resumo_status()})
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
        _imprimir(agente.aprovar(args.id, aprovador=args.aprovador))
        return 0
    if args.comando == "rejeitar":
        _imprimir(agente.rejeitar(args.id, motivo=args.motivo,
                                  aprovador=args.aprovador))
        return 0

    # executar
    playbook = args.playbook
    parametros_llm = None
    if not playbook and args.tarefa:
        playbook, parametros_llm = _planejar_texto_livre(args)
        if not playbook:
            print("planejador não reconheceu a tarefa; use um playbook: "
                  + ", ".join(sorted(PLAYBOOKS)), file=sys.stderr)
            return 2
    if not playbook:
        parser.error("informe um playbook ou --tarefa")
    parametros = json.loads(args.parametros) if args.parametros \
        else parametros_llm
    dados = montar(playbook, parametros)

    if args.enfileirar:
        tarefa = agente.enfileirar(
            playbook, dados["descricao"], dados["plano"],
            dados["parametros"], dados["allowlist"],
            prioridade=args.prioridade, prazo=args.prazo)
        _imprimir(tarefa)
        return 0

    aprovador = None
    if args.interativo:
        def aprovador(passo):  # pragma: no cover - interativo
            resposta = input(
                f"Ação definitiva {passo['ferramenta']!r} "
                f"{passo.get('argumentos', {})}. Aprovar? [s/N] ")
            return resposta.strip().lower() in ("s", "sim")

    tarefa = agente.executar(playbook, dados["descricao"], dados["plano"],
                             dados["parametros"], dados["allowlist"],
                             aprovador=aprovador,
                             prioridade=args.prioridade, prazo=args.prazo)
    _imprimir(tarefa)
    if tarefa["status"] == "aguardando_aprovacao":
        print(f"\n⏸  Tarefa {tarefa['id']} aguardando aprovação. "
              f"Rode: odisseu-agente aprovar {tarefa['id']} "
              f"--aprovador \"Seu Nome\"  (ou rejeitar {tarefa['id']})",
              file=sys.stderr)
    return 0 if tarefa["status"] in ("concluida",
                                     "aguardando_aprovacao") else 1


if __name__ == "__main__":
    raise SystemExit(main())
