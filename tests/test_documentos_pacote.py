"""Testes offline da esteira: documentos.py (entrada) e pacote.py (saída).

Só dados fictícios. PDF: pypdf é extra opcional — os caminhos com/sem
leitor e o ``precisa_ocr`` são testados com um pypdf falso injetado.
PDF do pacote: teste real se houver LibreOffice, senão pulado; o
fallback sem LibreOffice é testado com ``shutil.which`` mockado.
"""

import shutil
import sys
import types
from pathlib import Path

import pytest

from odisseu_agente.documentos import (PODERES_ESPECIAIS,
                                       analisar_pasta_documentos,
                                       extrair_campos)
from odisseu_agente.pacote import conferencia_final, montar_pacote_habilitacao

EXEMPLOS = Path(__file__).parent.parent / "examples" / "documentos-ficticios"
CNJ = "0000001-59.2026.8.05.0001"  # fictício, dígito verificador válido
VARA = "10ª Vara de Relações de Consumo de Salvador/BA"
OAB = "OAB/BA 12.345"


def _pasta_completa(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    for nome in ("procuracao-ficticia-esteira.txt",
                 "documento-cliente-ficticio-esteira.txt"):
        shutil.copy(EXEMPLOS / nome, docs / nome)
    return docs


def _codigos(pendencias):
    return {p["codigo"] for p in pendencias}


# -- documentos: extração completa -----------------------------------------

def test_extracao_completa_pasta_ficticia(tmp_path):
    r = analisar_pasta_documentos(_pasta_completa(tmp_path),
                                  numero_cnj_esperado=CNJ)
    assert r["completo"] is True and r["pendencias"] == []
    assert r["procuracao"]["encontrada"] and r["procuracao"]["lida"]
    assert r["documento_cliente"]["encontrado"]
    assert r["campos"]["nome"] == "Maria Exemplo Fictícia"
    assert r["campos"]["tipo_pessoa"] == "PF"
    assert r["campos"]["oab"] == OAB
    assert r["campos"]["numero_cnj"] == CNJ
    assert set(r["procuracao"]["poderes_especiais"]) == set(PODERES_ESPECIAIS)
    assert r["procuracao"]["assinatura_presente"] is True


def test_cpf_nunca_volta_inteiro(tmp_path):
    r = analisar_pasta_documentos(_pasta_completa(tmp_path))
    assert r["campos"]["cpf_cnpj_mascarado"] == "***.***.***-35"
    assert "111.444.777-35" not in repr(r)
    assert "11144477735" not in repr(r)


def test_extrair_campos_cnpj_e_oab():
    campos = extrair_campos(
        "Cliente: Empresa Exemplo Fictícia LTDA\n"
        "CNPJ: 11.222.333/0001-81\nAdvogado OAB/SP nº 98.765")
    assert campos["nome"] == "Empresa Exemplo Fictícia LTDA"
    assert campos["cnpj_mascarado"] == "**.***.***/****-81"
    assert campos["cnpj_valido"] is True
    assert campos["oab"] == "OAB/SP 98.765"


def test_deteccao_por_conteudo_sem_nome_padrao(tmp_path):
    (tmp_path / "arquivo1.txt").write_text(
        "Procuração. Outorgante: Ana Fictícia\n"
        "Outorgado: Dr. Exemplo, OAB/BA 12.345. Poderes para "
        "substabelecer. Assinado.", encoding="utf-8")
    (tmp_path / "arquivo2.txt").write_text(
        "Nome: Ana Fictícia\nCPF: 111.444.777-35", encoding="utf-8")
    r = analisar_pasta_documentos(tmp_path)
    tipos = {a["nome"]: a["tipo"] for a in r["arquivos"]}
    assert tipos == {"arquivo1.txt": "procuracao",
                     "arquivo2.txt": "documento_cliente"}
    assert r["completo"] is True


# -- documentos: pendências -------------------------------------------------

def test_pendencias_pasta_vazia_e_inexistente(tmp_path):
    r = analisar_pasta_documentos(tmp_path)
    assert _codigos(r["pendencias"]) == {"faltando_procuracao",
                                         "faltando_documento_cliente"}
    assert r["completo"] is False
    r = analisar_pasta_documentos(tmp_path / "nao-existe")
    assert _codigos(r["pendencias"]) == {"pasta_inexistente"}


def test_pendencias_procuracao_incompleta(tmp_path):
    shutil.copy(EXEMPLOS / "procuracao-incompleta-ficticia-esteira.txt",
                tmp_path / "procuracao.txt")
    r = analisar_pasta_documentos(tmp_path)
    assert {"sem_poderes_especiais", "sem_assinatura",
            "faltando_documento_cliente"} <= _codigos(r["pendencias"])
    assert r["procuracao"]["poderes_especiais"] == []
    assert r["procuracao"]["assinatura_presente"] is False


def test_pendencia_cnj_divergente(tmp_path):
    r = analisar_pasta_documentos(
        _pasta_completa(tmp_path),
        numero_cnj_esperado="1234567-33.2026.8.05.0001")
    assert "cnj_divergente" in _codigos(r["pendencias"])
    assert r["completo"] is False


def test_pdf_sem_pypdf_ou_ilegivel_vira_pendencia(tmp_path):
    (tmp_path / "procuracao.pdf").write_bytes(b"%PDF-ficticio")
    r = analisar_pasta_documentos(tmp_path)
    # sem pypdf: pdf_sem_leitor; com pypdf: ilegivel/sem texto
    assert _codigos(r["pendencias"]) & {
        "pdf_sem_leitor", "pdf_ilegivel", "precisa_ocr"}
    assert r["procuracao"]["encontrada"] is True  # pelo nome
    assert r["procuracao"]["lida"] is False


def _pypdf_falso(monkeypatch, texto_pagina):
    modulo = types.ModuleType("pypdf")

    class Pagina:
        def extract_text(self):
            return texto_pagina

    class PdfReader:
        def __init__(self, caminho):
            self.pages = [Pagina()]

    modulo.PdfReader = PdfReader
    monkeypatch.setitem(sys.modules, "pypdf", modulo)


def test_pdf_com_texto_via_pypdf(tmp_path, monkeypatch):
    _pypdf_falso(monkeypatch,
                 "Procuração. Outorgante: Ana Fictícia. Outorgado: "
                 "Dr. Exemplo, OAB/BA 12.345, poderes para transigir "
                 "e substabelecer. Assinado com certificado digital.")
    (tmp_path / "procuracao.pdf").write_bytes(b"%PDF-ficticio")
    r = analisar_pasta_documentos(tmp_path)
    assert r["procuracao"]["lida"] is True
    assert r["campos"]["nome"] == "Ana Fictícia"
    assert "transigir" in r["procuracao"]["poderes_especiais"]


def test_pdf_sem_texto_precisa_ocr(tmp_path, monkeypatch):
    _pypdf_falso(monkeypatch, "")
    (tmp_path / "procuracao.pdf").write_bytes(b"%PDF-ficticio")
    r = analisar_pasta_documentos(tmp_path)
    assert "precisa_ocr" in _codigos(r["pendencias"])
    assert r["arquivos"][0]["precisa_ocr"] is True


# -- pacote: conferência final ----------------------------------------------

def _minuta_ok():
    return (EXEMPLOS / "minuta-habilitacao-ficticia-esteira.md") \
        .read_text(encoding="utf-8")


def test_conferencia_ok():
    r = conferencia_final(_minuta_ok(), CNJ, VARA, OAB)
    assert r == {"ok": True, "erros": [], "avisos": []}


def test_conferencia_placeholders_sao_erro():
    texto = _minuta_ok() + "\n{{cliente}} [NOME DO CLIENTE] [OAB]\n"
    r = conferencia_final(texto, CNJ, VARA, OAB)
    assert r["ok"] is False
    assert "placeholders_restantes" in _codigos(r["erros"])


def test_conferencia_erros_cnj_vara_oab_exclusividade():
    r = conferencia_final("Petição simples de habilitação, sem mais.",
                          "0000001-00.2026.8.05.0001", "", "[OAB]")
    assert r["ok"] is False
    assert {"cnj_invalido", "vara_ausente", "oab_nao_preenchida",
            "sem_exclusividade_intimacoes"} <= _codigos(r["erros"])


def test_conferencia_cnj_divergente_da_minuta():
    r = conferencia_final(_minuta_ok(), "1234567-33.2026.8.05.0001",
                          VARA, OAB)
    assert "cnj_divergente" in _codigos(r["erros"])


# -- pacote: montagem --------------------------------------------------------

def test_pacote_montado_sem_libreoffice_fallback_md(tmp_path, monkeypatch):
    monkeypatch.setattr("odisseu_agente.pacote.shutil.which",
                        lambda nome: None)
    r = montar_pacote_habilitacao(
        tmp_path, _minuta_ok(), resumo="Resumo fictício.",
        fontes=["CPC art. 105", "CPC art. 272, § 5º"],
        checklist_anexos=["procuração assinada", "documento do cliente"])
    pacote = Path(r["pasta_pacote"])
    assert pacote.name == "pacote-habilitacao"
    for nome in ("minuta-habilitacao.md", "resumo.md",
                 "fontes-citadas.md", "checklist-anexos.md"):
        assert (pacote / nome).is_file()
    assert "- [ ] procuração assinada" in \
        (pacote / "checklist-anexos.md").read_text(encoding="utf-8")
    assert r["pdf_ok"] is False and r["pdf"] is None
    assert "LibreOffice" in r["aviso"]


def test_pacote_aceita_caminho_da_minuta_e_mascara_resumo(tmp_path):
    r = montar_pacote_habilitacao(
        tmp_path, EXEMPLOS / "minuta-habilitacao-ficticia-esteira.md",
        resumo="Cliente de CPF 111.444.777-35 (fictício).",
        gerar_pdf=False)
    pacote = Path(r["pasta_pacote"])
    assert "HABILITAÇÃO" in (pacote / "minuta-habilitacao.md") \
        .read_text(encoding="utf-8")
    assert "111.444.777-35" not in (pacote / "resumo.md") \
        .read_text(encoding="utf-8")
    assert r["pdf_ok"] is False and r["aviso"]


@pytest.mark.skipif(not (shutil.which("soffice")
                         or shutil.which("libreoffice")),
                    reason="LibreOffice ausente neste ambiente")
def test_pacote_pdf_real_via_libreoffice(tmp_path):
    r = montar_pacote_habilitacao(tmp_path, _minuta_ok(),
                                  resumo="Resumo fictício.")
    assert r["pdf_ok"] is True and r["aviso"] is None
    pdf = Path(r["pdf"])
    assert pdf.is_file() and pdf.stat().st_size > 0
    assert pdf.read_bytes()[:4] == b"%PDF"
