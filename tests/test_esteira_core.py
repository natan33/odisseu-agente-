"""Núcleo da esteira: fila, auditoria encadeada, aprovador, cripto."""

import os
import stat

import pytest

from odisseu_agente.agente import Agente
from odisseu_agente.playbooks import montar
from odisseu_agente.seguranca import mascarar_texto


@pytest.fixture()
def agente(tmp_path):
    return Agente(db=tmp_path / "agente.db",
                  pasta_trabalho=tmp_path / "trabalho",
                  backoff_s=0.0, dormir=lambda s: None)


def _dados(playbook="triagem-intimacoes", **params):
    return montar(playbook, params or None)


def test_mascaramento_nome_rotulo_e_endereco_sem_mutilar_lei():
    texto, contagem = mascarar_texto(
        "Cliente: Maria Exemplo da Silva, Rua das Flores, 123, "
        "art. 272, § 5º, do CPC, processo 0000832-35.2018.4.01.3202")
    assert "[NOME MASCARADO]" in texto
    assert "[ENDEREÇO MASCARADO]" in texto
    assert "art. 272" in texto
    assert "0000832-35.2018.4.01.3202" in texto
    assert contagem["nome"] == 1 and contagem["endereco"] == 1


def test_fila_ordena_por_prazo_e_prioridade(agente):
    for nome, prioridade, prazo in (("a", 0, "2026-12-20"),
                                    ("b", 5, "2026-12-20"),
                                    ("c", 0, "2026-12-15")):
        dados = _dados(data_base=f"2026-12-{10 + prioridade}")
        agente.enfileirar("triagem-intimacoes", nome, dados["plano"],
                          {**dados["parametros"], "marca": nome},
                          dados["allowlist"], prioridade=prioridade,
                          prazo=prazo)
    assert [t["descricao"] for t in agente.fila()] == ["c", "b", "a"]
    resultados = agente.processar_fila()
    assert all(r["status"] == "concluida" for r in resultados)
    assert agente.fila() == []


def test_auditoria_hash_encadeado_e_aprovador(agente, tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "procuracao.txt").write_text("fictícia")
    (docs / "documento-cliente.txt").write_text("fictício")
    dados = montar("preparar-habilitacao",
                   {"pasta_documentos": str(docs)})
    tarefa = agente.executar("preparar-habilitacao", dados["descricao"],
                             dados["plano"], dados["parametros"],
                             dados["allowlist"])
    assert agente.resumo_status()["aguardando_aprovacao"] == [tarefa["id"]]
    concluida = agente.aprovar(tarefa["id"], aprovador="Natã (teste)")
    assert concluida["aprovador"] == "Natã (teste)"
    eventos = [e["evento"] for e in agente.auditoria(tarefa["id"])]
    assert eventos[0] == "tarefa_criada"
    assert "aguardando_aprovacao" in eventos
    assert "aprovada" in eventos and eventos[-1] == "concluida"
    assert agente.verificar_auditoria()["ok"] is True


def test_permissoes_restritas(agente, tmp_path):
    modo_db = stat.S_IMODE(os.stat(tmp_path / "agente.db").st_mode)
    modo_pasta = stat.S_IMODE(os.stat(tmp_path / "trabalho").st_mode)
    assert modo_db == 0o600
    assert modo_pasta == 0o700


def test_cripto_opcional_em_repouso(tmp_path, monkeypatch):
    cryptography = pytest.importorskip("cryptography")
    from cryptography.fernet import Fernet
    monkeypatch.setenv("ODISSEU_AGENTE_CHAVE_CRIPTO",
                       Fernet.generate_key().decode())
    agente = Agente(db=tmp_path / "cifrado.db",
                    pasta_trabalho=tmp_path / "trabalho",
                    backoff_s=0.0, dormir=lambda s: None)
    dados = _dados()
    tarefa = agente.enfileirar("triagem-intimacoes", "x", dados["plano"],
                               dados["parametros"], dados["allowlist"])
    bruto = (tmp_path / "cifrado.db").read_bytes()
    assert b"fernet:" in bruto
    assert agente.obter(tarefa["id"])["parametros"]["data_base"] == \
        dados["parametros"]["data_base"]
    assert cryptography  # extra presente neste ambiente de teste
