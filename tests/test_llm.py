"""Testes offline do LLM plugável: transporte fake, sem rede/chave real.

Todas as chaves abaixo são fictícias (``chave-fake-*``) e nenhum teste
toca a rede: o transporte é injetado e só registra a chamada.
"""

import json
import logging

import pytest

from odisseu_agente.llm import (ErroConfiguracaoLLM, ErroLLM,
                                ErroNuvemNaoPermitida, ErroRespostaLLM,
                                ProvedorLLM, planejar_com_llm,
                                provedor_do_ambiente, resumir_com_llm)
from odisseu_agente.playbooks import PLAYBOOKS


class TransporteFake:
    """Registra (url, headers, corpo) e devolve resposta canned."""

    def __init__(self, resposta):
        self.resposta = resposta
        self.chamadas = []

    def __call__(self, url, headers, corpo):
        self.chamadas.append((url, headers, corpo))
        if callable(self.resposta):
            return self.resposta(url, headers, corpo)
        return self.resposta

    @property
    def ultima(self):
        return self.chamadas[-1]


def _resposta_openai(texto):
    return {"choices": [{"message": {"role": "assistant",
                                     "content": texto}}]}


def _gerar(env, resposta, prompt="diga olá", sistema="seja breve", **kw):
    transporte = TransporteFake(resposta)
    provedor = provedor_do_ambiente(env, transporte=transporte, **kw)
    texto = provedor.gerar(prompt, sistema=sistema)
    return provedor, transporte, texto


# -- os 6 provedores: formato real de request/response --------------------

def test_ollama_local():
    provedor, transporte, texto = _gerar(
        {"ODISSEU_OLLAMA_URL": "http://localhost:11434",
         "ODISSEU_OLLAMA_MODELO": "llama3.1"},
        {"message": {"role": "assistant", "content": "olá local"}})
    url, headers, corpo = transporte.ultima
    assert texto == "olá local"
    assert provedor.provedor == "ollama" and provedor.local
    assert url == "http://localhost:11434/api/chat"
    assert "Authorization" not in headers
    assert corpo["model"] == "llama3.1" and corpo["stream"] is False
    assert corpo["messages"] == [
        {"role": "system", "content": "seja breve"},
        {"role": "user", "content": "diga olá"}]


def test_openai():
    provedor, transporte, texto = _gerar(
        {"ODISSEU_LLM_PROVEDOR": "openai",
         "OPENAI_API_KEY": "chave-fake-openai"},
        _resposta_openai("olá openai"))
    url, headers, corpo = transporte.ultima
    assert texto == "olá openai" and provedor.nuvem
    assert url == "https://api.openai.com/v1/chat/completions"
    assert headers["Authorization"] == "Bearer chave-fake-openai"
    assert corpo["model"] == "gpt-4o-mini"  # padrão documentado
    assert corpo["max_completion_tokens"] == 1024
    assert corpo["messages"][0] == {"role": "system",
                                    "content": "seja breve"}


def test_anthropic():
    provedor, transporte, texto = _gerar(
        {"ODISSEU_LLM_PROVEDOR": "anthropic",
         "ANTHROPIC_API_KEY": "chave-fake-anthropic"},
        {"content": [{"type": "text", "text": "olá "},
                     {"type": "text", "text": "claude"}]})
    url, headers, corpo = transporte.ultima
    assert texto == "olá claude" and provedor.nuvem
    assert url == "https://api.anthropic.com/v1/messages"
    assert headers["x-api-key"] == "chave-fake-anthropic"
    assert headers["anthropic-version"] == "2023-06-01"
    assert corpo["model"] == "claude-sonnet-4-5"
    assert corpo["system"] == "seja breve" and corpo["max_tokens"] == 1024
    assert corpo["messages"] == [{"role": "user", "content": "diga olá"}]


def test_gemini_com_google_api_key():
    provedor, transporte, texto = _gerar(
        {"ODISSEU_LLM_PROVEDOR": "gemini",
         "GOOGLE_API_KEY": "chave-fake-gemini"},
        {"candidates": [{"content": {"parts": [{"text": "olá "},
                                               {"text": "gemini"}]}}]})
    url, headers, corpo = transporte.ultima
    assert texto == "olá gemini" and provedor.nuvem
    assert url == ("https://generativelanguage.googleapis.com/v1beta"
                   "/models/gemini-2.5-flash:generateContent")
    assert "chave-fake-gemini" not in url  # chave só no header
    assert headers["x-goog-api-key"] == "chave-fake-gemini"
    assert corpo["systemInstruction"] == {"parts": [{"text": "seja breve"}]}
    assert corpo["contents"][0]["parts"] == [{"text": "diga olá"}]
    assert corpo["generationConfig"]["maxOutputTokens"] == 1024


def test_openrouter():
    provedor, transporte, texto = _gerar(
        {"ODISSEU_LLM_PROVEDOR": "openrouter",
         "OPENROUTER_API_KEY": "chave-fake-openrouter",
         "ODISSEU_LLM_MODELO": "modelo/qualquer"},
        _resposta_openai("olá openrouter"))
    url, headers, corpo = transporte.ultima
    assert texto == "olá openrouter" and provedor.nuvem
    assert url == "https://openrouter.ai/api/v1/chat/completions"
    assert headers["Authorization"] == "Bearer chave-fake-openrouter"
    assert corpo["model"] == "modelo/qualquer"  # env vence o padrão
    assert corpo["max_tokens"] == 1024


def test_compativel_local_sem_chave():
    provedor, transporte, texto = _gerar(
        {"ODISSEU_LLM_PROVEDOR": "compativel",
         "ODISSEU_LLM_BASE_URL": "http://localhost:1234/v1",
         "ODISSEU_LLM_MODELO": "modelo-local-fake"},
        _resposta_openai("olá compatível"))
    url, headers, corpo = transporte.ultima
    assert texto == "olá compatível" and provedor.local
    assert url == "http://localhost:1234/v1/chat/completions"
    assert "Authorization" not in headers  # servidor local sem chave
    assert corpo["model"] == "modelo-local-fake"


def test_compativel_com_chave_e_base_com_sufixo():
    _, transporte, _ = _gerar(
        {"ODISSEU_LLM_BASE_URL": "https://exemplo.invalid/v1"
                                 "/chat/completions",
         "ODISSEU_LLM_API_KEY": "chave-fake-generica",
         "ODISSEU_LLM_MODELO": "modelo-fake"},
        _resposta_openai("ok"))
    url, headers, _ = transporte.ultima
    assert url == "https://exemplo.invalid/v1/chat/completions"
    assert headers["Authorization"] == "Bearer chave-fake-generica"


# -- detecção pelo ambiente / configuração --------------------------------

def test_sem_configuracao_devolve_none():
    assert provedor_do_ambiente({}) is None
    assert planejar_com_llm("habilitação", None, PLAYBOOKS) is None


def test_deteccao_prefere_local_e_depois_chaves():
    provedor = provedor_do_ambiente(
        {"ODISSEU_OLLAMA_URL": "http://localhost:11434",
         "OPENAI_API_KEY": "chave-fake-openai"})
    assert provedor.provedor == "ollama"
    provedor = provedor_do_ambiente(
        {"OPENROUTER_API_KEY": "chave-fake-openrouter"})
    assert provedor.provedor == "openrouter"
    provedor = provedor_do_ambiente({"GEMINI_API_KEY": "chave-fake-g"})
    assert provedor.provedor == "gemini"


def test_ollama_explicito_sem_url_usa_localhost_e_modelo_env_vence():
    provedor = provedor_do_ambiente(
        {"ODISSEU_LLM_PROVEDOR": "ollama",
         "ODISSEU_OLLAMA_MODELO": "modelo-a",
         "ODISSEU_LLM_MODELO": "modelo-b"})
    assert provedor.base_url == "http://localhost:11434"
    assert provedor.modelo == "modelo-b"  # ODISSEU_LLM_* tem precedência


@pytest.mark.parametrize("env", [
    {"ODISSEU_LLM_PROVEDOR": "openai"},       # sem OPENAI_API_KEY
    {"ODISSEU_LLM_PROVEDOR": "anthropic"},
    {"ODISSEU_LLM_PROVEDOR": "gemini"},
    {"ODISSEU_LLM_PROVEDOR": "openrouter"},
    {"ODISSEU_LLM_PROVEDOR": "compativel",
     "ODISSEU_LLM_MODELO": "m"},              # sem base_url
    {"ODISSEU_LLM_PROVEDOR": "compativel",
     "ODISSEU_LLM_BASE_URL": "http://localhost:1234/v1"},  # sem modelo
    {"ODISSEU_LLM_BASE_URL": "http://localhost:1234/v1"},  # parcial
    {"ODISSEU_LLM_PROVEDOR": "provedor-inventado"},
    {"ODISSEU_LLM_PROVEDOR": "ollama", "ODISSEU_LLM_TIMEOUT": "abc"},
])
def test_configuracao_incompleta_ou_invalida_erro_claro(env):
    with pytest.raises(ErroConfiguracaoLLM):
        provedor_do_ambiente(env)


def test_chave_ausente_nao_vaza_nem_inventa():
    with pytest.raises(ErroConfiguracaoLLM, match="OPENAI_API_KEY"):
        ProvedorLLM("openai")


# -- segurança: nuvem x classificação, mascaramento, chave ----------------

@pytest.mark.parametrize("classificacao", ["interno", "sigiloso"])
def test_nuvem_sem_permissao_recusa_antes_de_chamar(classificacao):
    transporte = TransporteFake(_resposta_openai("nunca"))
    with pytest.raises(ErroNuvemNaoPermitida):
        provedor_do_ambiente(
            {"OPENAI_API_KEY": "chave-fake-openai"},
            transporte=transporte, classificacao=classificacao)
    assert transporte.chamadas == []


def test_nuvem_com_permissao_explicita_e_local_sigiloso_ok():
    provedor, _, texto = _gerar(
        {"OPENAI_API_KEY": "chave-fake-openai"},
        _resposta_openai("autorizado"),
        permitir_nuvem=True, classificacao="sigiloso")
    assert texto == "autorizado" and provedor.permitir_nuvem
    # Local pode ver sigiloso sem flag: não sai da máquina.
    provedor, _, _ = _gerar(
        {"ODISSEU_OLLAMA_URL": "http://localhost:11434"},
        {"message": {"content": "local ok"}}, classificacao="sigiloso")
    assert provedor.local


@pytest.mark.parametrize("env", [
    # compatível/ollama com URL remota conta como nuvem
    {"ODISSEU_LLM_PROVEDOR": "compativel",
     "ODISSEU_LLM_BASE_URL": "https://exemplo.invalid/v1",
     "ODISSEU_LLM_MODELO": "modelo-fake"},
    {"ODISSEU_OLLAMA_URL": "https://ollama.exemplo.invalid"},
])
def test_url_remota_conta_como_nuvem(env):
    with pytest.raises(ErroNuvemNaoPermitida):
        provedor_do_ambiente(env, classificacao="interno")


def test_prompt_mascarado_antes_da_nuvem():
    prompt = ("cliente CPF 529.982.247-25, e-mail "
              "ficticio@exemplo.com, tel (71) 99999-1234")
    _, transporte, _ = _gerar(
        {"OPENAI_API_KEY": "chave-fake-openai"},
        _resposta_openai("ok"), prompt=prompt,
        sistema="contexto do CPF 529.982.247-25")
    corpo = json.dumps(transporte.ultima[2], ensure_ascii=False)
    assert "529.982.247-25" not in corpo
    assert "ficticio@exemplo.com" not in corpo
    assert "99999-1234" not in corpo
    assert "[CPF MASCARADO]" in corpo and "[E-MAIL MASCARADO]" in corpo


def test_prompt_local_nao_e_mascarado():
    _, transporte, _ = _gerar(
        {"ODISSEU_OLLAMA_URL": "http://localhost:11434"},
        {"message": {"content": "ok"}},
        prompt="CPF fictício 529.982.247-25")
    corpo = json.dumps(transporte.ultima[2], ensure_ascii=False)
    assert "529.982.247-25" in corpo  # local: não sai da máquina


def test_chave_nunca_em_repr_erro_ou_log(caplog):
    chave = "chave-fake-secreta"
    provedor = provedor_do_ambiente({"OPENAI_API_KEY": chave},
                                    transporte=TransporteFake(
                                        _resposta_openai("ok")))
    assert chave not in repr(provedor) and chave not in str(provedor)
    assert "'***'" in repr(provedor)
    with caplog.at_level(logging.DEBUG, logger="odisseu_agente.llm"):
        provedor.gerar("olá")
    assert chave not in caplog.text

    def explode(url, headers, corpo):
        raise RuntimeError(f"falhou com {headers['Authorization']}")

    provedor = provedor_do_ambiente({"OPENAI_API_KEY": chave},
                                    transporte=explode)
    with pytest.raises(ErroLLM) as excinfo:
        provedor.gerar("olá")
    assert chave not in str(excinfo.value)

    provedor = provedor_do_ambiente(
        {"OPENAI_API_KEY": chave},
        transporte=TransporteFake(
            {"error": {"message": f"chave {chave} inválida"}}))
    with pytest.raises(ErroRespostaLLM) as excinfo:
        provedor.gerar("olá")
    assert chave not in str(excinfo.value)


@pytest.mark.parametrize("resposta", [
    {}, {"choices": []}, _resposta_openai("   "), "não é dict",
])
def test_resposta_invalida_ou_vazia(resposta):
    provedor = provedor_do_ambiente(
        {"OPENAI_API_KEY": "chave-fake-openai"},
        transporte=TransporteFake(resposta))
    with pytest.raises(ErroRespostaLLM):
        provedor.gerar("olá")


def test_gemini_bloqueio_e_prompt_vazio_e_classificacao_invalida():
    provedor = provedor_do_ambiente(
        {"GEMINI_API_KEY": "chave-fake-gemini"},
        transporte=TransporteFake(
            {"promptFeedback": {"blockReason": "SAFETY"}}))
    with pytest.raises(ErroRespostaLLM, match="bloqueou"):
        provedor.gerar("olá")
    with pytest.raises(ValueError):
        provedor.gerar("   ")
    with pytest.raises(ErroConfiguracaoLLM):
        provedor_do_ambiente({"OPENAI_API_KEY": "chave-fake-openai"},
                             classificacao="ultra-secreto")


# -- planejamento validado --------------------------------------------------

class StubLLM:
    """Provedor mínimo (duck typing) devolvendo texto fixo."""

    def __init__(self, texto):
        self.texto = texto
        self.chamadas = []

    def gerar(self, prompt, sistema=None):
        self.chamadas.append((prompt, sistema))
        return self.texto


def test_planejar_valido_com_parametros_primitivos():
    stub = StubLLM('```json\n{"playbook": "relatorio-andamento", '
                   '"parametros": {"numero_cnj": '
                   '"0000832-35.2018.4.01.3202"}}\n```')
    plano = planejar_com_llm("relatório do processo", stub, PLAYBOOKS)
    assert plano == {"playbook": "relatorio-andamento",
                     "parametros": {
                         "numero_cnj": "0000832-35.2018.4.01.3202"}}
    _, sistema = stub.chamadas[0]
    assert "preparar-habilitacao" in sistema
    assert "NÃO aprova" in sistema  # LLM nunca aprova ação definitiva


def test_planejar_sem_parametros_e_catalogo_lista():
    stub = StubLLM('{"playbook": "triagem-intimacoes"}')
    assert planejar_com_llm("triagem", stub, PLAYBOOKS) == {
        "playbook": "triagem-intimacoes", "parametros": {}}
    assert planejar_com_llm("x", stub, ["triagem-intimacoes"]) == {
        "playbook": "triagem-intimacoes", "parametros": {}}


@pytest.mark.parametrize("saida", [
    "não é json",
    '{"playbook": "playbook-inventado", "parametros": {}}',
    '{"playbook": null, "parametros": {}}',
    # ferramenta/ação/aprovação fora do contrato: rejeita tudo
    '{"playbook": "preparar-habilitacao", '
    '"ferramenta": "protocolar_simulado", "parametros": {}}',
    '{"playbook": "preparar-habilitacao", "aprovado": true}',
    '{"playbook": "relatorio-andamento", "acao": "protocolar"}',
    # parâmetro desconhecido / não primitivo / tipo errado
    '{"playbook": "relatorio-andamento", '
    '"parametros": {"senha": "x"}}',
    '{"playbook": "relatorio-andamento", '
    '"parametros": {"movimentacoes": [{"data": "2026-01-01"}]}}',
    '{"playbook": "relatorio-andamento", '
    '"parametros": {"numero_cnj": 123}}',
    '{"playbook": "relatorio-andamento", "parametros": ["numero_cnj"]}',
    '{"playbook": 42, "parametros": {}}',
    '["relatorio-andamento"]',
])
def test_planejar_saida_invalida_vira_none(saida):
    assert planejar_com_llm("tarefa", StubLLM(saida), PLAYBOOKS) is None


def test_planejar_tipos_int_bool_nao_se_confundem():
    catalogo = {"fluxo": {"descricao": "teste",
                          "parametros_padrao": {"n": 1, "ativo": True}}}
    ok = StubLLM('{"playbook": "fluxo", '
                 '"parametros": {"n": 2, "ativo": false}}')
    assert planejar_com_llm("t", ok, catalogo)["parametros"] == {
        "n": 2, "ativo": False}
    for saida in ('{"playbook": "fluxo", "parametros": {"n": true}}',
                  '{"playbook": "fluxo", "parametros": {"ativo": 1}}'):
        assert planejar_com_llm("t", StubLLM(saida), catalogo) is None


def test_planejar_integracao_com_provedor_real_e_transporte_fake():
    transporte = TransporteFake(_resposta_openai(
        '{"playbook": "preparar-habilitacao", "parametros": '
        '{"cliente": "Cliente Fictício", "vara": "vara de exemplo"}}'))
    provedor = provedor_do_ambiente(
        {"OPENAI_API_KEY": "chave-fake-openai"}, transporte=transporte)
    plano = planejar_com_llm("habilitar cliente fictício", provedor,
                             PLAYBOOKS)
    assert plano == {"playbook": "preparar-habilitacao",
                     "parametros": {"cliente": "Cliente Fictício",
                                    "vara": "vara de exemplo"}}
    corpo = transporte.ultima[2]
    assert "Catálogo" in corpo["messages"][0]["content"]


def test_resumir_com_llm():
    stub = StubLLM("resumo fiel")
    assert resumir_com_llm("texto longo fictício", stub) == "resumo fiel"
    assert "Não invente" in stub.chamadas[0][1]
    with pytest.raises(ErroConfiguracaoLLM):
        resumir_com_llm("texto", None)
