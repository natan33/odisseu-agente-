# Esteira Odisseu — os três projetos trabalhando juntos

Em palavras simples: o **odisseu-rag** é a memória (leis e checklists
com citação), o **odisseu-jud-mcp** são as mãos (consulta processo,
gera petição) e o **odisseu-agente** é o cérebro que chama os dois na
ordem certa, confere documentos, monta o pacote e **para para
aprovação humana** antes de qualquer ação definitiva.

```mermaid
flowchart LR
    T[Tarefa em texto livre] --> P[Planejador<br/>regras, Ollama ou LLM por chave]
    P --> A[odisseu-agente<br/>playbook + allowlist]
    A -->|perguntar| R[odisseu-rag<br/>checklist/lei com citação]
    A -->|consultar_processo| J[odisseu-jud-mcp<br/>DataJud + DJEN]
    A --> D[Documentos locais<br/>procuração, poderes, pendências]
    A --> PK[Pacote conferido<br/>minuta MD/PDF + anexos + fontes]
    PK --> H{{Aprovação humana<br/>identificada + auditoria}}
    H -->|aprovar| S[Protocolo SIMULADO<br/>nenhum efeito externo]
    H -->|rejeitar| X[Encerra sem efeito]
```

## Rodar a esteira em 3 comandos

```bash
pip install -e ".[pdf]"   # nos três projetos, ou só neste (fallback)
export ODISSEU_MCP_JUD="odisseu-jud-mcp"   # opcional: irmão instalado
export ODISSEU_MCP_RAG="odisseu-rag-mcp"   # opcional: irmão instalado
odisseu-agente executar preparar-habilitacao
odisseu-agente aprovar <id> --aprovador "Seu Nome"
```

Sem os irmãos configurados, a esteira roda com equivalentes
embutidos e **diz isso no log** (`fonte: embutido ...` + avisos) —
fallback nunca é silencioso. Com os irmãos, o checklist vem do RAG
com citação e o andamento vem do DataJud/DJEN, com aviso quando a
fonte está atrasada ou o DJEN está bloqueado na rede.

## Contrato entre os três

| Quem | Ferramenta MCP | Entrada | Saída usada pela esteira |
|---|---|---|---|
| odisseu-rag | `perguntar` | `pergunta` | trechos com citação |
| odisseu-rag | `buscar_trechos` | `consulta`, `k` | trechos com score/citação |
| odisseu-jud-mcp | `consultar_processo` | `numero` | capa + movimentações (DataJud) |
| odisseu-jud-mcp | `consultar_publicacoes` | `numero` | publicações (DJEN) ou erro explicado |
| odisseu-agente | `executar_tarefa` etc. | playbook/tarefa | status, pausa p/ aprovação |

Transporte: MCP via stdio, comando do servidor na variável de
ambiente. Cada chamada externa entra no log do agente mascarada.

## Cérebro: regras, LLM local ou LLM por chave

| Opção | Configuração | Custo/privacidade |
|---|---|---|
| Regras (padrão) | nada | offline, reproduzível, só playbooks conhecidos |
| Ollama local | `ODISSEU_LLM_PROVEDOR=ollama` + `ODISSEU_OLLAMA_URL=http://localhost:11434` | gratuito, dado não sai da máquina |
| OpenAI | `ODISSEU_LLM_PROVEDOR=openai` + `OPENAI_API_KEY=...` | pago por uso, nuvem |
| Anthropic | `ODISSEU_LLM_PROVEDOR=anthropic` + `ANTHROPIC_API_KEY=...` | pago por uso, nuvem |
| Gemini | `ODISSEU_LLM_PROVEDOR=gemini` + `GEMINI_API_KEY=...` | nuvem |
| OpenRouter | `ODISSEU_LLM_PROVEDOR=openrouter` + `OPENROUTER_API_KEY=...` | nuvem, vários modelos |
| Compatível OpenAI | `ODISSEU_LLM_PROVEDOR=compativel` + `ODISSEU_LLM_BASE_URL=...` + `ODISSEU_LLM_API_KEY=...` | depende do endpoint |

Modelo: `ODISSEU_LLM_MODELO`. A chave fica **só na variável de
ambiente** — nunca no código, no repositório ou no log.

Travas do LLM: ele só **escolhe o playbook e parâmetros**; a saída é
validada contra o catálogo e o schema, ferramenta fora da allowlist é
recusada e **LLM nunca aprova ação definitiva**. Dado interno ou
sigiloso só vai para nuvem com `--permitir-nuvem` explícito — e
mesmo assim mascarado antes do envio. Sem a flag, usa regras/Ollama.

```bash
export ODISSEU_LLM_PROVEDOR=openai
export OPENAI_API_KEY="sua-chave-aqui"   # nunca commite isto
odisseu-agente executar --tarefa "prepare a habilitação do cliente"
```

## Fila e rotina de escritório

```bash
odisseu-agente executar preparar-habilitacao --enfileirar --prazo 2026-12-20
odisseu-agente fila                 # pendentes por prazo/prioridade
odisseu-agente processar-fila       # executa; pausa em aprovação
odisseu-agente rotina-diaria        # triagem + relatório + alertas
odisseu-agente status-geral         # o que aguarda aprovação
odisseu-agente auditoria            # trilha com hash encadeado
```

Agendamento simples (cron, dias úteis às 9h):

```cron
0 9 * * 1-5 cd /caminho/do/projeto && odisseu-agente rotina-diaria >> rotina.log 2>&1
```

Ou systemd: um `odisseu-rotina.service` com
`ExecStart=.../odisseu-agente rotina-diaria` e um
`odisseu-rotina.timer` com `OnCalendar=Mon..Fri 09:00`. Sem daemon
pesado: quem agenda é o sistema operacional.

## O que ainda não é 100% (honesto)

- **Protocolo é simulado**: não protocola no PJe. É de propósito —
  ação definitiva real exige integração oficial e decisão do
  escritório.
- **OCR é interface**: PDF escaneado sem texto é detectado e vira
  pendência (`precisa_ocr`); ler a imagem é extra futuro.
- **Fonte pode atrasar**: DataJud atrasa em relação ao tribunal e o
  DJEN bloqueia redes fora do Brasil; a esteira avisa, não inventa.
- **Extração é regex**: nome fora de rótulo, poder redigido com
  sinônimo incomum ou assinatura só como imagem viram pendência para
  conferência humana.
- **Aprovação é local**: aprovador identificado e auditoria
  encadeada, mas sem login/multiusuário nem aprovação pelo celular.
