"""Entrada da esteira: análise de pasta de documentos do cliente.

Lê os arquivos de uma pasta (``.txt``/``.md`` sempre; ``.pdf`` com texto
via ``pypdf`` quando instalado — extra opcional, não é dependência do
pacote), identifica procuração e documento do cliente por nome **e**
conteúdo, extrai campos por regex e devolve um relatório de pendências.

Privacidade:

- CPF/CNPJ **nunca** voltam inteiros: a saída traz só a forma mascarada
  (``***.***.***-35`` / ``**.***.***/****-81``, apenas os dígitos
  verificadores visíveis, o bastante para conferir se procuração e
  documento são da mesma pessoa sem expor o número).
- O nome extraído volta em claro porque é parâmetro de trabalho da
  esteira (vai para a minuta); quem logar o retorno deve mascarar o log
  (``seguranca.mascarar``/``resumir``), como no resto do agente.

OCR: PDF sem texto extraível (digitalizado como imagem) é detectado e
reportado com ``precisa_ocr=True`` e pendência própria, mas **não** é
lido — OCR é interface futura (extra opcional planejado, ex.:
``pytesseract`` + ``pdf2image``/poppler, ou serviço equivalente). Sem
``pypdf`` instalado, todo PDF vira pendência ``pdf_sem_leitor`` com a
instrução de instalação; nada quebra.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

# Poderes especiais do CPC art. 105 (exigem outorga expressa).
PODERES_ESPECIAIS: tuple[str, ...] = (
    "receber citação",
    "confessar",
    "transigir",
    "desistir",
    "renunciar",
    "receber e dar quitação",
    "substabelecer",
)

# Padrões sobre texto normalizado (minúsculas, sem acentos).
_PADROES_PODERES: dict[str, str] = {
    "receber citação": r"receber\s+(?:a\s+)?citacao",
    "confessar": r"\bconfessar\b",
    "transigir": r"\btransigir\b",
    "desistir": r"\bdesistir\b",
    "renunciar": r"\brenunciar\b",
    "receber e dar quitação": r"(?:receber\s+e\s+)?dar\s+quitacao",
    "substabelecer": r"\bsubstabelecer\b",
}

_RE_NOME = re.compile(
    r"(?im)^[ \t]*(?:nome(?:\s+completo)?|cliente|outorgante|requerente)"
    r"[ \t]*:[ \t]*(.+?)[ \t]*$")
# Fallback p/ texto corrido (ex.: PDF sem quebra de linha após o rótulo).
_RE_NOME_INLINE = re.compile(
    r"(?i)(?:^|[.\n;]\s*)(?:nome(?:\s+completo)?|cliente|outorgante|"
    r"requerente)\s*:\s*([^\n.,;]+)")
_RE_CPF_FMT = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")
_RE_CNPJ_FMT = re.compile(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b")
_RE_CPF_ROTULO = re.compile(r"(?i)\bCPF\b[^\d]{0,12}(\d{11})\b")
_RE_CNPJ_ROTULO = re.compile(r"(?i)\bCNPJ\b[^\d]{0,12}(\d{14})\b")
_RE_OAB = re.compile(
    r"(?i)\bOAB\s*[/\- ]\s*([A-Z]{2})\b\s*(?:n[ºo°.]?\s*)?([\d.]{4,7}\d)")
_RE_CNJ = re.compile(r"\b\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}\b")
_RE_ASSINATURA = re.compile(
    r"assinad|assinatura|certificado digital|icp-?brasil")

_EXT_TEXTO = {".txt", ".md", ".markdown"}
_MIN_TEXTO_PDF = 20  # abaixo disso, PDF é imagem digitalizada -> OCR


def _normalizar(texto: str) -> str:
    """Minúsculas sem acentos, para casar nome de arquivo e conteúdo."""
    sem_acento = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in sem_acento
                   if not unicodedata.combining(c)).lower()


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


def _mascarar_cpf(digitos: str) -> str:
    return f"***.***.***-{digitos[-2:]}"


def _mascarar_cnpj(digitos: str) -> str:
    return f"**.***.***/****-{digitos[-2:]}"


def extrair_campos(texto: str) -> dict:
    """Extrai campos de um texto (procuração/documento) por regex.

    Devolve ``nome`` (em claro — parâmetro de trabalho, ver docstring do
    módulo), ``cpf_mascarado``/``cnpj_mascarado`` (nunca inteiros),
    ``cpf_cnpj_valido`` (dígito verificador), ``oab`` normalizada
    (``OAB/BA 12.345``), ``numeros_cnj``, ``poderes_especiais``
    detectados, ``menciona_poderes_especiais`` e ``assinatura_presente``.
    """
    texto = texto or ""
    norm = _normalizar(texto)

    nome = None
    m = _RE_NOME.search(texto) or _RE_NOME_INLINE.search(texto)
    if m:
        nome = re.split(r"(?i)\b(?:cpf|cnpj|rg|oab)\b\s*[:.]?",
                        m.group(1))[0].strip(" ,;-") or None

    cpf = _RE_CPF_FMT.search(texto) or _RE_CPF_ROTULO.search(texto)
    cnpj = _RE_CNPJ_FMT.search(texto) or _RE_CNPJ_ROTULO.search(texto)
    cpf_d = re.sub(r"\D", "", cpf.group(1) if cpf and cpf.groups()
                   else cpf.group()) if cpf else None
    cnpj_d = re.sub(r"\D", "", cnpj.group(1) if cnpj and cnpj.groups()
                    else cnpj.group()) if cnpj else None

    oab = None
    m = _RE_OAB.search(texto)
    if m:
        oab = f"OAB/{m.group(1).upper()} {m.group(2)}"

    poderes = [p for p in PODERES_ESPECIAIS
               if re.search(_PADROES_PODERES[p], norm)]
    # "sem assinatura"/"não assinado" não conta como assinatura presente.
    norm_assinatura = re.sub(
        r"\b(?:sem|nao|nenhuma?|falta(?:\s+de)?)\s+(?:\w+\s+)?"
        r"(?:assinatura|assinado|assinada)\b", "", norm)

    return {
        "nome": nome,
        "cpf_mascarado": _mascarar_cpf(cpf_d) if cpf_d else None,
        "cnpj_mascarado": _mascarar_cnpj(cnpj_d) if cnpj_d else None,
        "cpf_valido": _cpf_valido(cpf_d) if cpf_d else None,
        "cnpj_valido": _cnpj_valido(cnpj_d) if cnpj_d else None,
        "oab": oab,
        "numeros_cnj": sorted(set(_RE_CNJ.findall(texto))),
        "poderes_especiais": poderes,
        "menciona_poderes_especiais": "poderes especiais" in norm,
        "assinatura_presente": bool(_RE_ASSINATURA.search(norm_assinatura)),
    }


def _ler_pdf(caminho: Path) -> tuple[str | None, dict | None]:
    """(texto, pendência). Sem pypdf ou sem texto -> pendência clara."""
    try:
        from pypdf import PdfReader
    except ImportError:
        return None, {
            "codigo": "pdf_sem_leitor", "arquivo": caminho.name,
            "mensagem": "PDF não lido: instale o extra opcional pypdf "
                        "(pip install pypdf) para ler PDF com texto"}
    try:
        leitor = PdfReader(str(caminho))
        texto = "\n".join(p.extract_text() or "" for p in leitor.pages)
    except Exception as exc:  # PDF corrompido/protegido: pendência, não crash
        return None, {
            "codigo": "pdf_ilegivel", "arquivo": caminho.name,
            "mensagem": f"PDF não pôde ser lido ({type(exc).__name__}); "
                        "conferir o arquivo manualmente"}
    if len(texto.strip()) < _MIN_TEXTO_PDF:
        return None, {
            "codigo": "precisa_ocr", "arquivo": caminho.name,
            "mensagem": "PDF sem texto extraível (provável digitalização "
                        "como imagem): precisa de OCR, ainda não "
                        "implementado (extra futuro)"}
    return texto, None


def _classificar(nome_arquivo: str, texto: str | None) -> str:
    """procuracao | documento_cliente | outro, por nome + conteúdo."""
    nome = _normalizar(nome_arquivo)
    conteudo = _normalizar(texto or "")
    if ("procuracao" in nome or "procuracao" in conteudo
            or ("outorgante" in conteudo and "outorgado" in conteudo)):
        return "procuracao"
    if any(p in nome for p in ("documento-cliente", "documento_cliente",
                               "documento do cliente", "rg", "cpf",
                               "cnh", "contrato-social", "contrato_social")):
        return "documento_cliente"
    if texto and _RE_NOME.search(texto) and (
            _RE_CPF_FMT.search(texto) or _RE_CNPJ_FMT.search(texto)):
        return "documento_cliente"
    return "outro"


def analisar_pasta_documentos(pasta: str | Path,
                              numero_cnj_esperado: str | None = None) -> dict:
    """Analisa a pasta de documentos e devolve campos + pendências.

    ``numero_cnj_esperado`` (opcional): se informado e nenhum documento
    citar esse CNJ, entra pendência ``cnj_divergente`` (ou
    ``cnj_nao_encontrado``, se nenhum CNJ aparecer).

    Retorno::

        {"pasta", "arquivos": [{"nome", "tipo", "extensao", "lido",
                                "precisa_ocr"}],
         "procuracao": {"encontrada", "arquivo", "poderes_especiais",
                        "assinatura_presente", ...} ,
         "documento_cliente": {"encontrado", "arquivo"},
         "campos": {"nome", "cpf_cnpj_mascarado", "tipo_pessoa",
                    "oab", "numero_cnj"},
         "pendencias": [{"codigo", "mensagem", "arquivo"?}],
         "completo": bool}

    CPF/CNPJ só mascarados; nome em claro (parâmetro de trabalho).
    """
    base = Path(pasta)
    pendencias: list[dict] = []
    arquivos: list[dict] = []
    textos: dict[str, tuple[str, dict]] = {}  # tipo -> (arquivo, campos)

    if not base.is_dir():
        return {"pasta": str(base), "arquivos": [],
                "procuracao": {"encontrada": False, "arquivo": None},
                "documento_cliente": {"encontrado": False,
                                      "arquivo": None},
                "campos": {"nome": None, "cpf_cnpj_mascarado": None,
                           "tipo_pessoa": None, "oab": None,
                           "numero_cnj": None},
                "pendencias": [{"codigo": "pasta_inexistente",
                                "mensagem": f"pasta não encontrada: {base}"}],
                "completo": False}

    for caminho in sorted(p for p in base.iterdir() if p.is_file()):
        ext = caminho.suffix.lower()
        texto, precisa_ocr = None, False
        if ext in _EXT_TEXTO:
            texto = caminho.read_text(encoding="utf-8", errors="replace")
        elif ext == ".pdf":
            texto, pend = _ler_pdf(caminho)
            if pend:
                pendencias.append(pend)
                precisa_ocr = pend["codigo"] == "precisa_ocr"
        else:
            pendencias.append({
                "codigo": "formato_nao_suportado", "arquivo": caminho.name,
                "mensagem": f"formato {ext or '(sem extensão)'} não lido; "
                            "suportados: .txt, .md e .pdf com texto"})
        tipo = _classificar(caminho.name, texto)
        arquivos.append({"nome": caminho.name, "tipo": tipo,
                         "extensao": ext, "lido": texto is not None,
                         "precisa_ocr": precisa_ocr})
        if texto is not None and tipo != "outro" and tipo not in textos:
            textos[tipo] = (caminho.name, extrair_campos(texto))

    proc = textos.get("procuracao")
    doc = textos.get("documento_cliente")
    # Arquivo classificado mas não lido (PDF sem pypdf/OCR) conta como
    # presente-mas-ilegível: a pendência de leitura já foi registrada.
    proc_arquivo = next((a["nome"] for a in arquivos
                         if a["tipo"] == "procuracao"), None)
    doc_arquivo = next((a["nome"] for a in arquivos
                        if a["tipo"] == "documento_cliente"), None)

    if proc_arquivo is None:
        pendencias.append({"codigo": "faltando_procuracao",
                           "mensagem": "nenhuma procuração encontrada "
                                       "na pasta (nome ou conteúdo)"})
    if doc_arquivo is None:
        pendencias.append({"codigo": "faltando_documento_cliente",
                           "mensagem": "nenhum documento do cliente "
                                       "encontrado na pasta (nome ou "
                                       "conteúdo)"})

    campos_proc = proc[1] if proc else {}
    campos_doc = doc[1] if doc else {}

    if proc:
        if not campos_proc["poderes_especiais"]:
            pendencias.append({
                "codigo": "sem_poderes_especiais", "arquivo": proc[0],
                "mensagem": "procuração sem poderes especiais detectados "
                            "(CPC art. 105: receber citação, confessar, "
                            "transigir, desistir, renunciar, receber e "
                            "dar quitação, substabelecer); confirmar se "
                            "o caso exige algum"})
        if not campos_proc["assinatura_presente"]:
            pendencias.append({
                "codigo": "sem_assinatura", "arquivo": proc[0],
                "mensagem": "nenhuma menção a assinatura/certificado "
                            "digital no texto da procuração; conferir "
                            "a assinatura manualmente"})

    for rotulo, campos in (("procuração", campos_proc),
                           ("documento do cliente", campos_doc)):
        if campos.get("cpf_valido") is False:
            pendencias.append({
                "codigo": "cpf_invalido",
                "mensagem": f"CPF citado na/no {rotulo} não passa no "
                            "dígito verificador; conferir o número"})
        if campos.get("cnpj_valido") is False:
            pendencias.append({
                "codigo": "cnpj_invalido",
                "mensagem": f"CNPJ citado na/no {rotulo} não passa no "
                            "dígito verificador; conferir o número"})

    cnjs = sorted(set(campos_proc.get("numeros_cnj", []))
                  | set(campos_doc.get("numeros_cnj", [])))
    if numero_cnj_esperado:
        esperado = re.sub(r"\D", "", numero_cnj_esperado)
        if not cnjs:
            pendencias.append({
                "codigo": "cnj_nao_encontrado",
                "mensagem": "nenhum número CNJ citado nos documentos; "
                            f"esperado {numero_cnj_esperado}"})
        elif esperado not in {re.sub(r"\D", "", c) for c in cnjs}:
            pendencias.append({
                "codigo": "cnj_divergente",
                "mensagem": f"CNJ dos documentos ({', '.join(cnjs)}) "
                            f"diverge do esperado ({numero_cnj_esperado})"})

    cpf_cnpj = (campos_doc.get("cpf_mascarado")
                or campos_doc.get("cnpj_mascarado")
                or campos_proc.get("cpf_mascarado")
                or campos_proc.get("cnpj_mascarado"))
    tipo_pessoa = None
    if campos_doc.get("cpf_mascarado") or campos_proc.get("cpf_mascarado"):
        tipo_pessoa = "PF"
    elif campos_doc.get("cnpj_mascarado") or \
            campos_proc.get("cnpj_mascarado"):
        tipo_pessoa = "PJ"

    return {
        "pasta": str(base),
        "arquivos": arquivos,
        "procuracao": {
            "encontrada": proc_arquivo is not None,
            "arquivo": proc_arquivo,
            "lida": proc is not None,
            "poderes_especiais": campos_proc.get("poderes_especiais", []),
            "menciona_poderes_especiais":
                campos_proc.get("menciona_poderes_especiais", False),
            "assinatura_presente":
                campos_proc.get("assinatura_presente", False),
        },
        "documento_cliente": {
            "encontrado": doc_arquivo is not None,
            "arquivo": doc_arquivo,
            "lido": doc is not None,
        },
        "campos": {
            "nome": campos_proc.get("nome") or campos_doc.get("nome"),
            "cpf_cnpj_mascarado": cpf_cnpj,
            "tipo_pessoa": tipo_pessoa,
            "oab": campos_proc.get("oab") or campos_doc.get("oab"),
            "numero_cnj": cnjs[0] if cnjs else None,
            "numeros_cnj": cnjs,
        },
        "pendencias": pendencias,
        "completo": not pendencias,
    }
