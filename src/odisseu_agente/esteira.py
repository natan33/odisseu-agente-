"""Esteira Odisseu: o agente orquestrando os irmãos de verdade.

Contrato entre os três projetos (detalhes em ESTEIRA.md):

- **odisseu-jud-mcp** (mãos): ``consultar_processo(numero)`` e
  ``consultar_publicacoes(numero)`` via MCP stdio, comando em
  ``ODISSEU_MCP_JUD``. Devolve capa/movimentações (DataJud) e
  publicações (DJEN). A base pode estar atrasada — a esteira registra
  a data da última movimentação e avisa.
- **odisseu-rag** (memória): ``perguntar(pergunta)`` /
  ``buscar_trechos(consulta)`` via MCP stdio, comando em
  ``ODISSEU_MCP_RAG``. Devolve trechos com citação.
- **odisseu-agente** (cérebro): planeja, chama os dois, confere
  documentos, gera minuta/pacote e para para aprovação humana.

Sem irmão configurado (ou com irmão falhando), cada ferramenta cai
para o equivalente embutido e diz isso no campo ``fonte``/``avisos``
— fallback nunca é silencioso.
"""

from __future__ import annotations

import json
import os
import re
import shlex
from datetime import date
from typing import Any

from .ferramentas import (Ferramenta, consultar_checklist, explicar_cnj,
                          registro_padrao, validar_cnj)
from .mcp_externo import Transporte, _transporte_mcp

_RE_DATA = re.compile(r"(\d{4}-\d{2}-\d{2})")


def _parse_conteudo(resultado: Any) -> Any:
    """Extrai JSON do retorno MCP ({conteudo: [textos], erro: bool})."""
    if isinstance(resultado, dict) and "conteudo" in resultado:
        textos = resultado.get("conteudo") or []
        for texto in textos:
            try:
                return json.loads(texto)
            except (ValueError, TypeError):
                continue
        return {"texto": "\n".join(str(t) for t in textos),
                "erro": bool(resultado.get("erro"))}
    return resultado


def _ultima_data(obj: Any) -> str | None:
    """Maior data ISO encontrada em campos de movimentação."""
    datas: list[str] = []

    def visita(valor: Any, chave: str = "") -> None:
        if isinstance(valor, dict):
            for k, v in valor.items():
                visita(v, k.lower())
        elif isinstance(valor, list):
            for item in valor:
                visita(item, chave)
        elif isinstance(valor, str) and any(
                p in chave for p in ("data", "moviment", "ultima")):
            m = _RE_DATA.search(valor)
            if m:
                datas.append(m.group(1))

    visita(obj)
    return max(datas) if datas else None


def avaliar_atraso(consulta: Any,
                   data_referencia: str | None = None) -> dict:
    """Avisa se a fonte (DataJud) parece atrasada vs. referência."""
    ultima = _ultima_data(consulta)
    referencia = date.fromisoformat(data_referencia) \
        if data_referencia else date.today()
    if not ultima:
        return {"ultima_movimentacao_fonte": None,
                "avisos": ["fonte não informou data da última "
                           "movimentação; conferir no tribunal"]}
    dias = (referencia - date.fromisoformat(ultima)).days
    avisos = []
    if dias > 30:
        avisos.append(
            f"fonte possivelmente atrasada: última movimentação em "
            f"{ultima} ({dias} dias antes da referência "
            f"{referencia.isoformat()}); conferir na consulta "
            "oficial do tribunal")
    return {"ultima_movimentacao_fonte": ultima,
            "dias_desde_ultima": dias, "avisos": avisos}


def _chamar(comando: str, tool: str, argumentos: dict,
            transporte: Transporte | None) -> Any:
    chamar = transporte or _transporte_mcp
    return _parse_conteudo(chamar(shlex.split(comando), tool, argumentos))


def consultar_processo_esteira(numero: str,
                               data_referencia: str | None = None,
                               comando_jud: str | None = None,
                               transporte: Transporte | None = None
                               ) -> dict:
    """Andamento via odisseu-jud-mcp; fallback embutido sem irmão."""
    comando = comando_jud or os.environ.get("ODISSEU_MCP_JUD", "")
    validacao = validar_cnj(numero)
    if not comando:
        return {"fonte": "embutido (odisseu-jud-mcp não configurado)",
                "validacao": validacao,
                "explicacao": explicar_cnj(numero),
                "avisos": ["sem ODISSEU_MCP_JUD: andamento real não "
                           "consultado; só validação/explicação do "
                           "número"]}
    try:
        consulta = _chamar(comando, "consultar_processo",
                           {"numero": numero}, transporte)
    except Exception as exc:  # irmão fora do ar: fallback com aviso
        return {"fonte": "embutido (falha no odisseu-jud-mcp)",
                "validacao": validacao,
                "explicacao": explicar_cnj(numero),
                "avisos": [f"odisseu-jud-mcp falhou "
                           f"({type(exc).__name__}); andamento não "
                           "consultado"]}
    avisos: list[str] = []
    if isinstance(consulta, dict) and consulta.get("erro"):
        avisos.append("andamento indisponível nesta chamada "
                      "(odisseu-jud-mcp/DataJud retornou erro); "
                      "conferir na consulta oficial do tribunal")
    publicacoes = None
    try:
        publicacoes = _chamar(comando, "consultar_publicacoes",
                              {"numero": numero}, transporte)
        texto_pub = json.dumps(publicacoes, ensure_ascii=False).lower()
        if "403" in texto_pub or "geogr" in texto_pub:
            avisos.append("DJEN bloqueado nesta rede (403 geográfico): "
                          "publicações não validadas daqui")
    except Exception:
        avisos.append("DJEN indisponível nesta chamada: publicações "
                      "não consultadas")
    atraso = avaliar_atraso(consulta, data_referencia)
    return {"fonte": "odisseu-jud-mcp (DataJud + DJEN)",
            "validacao": validacao, "consulta": consulta,
            "publicacoes": publicacoes,
            **atraso, "avisos": avisos + atraso["avisos"]}


def perguntar_rag_esteira(pergunta: str, tema: str = "habilitacao",
                          comando_rag: str | None = None,
                          transporte: Transporte | None = None) -> dict:
    """Checklist/lei via odisseu-rag com citação; fallback embutido."""
    comando = comando_rag or os.environ.get("ODISSEU_MCP_RAG", "")
    if not comando:
        return {"fonte": "embutido (odisseu-rag não configurado)",
                "checklist": consultar_checklist(tema),
                "avisos": ["sem ODISSEU_MCP_RAG: usando checklist "
                           "embutido, sem citação de documento"]}
    try:
        resposta = _chamar(comando, "perguntar",
                           {"pergunta": pergunta}, transporte)
    except Exception as exc:
        return {"fonte": "embutido (falha no odisseu-rag)",
                "checklist": consultar_checklist(tema),
                "avisos": [f"odisseu-rag falhou "
                           f"({type(exc).__name__}); usando checklist "
                           "embutido"]}
    return {"fonte": "odisseu-rag", "resposta": resposta, "avisos": []}


def montar_pacote_ferramenta(pasta_saida: str, numero_cnj: str,
                             vara: str, oab: str,
                             resumo: str | None = None,
                             fontes: str | None = None) -> dict:
    """Conferência final + pacote; erro de conferência bloqueia."""
    from pathlib import Path

    from .pacote import conferencia_final, montar_pacote_habilitacao

    minuta = Path(pasta_saida) / "minuta-habilitacao.md"
    if not minuta.is_file():
        raise FileNotFoundError(f"minuta não encontrada: {minuta}")
    texto = minuta.read_text(encoding="utf-8", errors="replace")
    conferencia = conferencia_final(texto, numero_cnj, vara, oab)
    if not conferencia["ok"]:
        raise ValueError(
            "conferência final reprovou a minuta: "
            + "; ".join(e["mensagem"] for e in conferencia["erros"]))
    pacote = montar_pacote_habilitacao(
        pasta_saida, minuta,
        resumo=resumo or "Pacote de habilitação preparado pela "
                         "esteira Odisseu; revisar antes de protocolar.",
        fontes=fontes or "Checklist de habilitação (odisseu-rag ou "
                         "embutido) e andamento (odisseu-jud-mcp ou "
                         "fallback) — ver histórico da tarefa.",
        checklist_anexos=["procuração assinada",
                          "documento do cliente",
                          "substabelecimento (se houver troca)",
                          "comprovação de poderes de quem assina (PJ)"])
    return {"conferencia": conferencia, **pacote}


def registro_esteira(transporte_jud: Transporte | None = None,
                     transporte_rag: Transporte | None = None,
                     comando_jud: str | None = None,
                     comando_rag: str | None = None
                     ) -> dict[str, Ferramenta]:
    """Registro completo: embutidas + esteira (irmãos) + documentos.

    ``documentos``/``pacote`` entram se os módulos estiverem presentes
    (são parte desta versão; import tardio evita acoplamento).
    """
    registro = registro_padrao()
    registro["consultar_processo_esteira"] = Ferramenta(
        "consultar_processo_esteira", "leitura",
        lambda numero, data_referencia=None:
            consultar_processo_esteira(
                numero, data_referencia=data_referencia,
                comando_jud=comando_jud, transporte=transporte_jud),
        "Andamento via odisseu-jud-mcp com aviso de atraso/fallback")
    registro["perguntar_rag_esteira"] = Ferramenta(
        "perguntar_rag_esteira", "leitura",
        lambda pergunta, tema="habilitacao":
            perguntar_rag_esteira(pergunta, tema=tema,
                                  comando_rag=comando_rag,
                                  transporte=transporte_rag),
        "Pergunta ao odisseu-rag com citação/fallback embutido")
    try:
        from .documentos import analisar_pasta_documentos
        registro["analisar_documentos"] = Ferramenta(
            "analisar_documentos", "leitura", analisar_pasta_documentos,
            "Analisa pasta de documentos: campos, poderes, pendências")
    except ImportError:
        pass
    try:
        from .pacote import conferencia_final  # noqa: F401
        registro["montar_pacote_habilitacao"] = Ferramenta(
            "montar_pacote_habilitacao", "escrita",
            montar_pacote_ferramenta,
            "Monta pacote de habilitação com conferência final e PDF")
    except ImportError:
        pass
    return registro
