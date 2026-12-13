"""Cérebro plugável do agente.

Padrão: **planejador determinístico por regras** — funciona offline,
sem chave, e é reproduzível em teste. Ele reconhece a intenção da
tarefa por palavras-chave e escolhe um playbook; não entende linguagem
livre como um LLM (limitação assumida e documentada).

Opcional: **Ollama local** (``ODISSEU_OLLAMA_URL``, ex.
``http://localhost:11434``; modelo em ``ODISSEU_OLLAMA_MODELO``) para
escolher o playbook a partir de texto livre. Se o Ollama falhar ou
responder fora do catálogo, cai para as regras — o LLM sugere, quem
decide o que pode executar é a allowlist do playbook.

Outros provedores: implemente a interface ``Planejador`` (um método
``planejar(tarefa) -> str | None`` devolvendo o nome do playbook).
Nenhuma chave é embutida no projeto.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
import urllib.request
from typing import Protocol

from .playbooks import PLAYBOOKS

_REGRAS: list[tuple[str, tuple[str, ...]]] = [
    ("preparar-habilitacao",
     ("habilitacao", "habilitar", "substabelecimento", "procuracao")),
    ("triagem-intimacoes",
     ("intimacao", "intimacoes", "triagem", "prazos", "fila")),
    ("relatorio-andamento",
     ("andamento", "relatorio", "movimentacoes", "resumo do processo")),
]


def _normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in sem_acento if not unicodedata.combining(c)) \
        .lower()


class Planejador(Protocol):
    def planejar(self, tarefa: str) -> str | None:
        """Devolve o nome do playbook escolhido, ou None."""
        ...


class PlanejadorRegras:
    """Determinístico, offline, reproduzível."""

    def planejar(self, tarefa: str) -> str | None:
        texto = _normalizar(tarefa)
        for playbook, palavras in _REGRAS:
            if any(p in texto for p in palavras):
                return playbook
        return None


class PlanejadorOllama:
    """Usa um LLM local via Ollama; cai para regras em qualquer falha."""

    def __init__(self, url: str | None = None, modelo: str | None = None,
                 timeout: float = 30.0):
        self.url = (url or os.environ.get("ODISSEU_OLLAMA_URL", "")) \
            .rstrip("/")
        self.modelo = modelo or os.environ.get(
            "ODISSEU_OLLAMA_MODELO", "llama3.1")
        self.timeout = timeout
        self._regras = PlanejadorRegras()

    def planejar(self, tarefa: str) -> str | None:
        if not self.url:
            return self._regras.planejar(tarefa)
        catalogo = "\n".join(f"- {nome}: {d['descricao']}"
                             for nome, d in PLAYBOOKS.items())
        prompt = ("Escolha UM playbook para a tarefa. Responda só com o "
                  f"nome exato.\n\nPlaybooks:\n{catalogo}\n\n"
                  f"Tarefa: {tarefa}")
        try:
            req = urllib.request.Request(
                f"{self.url}/api/generate",
                data=json.dumps({"model": self.modelo, "prompt": prompt,
                                 "stream": False}).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                resposta = json.load(resp).get("response", "")
            escolhido = re.sub(r"[^a-z-]", "", _normalizar(resposta))
            if escolhido in PLAYBOOKS:
                return escolhido
        except Exception:
            pass  # LLM indisponível nunca derruba o agente
        return self._regras.planejar(tarefa)


def planejador_padrao() -> Planejador:
    if os.environ.get("ODISSEU_OLLAMA_URL"):
        return PlanejadorOllama()
    return PlanejadorRegras()
