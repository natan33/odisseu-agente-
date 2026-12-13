"""Segurança do odisseu-agente: mascaramento e classificação de risco.

Mesmo padrão do odisseu-rag: CPF/CNPJ só são mascarados com dígito
verificador válido, para não mutilar número de artigo, lei ou processo.
O mascaramento é aplicado em TODO log e saída do agente — o que não
entra no registro não vaza em histórico, relatório nem backup.

Risco por ferramenta (a trava central do agente):

- ``leitura``    — só lê/consulta: executa automaticamente.
- ``escrita``    — escreve arquivo local na pasta de trabalho isolada:
  executa automaticamente, sempre com log.
- ``definitiva`` — ação externa ou irreversível (protocolar, enviar,
  excluir): NUNCA executa sem aprovação humana explícita. Neste projeto
  a ação definitiva de exemplo é simulada/registrada, não real.
"""

from __future__ import annotations

import json
import re
from typing import Any

RISCOS = ("leitura", "escrita", "definitiva")


def _cpf_valido(d: str) -> bool:
    if len(d) != 11 or len(set(d)) == 1:
        return False
    for pos in (9, 10):
        soma = sum(int(d[i]) * (pos + 1 - i) for i in range(pos))
        if (soma * 10) % 11 % 10 != int(d[pos]):
            return False
    return True


def _cnpj_valido(d: str) -> bool:
    if len(d) != 14 or len(set(d)) == 1:
        return False
    for pos, pesos in ((12, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]),
                       (13, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])):
        resto = sum(int(d[i]) * pesos[i] for i in range(pos)) % 11
        if (0 if resto < 2 else 11 - resto) != int(d[pos]):
            return False
    return True


_RE_CPF_FMT = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")
_RE_CNPJ_FMT = re.compile(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b")
_RE_DIGITOS = re.compile(r"\b\d{11}\b|\b\d{14}\b")
_RE_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_RE_TELEFONE = re.compile(r"\(?\b\d{2}\)?\s?9?\d{4}-\d{4}\b")
_RE_RG = re.compile(r"(?i)\bRG[:\s]*\d{1,2}\.?\d{3}\.?\d{3}-?[\dXx]\b")
# Nome só após rótulo explícito (Nome:/Cliente:/Outorgante:), para não
# mutilar texto jurídico comum ("art. 272 do CPC" fica intacto).
_RE_NOME_ROTULO = re.compile(
    r"(?i)\b(nome|cliente|outorgante|requerente|parte)\"?\s*:\s*\"?"
    r"([A-ZÀ-Ú][\wÀ-ú']+(?:\s+(?:de|da|do|das|dos|e)\s+"
    r"[A-ZÀ-Ú][\wÀ-ú']+|\s+[A-ZÀ-Ú][\wÀ-ú']+){1,5})")
_RE_ENDERECO = re.compile(
    r"(?i)\b(rua|avenida|av\.|travessa|alameda|estrada|rodovia)\s+"
    r"[^,;\n]{3,60},\s*(?:n[ºo.]?\s*)?\d{1,6}\b")


def mascarar_texto(texto: str) -> tuple[str, dict[str, int]]:
    """Mascara dados pessoais; devolve (texto, contagem por tipo)."""
    contagem: dict[str, int] = {}

    def troca(tipo: str, rotulo: str):
        def _sub(m: re.Match) -> str:
            contagem[tipo] = contagem.get(tipo, 0) + 1
            return rotulo
        return _sub

    def _cpf(m: re.Match) -> str:
        if _cpf_valido(re.sub(r"\D", "", m.group())):
            return troca("cpf", "[CPF MASCARADO]")(m)
        return m.group()

    def _cnpj(m: re.Match) -> str:
        if _cnpj_valido(re.sub(r"\D", "", m.group())):
            return troca("cnpj", "[CNPJ MASCARADO]")(m)
        return m.group()

    def _digitos(m: re.Match) -> str:
        d = m.group()
        if len(d) == 11 and _cpf_valido(d):
            return troca("cpf", "[CPF MASCARADO]")(m)
        if len(d) == 14 and _cnpj_valido(d):
            return troca("cnpj", "[CNPJ MASCARADO]")(m)
        return d

    texto = _RE_CNPJ_FMT.sub(_cnpj, texto)
    texto = _RE_CPF_FMT.sub(_cpf, texto)
    texto = _RE_EMAIL.sub(troca("email", "[E-MAIL MASCARADO]"), texto)
    texto = _RE_RG.sub(troca("rg", "[RG MASCARADO]"), texto)
    texto = _RE_TELEFONE.sub(troca("telefone", "[TELEFONE MASCARADO]"), texto)
    texto = _RE_DIGITOS.sub(_digitos, texto)

    def _nome(m: re.Match) -> str:
        contagem["nome"] = contagem.get("nome", 0) + 1
        return f"{m.group(1)}: [NOME MASCARADO]"

    texto = _RE_NOME_ROTULO.sub(_nome, texto)
    texto = _RE_ENDERECO.sub(
        troca("endereco", "[ENDEREÇO MASCARADO]"), texto)
    return texto, contagem


def mascarar(obj: Any) -> Any:
    """Mascara recursivamente strings dentro de dict/list/tupla."""
    if isinstance(obj, str):
        return mascarar_texto(obj)[0]
    if isinstance(obj, dict):
        return {k: mascarar(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [mascarar(v) for v in obj]
    return obj


def resumir(obj: Any, limite: int = 300) -> str:
    """Resumo curto e mascarado para log (nunca o conteúdo inteiro)."""
    texto = obj if isinstance(obj, str) else json.dumps(
        obj, ensure_ascii=False, default=str)
    texto = mascarar_texto(texto)[0]
    return texto if len(texto) <= limite else texto[:limite] + "…"
