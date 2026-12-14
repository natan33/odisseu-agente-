"""Saída da esteira: conferência final da minuta e pacote de habilitação.

- ``conferencia_final``: checagens determinísticas antes de a minuta
  sair da esteira (CNJ válido e citado, vara, OAB preenchida,
  exclusividade de intimações do CPC art. 272, nenhum placeholder
  restante). Erro bloqueia (``ok=False``); aviso é para revisão humana.
- ``montar_pacote_habilitacao``: cria ``pacote-habilitacao/`` com a
  minuta, resumo, fontes citadas e checklist de anexos, e tenta gerar
  o PDF da minuta via LibreOffice headless (``soffice``). Sem
  LibreOffice (ou se a conversão falhar), o pacote sai só com o
  Markdown e o retorno traz ``pdf_ok=False`` + ``aviso`` explicando.

Nada aqui protocola ou envia: o pacote é local, para revisão humana.
Resumo/fontes/checklist passam por ``seguranca.mascarar`` antes de
gravar; a minuta é gravada como recebida (é a peça em si).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unicodedata
from pathlib import Path

from .ferramentas import validar_cnj
from .normalizacao_vara import revisar_numero_vara
from .seguranca import mascarar

_RE_PLACEHOLDER_CHAVES = re.compile(r"\{\{[^{}]+\}\}")
# [NOME DO CLIENTE], [OAB], [VARA]... (caixa alta entre colchetes).
_RE_PLACEHOLDER_COLCHETES = re.compile(r"\[[A-ZÀ-Ú][A-ZÀ-Ú0-9 /_-]{1,40}\]")
_RE_CNJ = re.compile(r"\b\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}\b")
_RE_OAB_OK = re.compile(r"(?i)\bOAB\s*[/\- ]\s*[A-Z]{2}\b\s*"
                        r"(?:n[ºo°.]?\s*)?[\d.]{4,7}\d")
_PLACEHOLDERS_OAB = ("[", "{{", "xxx", "00000", "uf 0", "oab/uf")


def _normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in sem_acento
                   if not unicodedata.combining(c)).lower()


def _item(codigo: str, mensagem: str) -> dict:
    return {"codigo": codigo, "mensagem": mensagem}


def conferencia_final(texto_minuta: str, numero_cnj: str, vara: str,
                      oab: str) -> dict:
    """Confere a minuta pronta; devolve ``{"ok", "erros", "avisos"}``.

    Erros (bloqueiam): CNJ inválido ou divergente do citado na minuta,
    vara vazia/placeholder, OAB vazia/placeholder, falta do pedido de
    intimações exclusivamente em nome do advogado, placeholder
    ``{{...}}`` ou ``[NOME...]``/``[OAB]`` restante. Avisos: CNJ/vara
    não citados no texto, art. 272 não citado, OAB fora do formato
    ``OAB/UF número``, minuta muito curta ou sem menção a habilitação.
    """
    texto = texto_minuta or ""
    norm = _normalizar(texto)
    erros: list[dict] = []
    avisos: list[dict] = []

    validacao = validar_cnj(numero_cnj or "")
    if not validacao["valido"]:
        erros.append(_item(
            "cnj_invalido",
            f"número CNJ inválido: {numero_cnj!r} "
            f"({validacao.get('motivo', 'dígito verificador não confere')})"))
    citados = set(_RE_CNJ.findall(texto))
    if citados and re.sub(r"\D", "", numero_cnj or "") not in {
            re.sub(r"\D", "", c) for c in citados}:
        erros.append(_item(
            "cnj_divergente",
            f"minuta cita CNJ diferente ({', '.join(sorted(citados))}) "
            f"do informado ({numero_cnj})"))
    elif not citados:
        avisos.append(_item("cnj_nao_citado",
                            "número CNJ não aparece no texto da minuta"))

    vara_limpa = (vara or "").strip()
    if not vara_limpa or _RE_PLACEHOLDER_CHAVES.search(vara_limpa) \
            or _RE_PLACEHOLDER_COLCHETES.search(vara_limpa):
        erros.append(_item("vara_ausente",
                           "vara não preenchida (vazia ou placeholder)"))
    else:
        revisao = revisar_numero_vara(vara_limpa)
        if revisao.situacao == "ambiguo":
            erros.append(_item(
                "vara_ambigua",
                f"vara com mais de um ordinal ({vara_limpa}); "
                f"{revisao.justificativa} — revisão humana, "
                "sem escolha automática"))
        elif revisao.situacao == "vazio" and re.search(r"\d", vara_limpa):
            erros.append(_item(
                "vara_sem_numero",
                f"número da vara não aproveitável ({vara_limpa}); "
                f"{revisao.justificativa}"))
        elif _normalizar(vara_limpa) not in norm and not (
                revisao.numero and revisao.numero in texto):
            avisos.append(_item("vara_nao_citada",
                                f"vara informada ({vara_limpa}) não aparece "
                                "literalmente na minuta; conferir"))

    oab_limpa = (oab or "").strip()
    if not oab_limpa or any(p in oab_limpa.lower()
                            for p in _PLACEHOLDERS_OAB):
        erros.append(_item("oab_nao_preenchida",
                           "OAB não preenchida (vazia ou placeholder)"))
    elif not _RE_OAB_OK.search(oab_limpa):
        avisos.append(_item("oab_formato_incomum",
                            f"OAB fora do formato OAB/UF número: "
                            f"{oab_limpa!r}; conferir"))

    if "exclusivamente" not in norm or "intimac" not in norm:
        erros.append(_item(
            "sem_exclusividade_intimacoes",
            "minuta sem pedido de intimações exclusivamente em nome do "
            "advogado/sociedade (CPC art. 272, § 5º)"))
    elif "272" not in texto:
        avisos.append(_item("sem_citacao_art_272",
                            "exclusividade pedida, mas sem citar o "
                            "art. 272 do CPC; conferir"))

    placeholders = _RE_PLACEHOLDER_CHAVES.findall(texto) + [
        p for p in _RE_PLACEHOLDER_COLCHETES.findall(texto)
        if "MASCARADO" not in p]
    if placeholders:
        erros.append(_item(
            "placeholders_restantes",
            "placeholders não preenchidos na minuta: "
            + ", ".join(sorted(set(placeholders)))))

    if len(texto.strip()) < 200:
        avisos.append(_item("minuta_curta",
                            "minuta muito curta (< 200 caracteres); "
                            "conferir se está completa"))
    if "habilita" not in norm:
        avisos.append(_item("sem_mencao_habilitacao",
                            "minuta não menciona habilitação; conferir "
                            "se é a peça certa"))

    return {"ok": not erros, "erros": erros, "avisos": avisos}


def _como_markdown(valor: str | list | None, titulo: str,
                   checklist: bool = False) -> str:
    """Texto vira corpo; lista vira bullets (ou itens de checklist)."""
    if valor is None:
        corpo = "_(não informado)_"
    elif isinstance(valor, (list, tuple)):
        if not valor:
            corpo = "_(não informado)_"
        elif checklist:
            corpo = "\n".join(f"- [ ] {item}" for item in valor)
        else:
            corpo = "\n".join(f"- {item}" for item in valor)
    else:
        corpo = str(valor).strip() or "_(não informado)_"
    return mascarar(f"# {titulo}\n\n{corpo}\n")


def _tentar_pdf(minuta: Path, pasta_pacote: Path) -> tuple[Path | None, str | None]:
    """PDF via LibreOffice headless; (pdf, None) ou (None, aviso)."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return None, ("LibreOffice (soffice) não encontrado: pacote "
                      "gerado só com Markdown; instale o LibreOffice "
                      "para gerar o PDF da minuta")
    # Perfil temporário próprio: evita trava de instância já aberta.
    with tempfile.TemporaryDirectory(prefix="odisseu-lo-") as perfil:
        try:
            resultado = subprocess.run(
                [soffice, "--headless", "--norestore",
                 f"-env:UserInstallation=file://{perfil}",
                 "--convert-to", "pdf", "--outdir", str(pasta_pacote),
                 str(minuta)],
                capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, (f"falha ao chamar o LibreOffice "
                          f"({type(exc).__name__}): pacote gerado só "
                          "com Markdown")
    pdf = pasta_pacote / (minuta.stem + ".pdf")
    if resultado.returncode != 0 or not pdf.is_file():
        detalhe = (resultado.stderr or resultado.stdout or "").strip()
        return None, ("LibreOffice não converteu a minuta"
                      + (f": {detalhe[:200]}" if detalhe else "")
                      + "; pacote gerado só com Markdown")
    return pdf, None


def montar_pacote_habilitacao(pasta_saida: str | Path,
                              minuta_md: str | Path,
                              resumo: str | list | None = None,
                              fontes: str | list | None = None,
                              checklist_anexos: str | list | None = None,
                              gerar_pdf: bool = True) -> dict:
    """Monta ``<pasta_saida>/pacote-habilitacao/`` pronto para revisão.

    ``minuta_md``: caminho de um ``.md`` existente **ou** o texto
    Markdown da minuta. ``resumo``/``fontes``/``checklist_anexos``:
    texto ou lista de itens (checklist vira ``- [ ]``). Arquivos:
    ``minuta-habilitacao.md``, ``resumo.md``, ``fontes-citadas.md``,
    ``checklist-anexos.md`` e, se possível, ``minuta-habilitacao.pdf``
    via LibreOffice headless.

    Retorno: ``{"pasta_pacote", "arquivos", "pdf_ok", "pdf", "aviso"}``
    — sem LibreOffice/conversão, ``pdf_ok=False``, ``pdf=None`` e
    ``aviso`` explica o fallback (só Markdown).
    """
    pacote = Path(pasta_saida) / "pacote-habilitacao"
    pacote.mkdir(parents=True, exist_ok=True)

    origem = Path(minuta_md) if isinstance(minuta_md, (str, Path)) \
        and Path(minuta_md).is_file() else None
    texto_minuta = origem.read_text(encoding="utf-8", errors="replace") \
        if origem else str(minuta_md)

    arquivos: list[Path] = []
    minuta = pacote / "minuta-habilitacao.md"
    minuta.write_text(texto_minuta, encoding="utf-8")
    arquivos.append(minuta)
    for nome, conteudo in (
            ("resumo.md", _como_markdown(resumo, "Resumo")),
            ("fontes-citadas.md",
             _como_markdown(fontes, "Fontes citadas")),
            ("checklist-anexos.md",
             _como_markdown(checklist_anexos, "Checklist de anexos",
                            checklist=True))):
        destino = pacote / nome
        destino.write_text(conteudo, encoding="utf-8")
        arquivos.append(destino)

    pdf, aviso = (None, "geração de PDF desativada (gerar_pdf=False); "
                        "pacote só com Markdown") if not gerar_pdf \
        else _tentar_pdf(minuta, pacote)
    if pdf is not None:
        arquivos.append(pdf)

    return {"pasta_pacote": str(pacote),
            "arquivos": [str(a) for a in arquivos],
            "pdf_ok": pdf is not None,
            "pdf": str(pdf) if pdf else None,
            "aviso": aviso}
