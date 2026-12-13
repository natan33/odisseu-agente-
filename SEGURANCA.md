# Segurança do odisseu-agente

O agente é a peça da suíte Odisseu que **age** — por isso é a que mais
precisa de trava. O que o código faz:

1. **Aprovação humana para ação definitiva.** Ferramenta de risco
   `definitiva` (protocolar, enviar, excluir) nunca executa sem
   aprovação explícita. Em modo não-interativo a tarefa pausa como
   `aguardando_aprovacao`; rejeitar encerra sem efeito. Neste projeto a
   ação definitiva é simulada — nenhum protocolo real acontece.
2. **Allowlist por playbook.** O agente só chama ferramentas da lista
   do fluxo, mesmo que o planejador (regras ou LLM) sugira outra.
3. **Mascaramento em log e saída.** CPF, CNPJ, e-mail, telefone, RG,
   nome após rótulo e endereço simples são mascarados antes de entrar
   no registro (dígito verificador para não mutilar processo/artigo).
   Chave de LLM nunca entra em código, repo ou log — só env.
4. **Aprovador identificado e auditoria encadeada.** Aprovar/rejeitar
   registra quem decidiu; cada evento de auditoria inclui o hash do
   anterior (`odisseu-agente auditoria` verifica a cadeia).
5. **LLM com trava.** Local (Ollama) é o padrão seguro. Nuvem
   (OpenAI/Anthropic/Gemini/OpenRouter/compatível) só com chave na
   env; dado interno/sigiloso exige `--permitir-nuvem` e vai
   mascarado. LLM escolhe playbook/parâmetros validados — nunca
   executa fora da allowlist nem aprova ação definitiva.
6. **Pasta isolada e permissões restritas** (pasta 700, banco 600);
   criptografia opcional em repouso com extra `[cripto]` e chave
   Fernet em `ODISSEU_AGENTE_CHAVE_CRIPTO`. Sem a biblioteca, chave
   definida é erro claro — nunca grava em claro fingindo cifrar.
7. **Limites**: passos máximos, timeout e retry limitado — agente
   travado em loop não roda para sempre.

Responsabilidade de quem implanta (escritório):

- Sigilo profissional (Estatuto da OAB, art. 34, VII) e LGPD valem
  igual: documento de cliente só em corpus/índice sigiloso do
  odisseu-rag, nunca em prompt de LLM em nuvem sem avaliação.
- Use `--aprovador "Nome"` sempre; aprovação multiusuário com login
  ainda não existe.
- Backup criptografado do banco de tarefas e da pasta de trabalho.
- Antes de ligar qualquer ação definitiva real (PJe, e-mail), revisar
  o playbook inteiro com o advogado responsável.

Limitações: regex pode não pegar nome solto; aprovação humana não
corrige plano errado, só impede efeito sem revisão. Ver também o
`SEGURANCA.md` do odisseu-rag.
