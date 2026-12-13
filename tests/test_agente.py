"""Testes offline do odisseu-agente: guardrails, playbooks, aprovação."""

import json

import pytest

from odisseu_agente.agente import Agente
from odisseu_agente.ferramentas import (Ferramenta, calcular_prazo,
                                        registro_padrao, validar_cnj)
from odisseu_agente.mcp_externo import ferramenta_externa
from odisseu_agente.planejador import PlanejadorOllama, PlanejadorRegras
from odisseu_agente.playbooks import montar
from odisseu_agente.seguranca import mascarar_texto


@pytest.fixture()
def agente(tmp_path):
    return Agente(db=tmp_path / "agente.db",
                  pasta_trabalho=tmp_path / "trabalho",
                  backoff_s=0.0, dormir=lambda s: None)


def _executar(agente, playbook="preparar-habilitacao", **params):
    dados = montar(playbook, params or None)
    return agente.executar(playbook, dados["descricao"], dados["plano"],
                           dados["parametros"], dados["allowlist"])


# -- planejador -----------------------------------------------------------

def test_planejador_regras_escolhe_playbook():
    p = PlanejadorRegras()
    assert p.planejar("preparar a habilitação do cliente") == \
        "preparar-habilitacao"
    assert p.planejar("triagem das intimações de hoje") == \
        "triagem-intimacoes"
    assert p.planejar("relatório de andamento do processo") == \
        "relatorio-andamento"
    assert p.planejar("fazer um bolo") is None


def test_planejador_ollama_sem_url_cai_para_regras():
    assert PlanejadorOllama(url="").planejar("habilitação") == \
        "preparar-habilitacao"


# -- playbook de ponta a ponta + aprovação --------------------------------

def test_habilitacao_pausa_para_aprovacao_e_retoma(agente, tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "procuracao.txt").write_text("fictícia")
    (docs / "documento-cliente.txt").write_text("fictício")
    tarefa = _executar(agente, pasta_documentos=str(docs))
    assert tarefa["status"] == "aguardando_aprovacao"
    assert tarefa["resultado"]["aguardando"]["ferramenta"] == \
        "protocolar_simulado"
    # minuta foi gerada (escrita local), protocolo NÃO executado
    assert list((tmp_path / "trabalho").rglob("minuta-habilitacao.md"))
    assert all(p["ferramenta"] != "protocolar_simulado"
               or p["status"] != "ok" for p in tarefa["passos"])

    concluida = agente.aprovar(tarefa["id"])
    assert concluida["status"] == "concluida"
    assert concluida["resultado"]["ultima_saida"]["simulado"] is True
    assert concluida["resultado"]["passos_executados"] == 6


def test_rejeicao_encerra_sem_efeito(agente):
    tarefa = _executar(agente)
    rejeitada = agente.rejeitar(tarefa["id"], "conferir procuração")
    assert rejeitada["status"] == "rejeitada"
    assert not any(p["ferramenta"] == "protocolar_simulado"
                   and p["status"] == "ok" for p in rejeitada["passos"])


def test_aprovador_interativo(agente):
    dados = montar("preparar-habilitacao")
    tarefa = agente.executar("preparar-habilitacao", dados["descricao"],
                             dados["plano"], dados["parametros"],
                             dados["allowlist"],
                             aprovador=lambda passo: True)
    assert tarefa["status"] == "concluida"


def test_triagem_e_relatorio_concluem(agente):
    triagem = _executar(agente, "triagem-intimacoes")
    assert triagem["status"] == "concluida"
    relatorio = _executar(agente, "relatorio-andamento")
    assert relatorio["status"] == "concluida"


# -- guardrails -------------------------------------------------------------

def test_idempotencia_nao_duplica(agente):
    primeira = _executar(agente, "triagem-intimacoes")
    segunda = _executar(agente, "triagem-intimacoes")
    assert primeira["id"] == segunda["id"]
    assert segunda.get("idempotente") is True
    assert len(agente.listar()) == 1


def test_allowlist_recusa_ferramenta_fora_do_playbook(agente):
    plano = [{"ferramenta": "protocolar_simulado",
              "argumentos": {"descricao": "x"}}]
    tarefa = agente.executar("teste", "fora da allowlist", plano, {},
                             allowlist=["validar_cnj"])
    assert tarefa["status"] == "falhou"
    assert "allowlist" in tarefa["resultado"]["erro"]


def test_limite_de_passos(tmp_path):
    agente = Agente(db=tmp_path / "a.db", pasta_trabalho=tmp_path / "t",
                    max_passos=2, dormir=lambda s: None)
    plano = [{"ferramenta": "validar_cnj",
              "argumentos": {"numero": "0000832-35.2018.4.01.3202"}}] * 3
    tarefa = agente.executar("teste", "muitos passos", plano, {},
                             allowlist=["validar_cnj"])
    assert tarefa["status"] == "falhou"
    assert "limite" in tarefa["resultado"]["erro"]


def test_retry_com_backoff(tmp_path):
    chamadas = {"n": 0}

    def instavel():
        chamadas["n"] += 1
        if chamadas["n"] < 3:
            raise RuntimeError("falha transitória")
        return {"ok": True}

    ferramentas = registro_padrao()
    ferramentas["instavel"] = Ferramenta("instavel", "leitura",
                                         instavel, "falha 2x")
    agente = Agente(db=tmp_path / "a.db", pasta_trabalho=tmp_path / "t",
                    ferramentas=ferramentas, backoff_s=0.0,
                    dormir=lambda s: None)
    tarefa = agente.executar(
        "teste", "retry", [{"ferramenta": "instavel", "argumentos": {}}],
        {}, allowlist=["instavel"])
    assert tarefa["status"] == "concluida"
    assert tarefa["passos"][0]["tentativas"] == 3


def test_mascaramento_em_log_e_saida(agente):
    plano = [{"ferramenta": "protocolar_simulado",
              "argumentos": {"descricao": "cliente CPF 529.982.247-25, "
                              "e-mail a@b.com, tel (71) 99999-1234"}}]
    tarefa = agente.executar("teste", "mascarar", plano, {},
                             allowlist=["protocolar_simulado"])
    texto = json.dumps(tarefa, ensure_ascii=False)
    assert "529.982.247-25" not in texto
    assert "a@b.com" not in texto
    assert "[CPF MASCARADO]" in texto


def test_mascaramento_nao_mutila_processo_nem_artigo():
    texto, _ = mascarar_texto("art. 272 do CPC, processo "
                              "0000832-35.2018.4.01.3202")
    assert "272" in texto and "0000832-35.2018.4.01.3202" in texto


# -- ferramentas --------------------------------------------------------------

def test_validar_cnj_e_prazo_dias_uteis():
    assert validar_cnj("0000832-35.2018.4.01.3202")["valido"] is True
    assert validar_cnj("0000832-36.2018.4.01.3202")["valido"] is False
    # sexta 2026-12-11 + 5 dias úteis = sexta 2026-12-18
    assert calcular_prazo("2026-12-11", 5)["data_final"] == "2026-12-18"
    # atravessando o Natal: 2026-12-23 + 2 úteis pula 24? (24 é útil),
    # 25 feriado, fim de semana -> 2026-12-28
    assert calcular_prazo("2026-12-23", 2)["data_final"] == "2026-12-28"


def test_ferramenta_externa_com_transporte_fake():
    chamadas = []

    def fake(comando, ferramenta, argumentos):
        chamadas.append((comando, ferramenta, argumentos))
        return {"conteudo": ["ok"], "erro": False}

    f = ferramenta_externa("consultar_processo", "odisseu-jud-mcp",
                           "consultar_processo", transporte=fake)
    assert f.risco == "leitura"
    assert f.funcao(numero_cnj="x")["conteudo"] == ["ok"]
    assert chamadas[0][1] == "consultar_processo"


def test_servidor_mcp_lista_tools():
    pytest.importorskip("mcp")
    import asyncio

    from odisseu_agente.server import mcp

    async def _listar():
        return [t.name for t in await mcp.list_tools()]

    nomes = asyncio.run(_listar())
    assert {"executar_tarefa", "status_tarefa", "aprovar_tarefa",
            "rejeitar_tarefa"} <= set(nomes)
