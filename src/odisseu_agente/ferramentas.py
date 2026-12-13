"""Ferramentas embutidas do agente, cada uma com risco classificado.

O agente roda sozinho com estas ferramentas (sem depender dos irmãos
odisseu-jud-mcp/odisseu-rag). Ferramentas externas via MCP entram pelo
mesmo registro, com risco declarado — ver ``mcp_externo.py``.

Nenhuma ferramenta aqui protocola, envia ou exclui de verdade:
``protocolar_simulado`` apenas registra a intenção, para demonstrar a
trava de aprovação humana sem efeito externo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

from .seguranca import RISCOS

# -- CNJ -----------------------------------------------------------------

_JUSTICA = {
    "1": "Supremo Tribunal Federal", "2": "Conselho Nacional de Justiça",
    "3": "Superior Tribunal de Justiça", "4": "Justiça Federal",
    "5": "Justiça do Trabalho", "6": "Justiça Eleitoral",
    "7": "Justiça Militar da União", "8": "Justiça Estadual",
    "9": "Justiça Militar Estadual",
}
_TRIBUNAIS_ESTADUAIS = {
    "01": "TJAC", "02": "TJAL", "03": "TJAP", "04": "TJAM", "05": "TJBA",
    "06": "TJCE", "07": "TJDFT", "08": "TJES", "09": "TJGO", "10": "TJMA",
    "11": "TJMT", "12": "TJMS", "13": "TJMG", "14": "TJPA", "15": "TJPB",
    "16": "TJPR", "17": "TJPE", "18": "TJPI", "19": "TJRJ", "20": "TJRN",
    "21": "TJRS", "22": "TJRO", "23": "TJRR", "24": "TJSC", "25": "TJSE",
    "26": "TJSP", "27": "TJTO",
}


def _digitos_cnj(numero: str) -> str:
    return re.sub(r"\D", "", numero or "")


def validar_cnj(numero: str) -> dict:
    """Valida formato e dígito verificador (módulo 97) do número CNJ."""
    d = _digitos_cnj(numero)
    if len(d) != 20:
        return {"valido": False, "motivo": f"esperados 20 dígitos, "
                f"recebidos {len(d)}", "numero": numero}
    base = d[:7] + d[9:]  # sem o dígito verificador (posições 7-8)
    esperado = 98 - (int(base + "00") % 97)
    informado = int(d[7:9])
    return {"valido": esperado == informado,
            "digito_esperado": f"{esperado:02d}",
            "digito_informado": d[7:9],
            "numero_formatado": (f"{d[:7]}-{d[7:9]}.{d[9:13]}."
                                 f"{d[13]}.{d[14:16]}.{d[16:]}")}


def explicar_cnj(numero: str) -> dict:
    """Decodifica o número CNJ segmento a segmento, sem chamar API."""
    v = validar_cnj(numero)
    if not v["valido"] and len(_digitos_cnj(numero)) != 20:
        return {**v, "explicacao": "número inválido, nada a explicar"}
    d = _digitos_cnj(numero)
    justica, tribunal = d[13], d[14:16]
    nome_tribunal = (_TRIBUNAIS_ESTADUAIS.get(tribunal, f"tribunal {tribunal}")
                     if justica == "8" else f"tribunal {tribunal}")
    return {
        **v,
        "sequencial": d[:7], "ano_distribuicao": int(d[9:13]),
        "justica": _JUSTICA.get(justica, f"ramo {justica}"),
        "tribunal": nome_tribunal, "unidade_origem": d[16:],
        "nao_revela": ["partes e advogados", "classe e assunto",
                       "nome exato da vara/comarca", "andamento"],
    }


# -- checklist / documentos ----------------------------------------------

CHECKLISTS: dict[str, dict] = {
    "habilitacao": {
        "titulo": "Checklist de habilitação em processo (fictício)",
        "itens": [
            "procuração com poderes gerais e, se preciso, especiais "
            "(CPC art. 105)",
            "documentos do cliente PF (RG/CPF) ou PJ (contrato social, "
            "ata e comprovação de poderes de quem assina)",
            "substabelecimento com/sem reserva, se houver troca de "
            "advogado",
            "petição de habilitação com pedido de cadastramento no "
            "PJe/eproc/Projudi",
            "pedido expresso de intimações só em nome do advogado/"
            "sociedade (CPC art. 272, § 5º)",
            "conferência pós-protocolo: vínculo ativo e primeira "
            "intimação recebida",
        ],
        "documentos_esperados": ["procuracao", "documento-cliente",
                                 "peticao-habilitacao"],
    },
    "diligencia": {
        "titulo": "Checklist de diligência processual (fictício)",
        "itens": [
            "confirmar vara/serventia e canal (balcão virtual, e-mail, "
            "presencial)",
            "levar número CNJ, OAB e protocolo do pedido",
            "registrar data, serventia, servidor e próximo passo",
            "controlar prazo fatal em dias úteis (CPC art. 219)",
            "escalar para corregedoria se travar sem resposta",
        ],
        "documentos_esperados": ["peticao", "comprovante"],
    },
}


def consultar_checklist(tema: str) -> dict:
    """Consulta o checklist embutido (habilitacao ou diligencia)."""
    chave = re.sub(r"[^a-z]", "", (tema or "").lower()
                   .translate(str.maketrans("áàâãéêíóôõúç", "aaaaeeiooouc")))
    for nome, dados in CHECKLISTS.items():
        if nome in chave or chave in nome:
            return {"tema": nome, **dados}
    return {"erro": f"tema desconhecido: {tema!r}",
            "temas": sorted(CHECKLISTS)}


def conferir_documentos(pasta: str, esperados: list[str]) -> dict:
    """Confere se os documentos esperados existem numa pasta local."""
    base = Path(pasta)
    presentes = sorted(p.name for p in base.iterdir() if p.is_file()) \
        if base.is_dir() else []
    faltando, encontrados = [], {}
    for esperado in esperados:
        achou = [n for n in presentes
                 if esperado.lower() in n.lower()]
        if achou:
            encontrados[esperado] = achou[0]
        else:
            faltando.append(esperado)
    return {"pasta": str(base), "encontrados": encontrados,
            "faltando": faltando, "completo": not faltando,
            "arquivos_na_pasta": presentes}


# -- minuta ---------------------------------------------------------------

MODELO_HABILITACAO = """\
MODELO FICTÍCIO — revisar com advogado antes de qualquer uso.

Excelentíssimo(a) Senhor(a) Doutor(a) Juiz(a) de Direito da
{{vara}} — processo nº {{numero_cnj}}

{{cliente}}, já qualificado(a) nos autos, vem, por seu advogado
{{advogado}} (OAB {{oab}}), requerer sua HABILITAÇÃO no feito,
juntando procuração e documentos, e pedir que todas as intimações
sejam feitas exclusivamente em nome de {{advogado}}, nos termos do
art. 272, § 5º, do CPC, sob pena de nulidade.

Nestes termos, pede deferimento.
{{cidade}}, {{data}}.
{{advogado}} — OAB {{oab}}
"""


def gerar_minuta_habilitacao(pasta_saida: str, cliente: str,
                             numero_cnj: str, advogado: str,
                             oab: str, vara: str = "vara (fictícia)",
                             cidade: str = "Salvador/BA") -> dict:
    """Gera minuta de petição de habilitação na pasta de trabalho."""
    valores = {"cliente": cliente, "numero_cnj": numero_cnj,
               "advogado": advogado, "oab": oab, "vara": vara,
               "cidade": cidade, "data": date.today().strftime("%d/%m/%Y")}
    texto = MODELO_HABILITACAO
    for chave, valor in valores.items():
        texto = texto.replace("{{" + chave + "}}", str(valor))
    destino = Path(pasta_saida)
    destino.mkdir(parents=True, exist_ok=True)
    arquivo = destino / "minuta-habilitacao.md"
    arquivo.write_text(texto, encoding="utf-8")
    return {"arquivo": str(arquivo), "bytes": len(texto.encode()),
            "aviso": "minuta fictícia gerada localmente; nada foi "
                     "protocolado"}


# -- prazos ----------------------------------------------------------------

def _pascoa(ano: int) -> date:
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    f, g = (b + 8) // 25, (b - (b // 100) + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = ((h + l - 7 * m + 114) % 31) + 1
    return date(ano, mes, dia)


def feriados_nacionais(ano: int) -> set[date]:
    pascoa = _pascoa(ano)
    fixos = [(1, 1), (4, 21), (5, 1), (9, 7), (10, 12), (11, 2),
             (11, 15), (11, 20), (12, 25)]
    return ({date(ano, m, d) for m, d in fixos}
            | {pascoa - timedelta(days=48),   # segunda de carnaval
               pascoa - timedelta(days=47),   # terça de carnaval
               pascoa - timedelta(days=2),    # sexta-feira santa
               pascoa + timedelta(days=60)})  # Corpus Christi


def calcular_prazo(data_inicio: str, dias_uteis: int) -> dict:
    """Data final contando dias úteis (CPC art. 219), feriados nacionais.

    Não considera feriados locais nem recesso forense — conferir no
    tribunal. A contagem começa no primeiro dia útil seguinte.
    """
    atual = date.fromisoformat(data_inicio)
    feriados: set[date] = set()
    restantes = int(dias_uteis)
    while restantes > 0:
        atual += timedelta(days=1)
        feriados |= feriados_nacionais(atual.year)
        if atual.weekday() < 5 and atual not in feriados:
            restantes -= 1
    return {"data_inicio": data_inicio, "dias_uteis": int(dias_uteis),
            "data_final": atual.isoformat(),
            "aviso": "feriados nacionais apenas; conferir feriados "
                     "locais e recesso do tribunal"}


# -- andamento / intimações ------------------------------------------------

_URGENTE = ("liminar", "tutela", "penhora", "bloqueio", "audiência",
            "audiencia", "sentença", "sentenca", "prazo fatal")
_RE_PRAZO = re.compile(r"(\d+)\s*dias")


def resumir_andamento(movimentacoes: list[dict]) -> dict:
    """Resumo determinístico de movimentações fictícias (JSON)."""
    ordenadas = sorted(movimentacoes, key=lambda m: m.get("data", ""))
    if not ordenadas:
        return {"total": 0, "resumo": "sem movimentações fornecidas"}
    ultima = ordenadas[-1]
    return {"total": len(ordenadas),
            "primeira": ordenadas[0], "ultima": ultima,
            "resumo": (f"{len(ordenadas)} movimentações; última em "
                       f"{ultima.get('data')}: {ultima.get('nome')}")}


def classificar_intimacoes(intimacoes: list[dict],
                           data_base: str | None = None) -> dict:
    """Classifica intimações fictícias por urgência e monta a fila."""
    base = date.fromisoformat(data_base) if data_base else date.today()
    fila = []
    for item in intimacoes:
        texto = (item.get("texto") or "").lower()
        m = _RE_PRAZO.search(texto)
        dias = int(m.group(1)) if m else None
        urgente = any(p in texto for p in _URGENTE) or \
            (dias is not None and dias <= 5)
        fila.append({
            **item, "prazo_dias": dias,
            "urgencia": "alta" if urgente else
                        ("media" if dias else "baixa"),
            "vencimento_estimado":
                calcular_prazo(base.isoformat(), dias)["data_final"]
                if dias else None,
        })
    ordem = {"alta": 0, "media": 1, "baixa": 2}
    fila.sort(key=lambda i: (ordem[i["urgencia"]],
                             i["vencimento_estimado"] or "9999"))
    return {"total": len(fila), "fila": fila,
            "altas": sum(1 for i in fila if i["urgencia"] == "alta")}


def protocolar_simulado(descricao: str, arquivo: str = "") -> dict:
    """AÇÃO DEFINITIVA SIMULADA: registra a intenção, não protocola.

    Existe para demonstrar a trava de aprovação humana. Num escritório
    real, este é o ponto onde entraria a integração com o PJe — e é
    exatamente por isso que o agente para antes e pede aprovação.
    """
    return {"simulado": True, "acao": "protocolar",
            "descricao": descricao, "arquivo": arquivo,
            "efeito_externo": "nenhum — registro local apenas"}


# -- registro ---------------------------------------------------------------

@dataclass
class Ferramenta:
    nome: str
    risco: str
    funcao: Callable[..., Any]
    descricao: str

    def __post_init__(self) -> None:
        if self.risco not in RISCOS:
            raise ValueError(f"risco inválido: {self.risco!r}")


def registro_padrao() -> dict[str, Ferramenta]:
    ferramentas = [
        Ferramenta("validar_cnj", "leitura", validar_cnj,
                   "Valida formato e dígito verificador do número CNJ"),
        Ferramenta("explicar_cnj", "leitura", explicar_cnj,
                   "Decodifica o número CNJ segmento a segmento"),
        Ferramenta("consultar_checklist", "leitura", consultar_checklist,
                   "Checklist embutido de habilitação/diligência"),
        Ferramenta("conferir_documentos", "leitura", conferir_documentos,
                   "Confere documentos esperados numa pasta local"),
        Ferramenta("calcular_prazo", "leitura", calcular_prazo,
                   "Prazo em dias úteis com feriados nacionais"),
        Ferramenta("resumir_andamento", "leitura", resumir_andamento,
                   "Resume movimentações fornecidas em JSON"),
        Ferramenta("classificar_intimacoes", "leitura",
                   classificar_intimacoes,
                   "Classifica intimações por urgência e prazo"),
        Ferramenta("gerar_minuta_habilitacao", "escrita",
                   gerar_minuta_habilitacao,
                   "Gera minuta de habilitação na pasta de trabalho"),
        Ferramenta("protocolar_simulado", "definitiva",
                   protocolar_simulado,
                   "Ação definitiva SIMULADA (exige aprovação humana)"),
    ]
    return {f.nome: f for f in ferramentas}
