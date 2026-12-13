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
3. **Mascaramento em log e saída.** CPF, CNPJ, e-mail, telefone e RG
   são mascarados antes de entrar no registro de passos (mesmo padrão
   do odisseu-rag, com dígito verificador para não mutilar número de
   processo/artigo). Nenhum segredo deve ser passado como parâmetro.
4. **Pasta de trabalho isolada** por tarefa para arquivos gerados;
   estado em SQLite local, sem envio para nuvem.
5. **Limites**: passos máximos, timeout e retry limitado — agente
   travado em loop não roda para sempre.

Responsabilidade de quem implanta (escritório):

- Sigilo profissional (Estatuto da OAB, art. 34, VII) e LGPD valem
  igual: documento de cliente só em corpus/índice sigiloso do
  odisseu-rag, nunca em prompt de LLM em nuvem sem avaliação.
- Quem aprova é uma pessoa identificável; registre aprovações fora do
  agente se o fluxo for real.
- Backup criptografado do banco de tarefas e da pasta de trabalho.
- Antes de ligar qualquer ação definitiva real (PJe, e-mail), revisar
  o playbook inteiro com o advogado responsável.

Limitações: regex não mascara nome/endereço; aprovação humana não
corrige plano errado, só impede efeito sem revisão. Ver também o
`SEGURANCA.md` do odisseu-rag.
