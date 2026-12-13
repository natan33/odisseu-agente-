# odisseu-agente

Agente de automação jurídica em Python, **gratuito e local**: recebe uma
tarefa, monta um plano, executa os passos usando ferramentas, registra
cada passo — e **para antes de qualquer ação definitiva para aprovação
humana**.

## Em palavras simples

Os projetos irmãos são as "mãos" e a "memória": o
[odisseu-jud-mcp](https://github.com/natan33/odisseu-jud-mcp) consulta
processo e gera petição; o
[odisseu-rag](https://github.com/natan33/odisseu-rag) responde dúvida
citando lei e checklist. Este é o **cérebro que usa os dois**: você pede
"prepare a habilitação desse cliente", ele confere os documentos, valida
o número do processo, gera a minuta — e para, esperando você aprovar,
antes de "protocolar". Agente que protocola sozinho sem aprovação é
justamente o que este projeto **não** faz.

Tudo com dados fictícios de exemplo. Nenhum dado real de cliente.

## Como executar (3 comandos)

```bash
pip install -e .
odisseu-agente executar preparar-habilitacao
odisseu-agente aprovar <id-da-tarefa>
```

Saída real (resumida) do primeiro comando — repare que ele executa 5
passos e **pausa** no sexto:

```text
consultar_checklist     leitura    ok
validar_cnj             leitura    ok
explicar_cnj            leitura    ok
conferir_documentos     leitura    ok
gerar_minuta_habilitacao escrita   ok   → trabalho-agente/<id>/minuta-habilitacao.md
protocolar_simulado     definitiva ⏸ aguardando_aprovacao

⏸  Tarefa a23590fc7a08 aguardando aprovação.
   Rode: odisseu-agente aprovar a23590fc7a08  (ou rejeitar a23590fc7a08)
```

Outros comandos: `executar --tarefa "triagem das intimações de hoje"`
(o planejador escolhe o playbook), `listar-tarefas`, `status <id>`,
`historico <id>`, `rejeitar <id>`, `playbooks`. Com `--interativo`, ele
pergunta no terminal antes da ação definitiva em vez de pausar.

## Playbooks prontos (dados fictícios)

| Playbook | O que faz | Passos |
|---|---|---|
| `preparar-habilitacao` | Checklist → valida/explica CNJ → confere documentos → gera minuta → **pausa para aprovação** do protocolo (simulado) | 6 |
| `triagem-intimacoes` | Classifica intimações por urgência/prazo e monta a fila | 2 |
| `relatorio-andamento` | Resume movimentações em JSON e explica o número CNJ | 2 |

## Arquitetura

```mermaid
flowchart LR
    T[Tarefa] --> P[Planejador<br/>regras ou Ollama local]
    P --> PL[Playbook<br/>plano + allowlist]
    PL --> A[Agente<br/>loop com guardrails]
    A --> F[Ferramentas embutidas]
    A -.opcional.-> M[Servidores MCP irmãos<br/>odisseu-jud-mcp / odisseu-rag]
    A -->|ação definitiva| H{{Aprovação humana}}
    H -->|aprovar| A
    H -->|rejeitar| X[Encerra sem efeito]
    A --> DB[(SQLite: tarefas + log de passos<br/>mascarado)]
```

**Guardrails implementados no código** (não só documentados):

- **Risco por ferramenta**: `leitura` e `escrita` local executam com
  log; `definitiva` (protocolar/enviar/excluir) nunca executa sem
  aprovação humana explícita.
- **Allowlist por playbook**: passo fora da lista é recusado antes de
  executar — mesmo que um LLM planejador sugira outra coisa.
- **Limite de passos, timeout e retry com backoff** em falha de
  ferramenta.
- **Idempotência**: reexecutar a mesma tarefa devolve a existente, sem
  duplicar efeito.
- **Estado persistente** em SQLite; tarefa pausada retoma de onde parou
  com `aprovar`/`rejeitar`.
- **Log estruturado mascarado**: CPF/CNPJ/e-mail/telefone nunca entram
  no registro (mesmo padrão do odisseu-rag).

## Cérebro plugável

Padrão: **planejador determinístico por regras** — offline, sem chave,
reproduzível em teste. Trade-off assumido: ele reconhece intenções
conhecidas por palavras-chave, não entende linguagem livre como um LLM.

Opcional: **Ollama local** para escolher o playbook a partir de texto
livre (`ODISSEU_OLLAMA_URL=http://localhost:11434`). Se o LLM falhar ou
responder fora do catálogo, cai para as regras. Outros provedores:
implemente a interface `Planejador` — nenhuma chave é embutida.

## Suíte Odisseu

```bash
# com os irmãos instalados, o agente pode chamá-los como ferramentas:
ODISSEU_MCP_JUD="odisseu-jud-mcp" ODISSEU_MCP_RAG="odisseu-rag-mcp" \
  odisseu-agente-mcp
```

O próprio agente também é um **servidor MCP** (`executar_tarefa`,
`status_tarefa`, `aprovar_tarefa`, `rejeitar_tarefa`) — e a trava de
aprovação vale também via MCP.

## Números reais

- **15 testes offline passando** (planejador, playbook de ponta a ponta,
  pausa/retomada, rejeição sem efeito, allowlist, limite de passos,
  retry, idempotência, mascaramento, prazo em dias úteis, ferramenta
  externa com transporte fake, smoke MCP).
- Execução real dos 3 playbooks: habilitação pausou corretamente no
  passo 6 aguardando aprovação; triagem e relatório concluíram;
  reexecutar a triagem devolveu a mesma tarefa (idempotência).

## Limitações honestas

- A ação definitiva é **simulada/registrada** — o projeto não protocola
  de verdade em PJe nenhum. É de propósito: demonstra a trava sem risco.
- Planejador por regras não entende linguagem livre; o Ollama ajuda a
  escolher o playbook, mas o plano continua sendo o do playbook.
- Prazo em dias úteis considera feriados nacionais; feriado local e
  recesso forense precisam de conferência no tribunal.
- Mascaramento por regex não pega nome de pessoa nem endereço.
- Não é aconselhamento jurídico; minuta gerada exige revisão de advogado.

## Roadmap

- Playbooks novos: diligência completa, cobrança de documentos do cliente
- Planejador LLM montando plano passo a passo (sempre sob allowlist)
- Memória de longo prazo entre tarefas, com classificação de sigilo
- PyPI

Ver [SEGURANCA.md](SEGURANCA.md). Licença MIT.
