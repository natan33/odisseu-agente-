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
odisseu-agente aprovar <id-da-tarefa> --aprovador "Seu Nome"
```

Saída real (resumida) do primeiro comando — repare que ele executa 7
passos da esteira e **pausa** no oitavo:

```text
perguntar_rag_esteira    leitura    ok   (RAG ou fallback embutido)
validar_cnj / explicar_cnj leitura  ok
consultar_processo_esteira leitura  ok   (DataJud/DJEN ou fallback)
analisar_documentos      leitura    ok   (campos, poderes, pendências)
gerar_minuta_habilitacao escrita    ok
montar_pacote_habilitacao escrita   ok   → pacote conferido MD/PDF
protocolar_simulado      definitiva ⏸ aguardando_aprovacao

⏸  Tarefa a23590fc7a08 aguardando aprovação.
   Rode: odisseu-agente aprovar a23590fc7a08  (ou rejeitar a23590fc7a08)
```

Outros comandos: `executar --tarefa "..."` (LLM/regras escolhem o
playbook), `--enfileirar --prazo AAAA-MM-DD`, `fila`,
`processar-fila`, `rotina-diaria`, `status-geral`, `auditoria`,
`listar-tarefas`, `status <id>`, `historico <id>`, `rejeitar <id>`,
`playbooks`. Com `--interativo`, ele pergunta no terminal antes da
ação definitiva em vez de pausar. Detalhes em [ESTEIRA.md](ESTEIRA.md).

## Playbooks prontos (dados fictícios)

| Playbook | O que faz | Passos |
|---|---|---|
| `preparar-habilitacao` | Checklist no RAG → valida/explica CNJ → andamento DataJud/DJEN → analisa documentos → minuta → pacote conferido MD/PDF → **pausa para aprovação** | 8 |
| `triagem-intimacoes` | Classifica intimações por urgência/prazo e monta a fila | 2 |
| `relatorio-andamento` | Resume movimentações, explica o CNJ e consulta andamento na esteira | 3 |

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
- **Log estruturado mascarado**: CPF/CNPJ/e-mail/telefone/RG, nome após
  rótulo e endereço simples nunca entram no registro.
- **Aprovador identificado + auditoria com hash encadeado**: cada
  evento inclui o hash do anterior; adulteração quebra a cadeia
  (`odisseu-agente auditoria` verifica).
- **Fila persistente** por prazo/prioridade, rotina diária e alertas
  de tarefas aguardando aprovação.
- **Permissões restritas** (banco 600, pasta 700) e criptografia
  opcional em repouso com o extra `[cripto]`
  (`ODISSEU_AGENTE_CHAVE_CRIPTO`, chave Fernet na env).

## Cérebro plugável

Padrão: **planejador determinístico por regras** — offline, sem chave,
reproduzível em teste. Trade-off assumido: ele reconhece intenções
conhecidas por palavras-chave, não entende linguagem livre como um LLM.

Opcional: **LLM local ou por chave de API** — Ollama, OpenAI,
Anthropic, Gemini, OpenRouter ou endpoint compatível OpenAI, só por
variável de ambiente (`ODISSEU_LLM_PROVEDOR`, `ODISSEU_LLM_MODELO` e a
chave do provedor). O LLM só escolhe playbook/parâmetros, com saída
validada contra o catálogo; nunca aprova ação definitiva. Dado
interno/sigiloso só vai para nuvem com `--permitir-nuvem`, mascarado
antes. Tabela completa em [ESTEIRA.md](ESTEIRA.md).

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

- **91 testes offline passando** na v0.2.0 (guardrails, esteira com
  fakes dos dois MCPs, LLM por provedor com transporte fake,
  documentos/pacote com PDF real via LibreOffice, fila, auditoria
  encadeada, criptografia opcional).
- Integração real local com os irmãos instalados: RAG respondeu com
  trechos do corpus operacional, pacote MD/PDF gerado, pausa e
  aprovação concluíram a tarefa; DataJud retornou erro de rede nesta
  execução e a esteira registrou o aviso em vez de fingir sucesso.

## Limitações honestas

- A ação definitiva é **simulada/registrada** — o projeto não protocola
  de verdade em PJe nenhum. É de propósito: demonstra a trava sem risco.
- Planejador por regras não entende linguagem livre; o LLM ajuda a
  escolher playbook/parâmetros, mas o plano continua sendo o do
  playbook (passo a passo livre é roadmap, sempre sob allowlist).
- OCR é interface: PDF escaneado sem texto vira pendência
  `precisa_ocr`, não é lido.
- Prazo em dias úteis considera feriados nacionais; feriado local e
  recesso forense precisam de conferência no tribunal.
- Mascaramento por regex pega nome após rótulo e endereço simples;
  nome solto no texto corrido pode escapar.
- Não é aconselhamento jurídico; minuta gerada exige revisão de advogado.

## Roadmap

- Playbooks novos: diligência completa, cobrança de documentos do cliente
- OCR de PDF escaneado (extra opcional)
- Aprovação multiusuário/celular e memória de longo prazo com sigilo
- PyPI

Ver [ESTEIRA.md](ESTEIRA.md) e [SEGURANCA.md](SEGURANCA.md). Licença MIT.
