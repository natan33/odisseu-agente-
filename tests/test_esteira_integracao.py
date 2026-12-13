"""Integração da esteira com fakes dos dois MCPs irmãos."""

import json

from odisseu_agente.agente import Agente
from odisseu_agente.esteira import (avaliar_atraso,
                                    consultar_processo_esteira,
                                    perguntar_rag_esteira,
                                    registro_esteira)
from odisseu_agente.playbooks import montar

CNJ = "0000832-35.2018.4.01.3202"  # exemplo público da wiki do CNJ


def _fake_jud(comando, tool, argumentos):
    if tool == "consultar_processo":
        return {"conteudo": [json.dumps({
            "ok": True, "numero_formatado": CNJ,
            "processos": [{"total_movimentacoes": 2,
                           "movimentacoes": [
                               {"dataHora": "2026-07-08T00:00:00Z",
                                "nome": "Conclusão"}]}]})],
            "erro": False}
    if tool == "consultar_publicacoes":
        return {"conteudo": [json.dumps(
            {"ok": False, "erro": "HTTP 403 bloqueio geográfico"})],
            "erro": False}
    raise AssertionError(tool)


def _fake_rag(comando, tool, argumentos):
    assert tool == "perguntar"
    return {"conteudo": [json.dumps({
        "trechos": [{"citacao": "[Checklist — checklist.md]",
                     "texto": "pedido expresso de exclusividade"}]})],
        "erro": False}


def test_consulta_esteira_avisa_atraso_e_djen():
    resultado = consultar_processo_esteira(
        CNJ, data_referencia="2026-12-13", comando_jud="fake-jud",
        transporte=_fake_jud)
    assert resultado["fonte"].startswith("odisseu-jud-mcp")
    assert resultado["ultima_movimentacao_fonte"] == "2026-07-08"
    assert any("atrasada" in a for a in resultado["avisos"])
    assert any("DJEN bloqueado" in a for a in resultado["avisos"])


def test_fallback_sem_irmaos_e_explicito(monkeypatch):
    monkeypatch.delenv("ODISSEU_MCP_JUD", raising=False)
    monkeypatch.delenv("ODISSEU_MCP_RAG", raising=False)
    jud = consultar_processo_esteira(CNJ)
    rag = perguntar_rag_esteira("habilitação?")
    assert "não configurado" in jud["fonte"] and jud["avisos"]
    assert "não configurado" in rag["fonte"] and rag["checklist"]


def test_avaliar_atraso_sem_data():
    resultado = avaliar_atraso({"processos": []}, "2026-12-13")
    assert resultado["ultima_movimentacao_fonte"] is None
    assert resultado["avisos"]


def test_esteira_completa_com_fakes(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "procuracao-ficticia.txt").write_text(
        "PROCURAÇÃO FICTÍCIA\nNome: Maria Exemplo da Silva\n"
        "poderes especiais para transigir e substabelecer\n"
        "Assinado digitalmente (fictício)\n", encoding="utf-8")
    (docs / "documento-cliente-ficticio.txt").write_text(
        "Documento FICTÍCIO\nNome: Maria Exemplo da Silva\n",
        encoding="utf-8")
    agente = Agente(
        db=tmp_path / "agente.db", pasta_trabalho=tmp_path / "trabalho",
        ferramentas=registro_esteira(transporte_jud=_fake_jud,
                                     transporte_rag=_fake_rag,
                                     comando_jud="fake-jud",
                                     comando_rag="fake-rag"),
        backoff_s=0.0, dormir=lambda s: None)
    dados = montar("preparar-habilitacao",
                   {"pasta_documentos": str(docs),
                    "data_referencia": "2026-12-13"})
    tarefa = agente.executar("preparar-habilitacao", dados["descricao"],
                             dados["plano"], dados["parametros"],
                             dados["allowlist"])
    assert tarefa["status"] == "aguardando_aprovacao", tarefa
    ferramentas_ok = [p["ferramenta"] for p in tarefa["passos"]
                      if p["status"] == "ok"]
    assert ferramentas_ok == [
        "perguntar_rag_esteira", "validar_cnj", "explicar_cnj",
        "consultar_processo_esteira", "analisar_documentos",
        "gerar_minuta_habilitacao", "montar_pacote_habilitacao"]
    pacote = list((tmp_path / "trabalho").rglob("pacote-habilitacao"))
    assert pacote and (pacote[0] / "resumo.md").is_file()
    assert (pacote[0] / "fontes-citadas.md").is_file()
    concluida = agente.aprovar(tarefa["id"], aprovador="Teste")
    assert concluida["status"] == "concluida"
    assert concluida["resultado"]["passos_executados"] == 8
    assert agente.verificar_auditoria()["ok"] is True
