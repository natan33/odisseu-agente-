"""Normalização de vara/turma com revisão: sugestão + evidência, nunca chute.

Regras (aprendidas com formatos reais problemáticos):
- "1 - ª" -> "1ª"; "03ª" -> "3ª"; "0 -" -> vazio (zero não é vara);
- ordinal no meio do texto é encontrado; dois ordinais = ambíguo, sem escolha;
- sugestão sempre com fonte/justificativa e situação: ok|vazio|ambiguo.
"""
import re
from dataclasses import dataclass

_ORDINAL = re.compile(r"(\d{1,3})\s*[ªº]")
_SOLTO = re.compile(r"^(\d{1,3})\s*-\s*ª")


@dataclass
class Revisao:
    original: str
    numero: str
    situacao: str  # ok | vazio | ambiguo
    justificativa: str


def revisar_numero_vara(texto: str) -> Revisao:
    t = (texto or "").strip()
    if not t:
        return Revisao(t, "", "vazio", "campo vazio")
    m = _SOLTO.match(t)
    if m:
        n = int(m.group(1))
        if n == 0:
            return Revisao(t, "", "vazio", "zero não é número de vara")
        return Revisao(t, f"{n}ª", "ok", "recomposto de 'N - ª'")
    achados = [int(x) for x in _ORDINAL.findall(t) if int(x) > 0]
    unicos = sorted(set(achados))
    if len(unicos) > 1:
        return Revisao(t, "", "ambiguo", f"múltiplos ordinais: {unicos}")
    if len(unicos) == 1:
        return Revisao(t, f"{unicos[0]}ª", "ok", "ordinal único, sem zero à esquerda")
    if re.fullmatch(r"0\s*-?", t):
        return Revisao(t, "", "vazio", "zero não é número de vara")
    return Revisao(t, "", "vazio", "nenhum ordinal encontrado")
