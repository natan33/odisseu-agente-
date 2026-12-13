"""LLM plugável: local (Ollama) ou nuvem por chave de API.

O Natã pode usar o modelo que quiser sem mudar código — só variáveis
de ambiente. **Nenhuma chave fica no código, em log ou em mensagem de
erro**: a chave é lida do ambiente, guardada em atributo privado e
mascarada em ``repr``/exceções.

Provedores (``ODISSEU_LLM_PROVEDOR``; sem ele, detecta pelo que
estiver configurado, nesta ordem — local primeiro, por privacidade):

===========  ====================================  ==================
provedor     configuração                          modelo padrão (*)
===========  ====================================  ==================
``ollama``   ``ODISSEU_OLLAMA_URL`` (local)        ``llama3.1``
``compativel`` ``ODISSEU_LLM_BASE_URL`` +          (sem padrão:
             ``ODISSEU_LLM_API_KEY``               exige o modelo)
``openai``   ``OPENAI_API_KEY``                    ``gpt-4o-mini``
``anthropic`` ``ANTHROPIC_API_KEY``                ``claude-sonnet-4-5``
``gemini``   ``GEMINI_API_KEY`` ou                 ``gemini-2.5-flash``
             ``GOOGLE_API_KEY``
``openrouter`` ``OPENROUTER_API_KEY``              ``openai/gpt-4o-mini``
===========  ====================================  ==================

(*) Modelos padrão são só um ponto de partida razoável e barato;
provedores aposentam/renomeiam modelos, então fixe o seu com
``ODISSEU_LLM_MODELO``. Para o Ollama também vale
``ODISSEU_OLLAMA_MODELO`` (``ODISSEU_LLM_*`` tem precedência sobre
``ODISSEU_OLLAMA_*``). ``ODISSEU_LLM_BASE_URL`` também serve de base
alternativa (proxy) para os provedores nomeados, e
``ODISSEU_LLM_TIMEOUT`` ajusta o timeout em segundos (padrão 60).

``compativel`` é qualquer endpoint no formato OpenAI
``/chat/completions`` (LM Studio, vLLM, Together, Groq etc.). A chave
é opcional nele (servidor local costuma não pedir), mas o modelo é
obrigatório. ``ollama``/``compativel`` só contam como **local** se a
URL for loopback (``localhost``/``127.0.0.1``/``::1``); URL remota
conta como nuvem para todas as travas abaixo. Provedores nomeados de
nuvem contam como nuvem mesmo com base alternativa.

Segurança (travas, não sugestões):

- Classificação ``interno``/``sigiloso`` + provedor de nuvem exige
  ``permitir_nuvem=True`` explícito; sem isso levanta
  :class:`ErroNuvemNaoPermitida` **antes** de qualquer chamada.
- Todo prompt (e prompt de sistema) enviado à nuvem passa por
  ``seguranca.mascarar_texto`` antes — CPF/CNPJ/e-mail/telefone/RG
  não saem da máquina. No local não mascara (não sai da máquina).
- O LLM **só sugere**: :func:`planejar_com_llm` devolve no máximo
  ``{"playbook": ..., "parametros": {...}}`` validado contra o
  catálogo. Ele não executa ferramenta, não aprova ação definitiva
  (protocolar/enviar/excluir continua exigindo aprovação humana no
  agente) e qualquer saída fora do formato vira ``None`` para o
  integrador cair para o planejador por regras.

Uso típico::

    provedor = provedor_do_ambiente()          # None se nada configurado
    plano = planejar_com_llm(tarefa, provedor, PLAYBOOKS)
    if plano is None:                          # cai para as regras
        ...

Transporte HTTP é injetável (``callable(url, headers, body) -> dict``)
para teste offline; o padrão usa ``urllib`` da stdlib — sem
dependência nova.
"""

from __future__ import annotations

import json
import logging
import os
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any

from .seguranca import mascarar_texto

logger = logging.getLogger(__name__)

# Transporte: (url, headers, corpo JSON como dict) -> resposta como dict.
Transporte = Callable[[str, dict, dict], dict]

PROVEDORES = ("ollama", "openai", "anthropic", "gemini", "openrouter",
              "compativel")

MODELOS_PADRAO: dict[str, str | None] = {
    "ollama": "llama3.1",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-sonnet-4-5",
    "gemini": "gemini-2.5-flash",
    "openrouter": "openai/gpt-4o-mini",
    "compativel": None,  # endpoint genérico: modelo é obrigatório
}

BASES_PADRAO: dict[str, str | None] = {
    "ollama": "http://localhost:11434",
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "openrouter": "https://openrouter.ai/api/v1",
    "compativel": None,  # exige ODISSEU_LLM_BASE_URL
}

_ALIASES = {
    "local": "ollama",
    "claude": "anthropic",
    "google": "gemini",
    "generico": "compativel",
    "openai-compativel": "compativel",
    "compativel-openai": "compativel",
    "openai-compatible": "compativel",
}

# Onde cada provedor lê a chave (primeira presente vence).
_CHAVES_ENV: dict[str, tuple[str, ...]] = {
    "ollama": (),
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openrouter": ("OPENROUTER_API_KEY",),
    "compativel": ("ODISSEU_LLM_API_KEY",),
}

# Provedores que não funcionam sem chave (compativel local pode não ter).
_CHAVE_OBRIGATORIA = {"openai", "anthropic", "gemini", "openrouter"}

_CLASSIFICACOES = ("publico", "interno", "sigiloso")
_LOOPBACK = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
_MAX_PARAM_STR = 1000


class ErroLLM(Exception):
    """Falha ao falar com o provedor de LLM (sem chave na mensagem)."""


class ErroConfiguracaoLLM(ErroLLM):
    """Configuração ausente/inválida (provedor, modelo, chave, URL)."""


class ErroNuvemNaoPermitida(ErroLLM):
    """Dado interno/sigiloso para a nuvem sem ``permitir_nuvem=True``."""


class ErroRespostaLLM(ErroLLM):
    """Resposta do provedor vazia, com erro ou fora do formato."""


def _sem_acento(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in decomposto if not unicodedata.combining(c))


def _normalizar_provedor(nome: str) -> str:
    chave = _sem_acento(nome).strip().lower().replace("_", "-")
    chave = _ALIASES.get(chave, chave)
    if chave not in PROVEDORES:
        raise ErroConfiguracaoLLM(
            f"provedor de LLM desconhecido: {nome!r} "
            f"(use um de {', '.join(PROVEDORES)})")
    return chave


def _normalizar_classificacao(classificacao: str) -> str:
    valor = _sem_acento(classificacao).strip().lower()
    if valor not in _CLASSIFICACOES:
        raise ErroConfiguracaoLLM(
            f"classificação inválida: {classificacao!r} "
            f"(use uma de {', '.join(_CLASSIFICACOES)})")
    return valor


def _eh_loopback(url: str) -> bool:
    try:
        host = urllib.parse.urlparse(url).hostname or ""
    except ValueError:
        return False
    return host.lower() in _LOOPBACK


def _mascarar(texto: str) -> str:
    return mascarar_texto(texto)[0]


class ProvedorLLM:
    """Um provedor de LLM configurado; ``gerar`` devolve texto.

    Normalmente criado por :func:`provedor_do_ambiente`, mas pode ser
    instanciado direto (ex.: teste com ``transporte`` fake). A chave
    nunca aparece em ``repr``/``str``/erros/logs.
    """

    def __init__(self, provedor: str, modelo: str | None = None, *,
                 chave: str | None = None, base_url: str | None = None,
                 transporte: Transporte | None = None,
                 permitir_nuvem: bool = False,
                 classificacao: str = "publico",
                 timeout: float = 60.0, max_tokens: int = 1024,
                 temperatura: float = 0.2):
        self.provedor = _normalizar_provedor(provedor)
        self.modelo = (modelo or MODELOS_PADRAO[self.provedor] or "").strip()
        if not self.modelo:
            raise ErroConfiguracaoLLM(
                f"provedor {self.provedor!r} exige modelo "
                "(defina ODISSEU_LLM_MODELO)")
        base = (base_url or BASES_PADRAO[self.provedor] or "").strip()
        if not base:
            raise ErroConfiguracaoLLM(
                f"provedor {self.provedor!r} exige base_url "
                "(defina ODISSEU_LLM_BASE_URL)")
        self.base_url = base.rstrip("/")
        self._chave = (chave or "").strip() or None
        if self.provedor in _CHAVE_OBRIGATORIA and not self._chave:
            envs = " ou ".join(_CHAVES_ENV[self.provedor])
            raise ErroConfiguracaoLLM(
                f"provedor {self.provedor!r} sem chave: defina {envs} "
                "no ambiente (nunca no código)")
        # Nomeado de nuvem é sempre nuvem; ollama/compativel só é
        # local se a URL for loopback — URL remota vira nuvem.
        if self.provedor in ("ollama", "compativel"):
            self.nuvem = not _eh_loopback(self.base_url)
        else:
            self.nuvem = True
        self.classificacao = _normalizar_classificacao(classificacao)
        self.permitir_nuvem = bool(permitir_nuvem)
        self.timeout = float(timeout)
        self.max_tokens = int(max_tokens)
        self.temperatura = float(temperatura)
        self._transporte: Transporte = transporte or self._via_urllib
        self._conferir_nuvem()

    @property
    def local(self) -> bool:
        return not self.nuvem

    def __repr__(self) -> str:
        chave = "'***'" if self._chave else "None"
        return (f"ProvedorLLM(provedor={self.provedor!r}, "
                f"modelo={self.modelo!r}, nuvem={self.nuvem}, "
                f"classificacao={self.classificacao!r}, chave={chave})")

    __str__ = __repr__

    # -- travas ---------------------------------------------------------

    def _conferir_nuvem(self) -> None:
        if (self.nuvem and self.classificacao in ("interno", "sigiloso")
                and not self.permitir_nuvem):
            raise ErroNuvemNaoPermitida(
                f"dado {self.classificacao} não vai para provedor de "
                f"nuvem ({self.provedor}) sem permitir_nuvem=True "
                "explícito; use um modelo local (ollama) ou autorize")

    def _sanitizar(self, texto: str) -> str:
        """Tira chave e dado pessoal de qualquer texto de erro/log."""
        limpo = str(texto or "")
        if self._chave:
            limpo = limpo.replace(self._chave, "***")
        limpo = _mascarar(limpo)
        return limpo[:300]

    # -- chamada --------------------------------------------------------

    def gerar(self, prompt: str, sistema: str | None = None) -> str:
        """Gera texto a partir do prompt (mascarado se for nuvem)."""
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt vazio")
        self._conferir_nuvem()  # atributo pode ter sido alterado
        if self.nuvem:
            prompt = _mascarar(prompt)
            sistema = _mascarar(sistema) if sistema else sistema
        url, headers, corpo = self._montar_requisicao(prompt, sistema)
        logger.debug("LLM %s/%s nuvem=%s classificacao=%s",
                     self.provedor, self.modelo, self.nuvem,
                     self.classificacao)
        try:
            resposta = self._transporte(url, headers, corpo)
        except ErroLLM as exc:
            if self._chave and self._chave in str(exc):
                raise ErroLLM(self._sanitizar(str(exc))) from None
            raise
        except Exception as exc:  # transporte pode ecoar a chave
            detalhe = self._sanitizar(str(exc)) or type(exc).__name__
            raise ErroLLM(f"falha ao chamar provedor {self.provedor}: "
                          f"{detalhe}") from None
        if not isinstance(resposta, dict):
            raise ErroRespostaLLM(
                f"provedor {self.provedor} respondeu fora do formato "
                "(esperado objeto JSON)")
        erro = resposta.get("error")
        if erro:
            mensagem = erro.get("message") if isinstance(erro, dict) \
                else str(erro)
            raise ErroRespostaLLM(
                f"provedor {self.provedor} retornou erro: "
                f"{self._sanitizar(str(mensagem or 'sem detalhe'))}")
        texto = self._extrair_texto(resposta)
        if not texto.strip():
            raise ErroRespostaLLM(
                f"provedor {self.provedor} respondeu texto vazio")
        return texto.strip()

    def _montar_requisicao(self, prompt: str,
                           sistema: str | None) -> tuple[str, dict, dict]:
        headers = {"Content-Type": "application/json",
                   "Accept": "application/json"}
        mensagens = ([{"role": "system", "content": sistema}]
                     if sistema else []) + \
            [{"role": "user", "content": prompt}]

        if self.provedor in ("openai", "openrouter", "compativel"):
            if self._chave:
                headers["Authorization"] = f"Bearer {self._chave}"
            if self.provedor == "openrouter":
                headers["X-Title"] = "odisseu-agente"
            corpo: dict[str, Any] = {"model": self.modelo,
                                     "messages": mensagens,
                                     "temperature": self.temperatura}
            # OpenAI atual usa max_completion_tokens; os demais
            # (OpenRouter e compatíveis) usam max_tokens.
            if self.provedor == "openai":
                corpo["max_completion_tokens"] = self.max_tokens
            else:
                corpo["max_tokens"] = self.max_tokens
            url = self.base_url if self.base_url.endswith(
                "/chat/completions") else \
                f"{self.base_url}/chat/completions"
            return url, headers, corpo

        if self.provedor == "anthropic":
            headers["x-api-key"] = self._chave or ""
            headers["anthropic-version"] = "2023-06-01"
            corpo = {"model": self.modelo, "max_tokens": self.max_tokens,
                     "temperature": self.temperatura,
                     "messages": [{"role": "user", "content": prompt}]}
            if sistema:
                corpo["system"] = sistema
            if self.base_url.endswith("/v1/messages"):
                url = self.base_url
            elif self.base_url.endswith("/v1"):
                url = f"{self.base_url}/messages"
            else:
                url = f"{self.base_url}/v1/messages"
            return url, headers, corpo

        if self.provedor == "gemini":
            # Chave no header, nunca na URL (URL vaza em log/proxy).
            headers["x-goog-api-key"] = self._chave or ""
            modelo = self.modelo.removeprefix("models/")
            modelo = urllib.parse.quote(modelo, safe="-._~")
            corpo = {
                "contents": [{"role": "user",
                              "parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": self.temperatura,
                    "maxOutputTokens": self.max_tokens},
            }
            if sistema:
                corpo["systemInstruction"] = {"parts": [{"text": sistema}]}
            return (f"{self.base_url}/models/{modelo}:generateContent",
                    headers, corpo)

        # ollama (local ou remoto): /api/chat, sem chave.
        corpo = {"model": self.modelo, "messages": mensagens,
                 "stream": False,
                 "options": {"temperature": self.temperatura}}
        url = self.base_url if self.base_url.endswith("/api/chat") else \
            f"{self.base_url}/api/chat"
        return url, headers, corpo

    def _extrair_texto(self, resposta: dict) -> str:
        try:
            if self.provedor in ("openai", "openrouter", "compativel"):
                conteudo = resposta["choices"][0]["message"]["content"]
                if isinstance(conteudo, list):  # partes {type, text}
                    return "".join(p.get("text", "") for p in conteudo
                                   if isinstance(p, dict))
                return str(conteudo or "")
            if self.provedor == "anthropic":
                return "".join(
                    bloco.get("text", "") for bloco in resposta["content"]
                    if isinstance(bloco, dict)
                    and bloco.get("type") == "text")
            if self.provedor == "gemini":
                bloqueio = (resposta.get("promptFeedback") or {}) \
                    .get("blockReason")
                if bloqueio:
                    raise ErroRespostaLLM(
                        "gemini bloqueou o prompt "
                        f"({self._sanitizar(str(bloqueio))})")
                partes = resposta["candidates"][0]["content"]["parts"]
                return "".join(p.get("text", "") for p in partes
                               if isinstance(p, dict))
            # ollama: /api/chat -> message.content (/api/generate: response)
            mensagem = resposta.get("message") or {}
            return str(mensagem.get("content")
                       or resposta.get("response") or "")
        except ErroLLM:
            raise
        except (KeyError, IndexError, TypeError, AttributeError):
            raise ErroRespostaLLM(
                f"resposta do provedor {self.provedor} fora do formato "
                "esperado") from None

    def _via_urllib(self, url: str, headers: dict, corpo: dict) -> dict:
        requisicao = urllib.request.Request(
            url, data=json.dumps(corpo).encode("utf-8"),
            headers=headers, method="POST")
        try:
            with urllib.request.urlopen(requisicao,
                                        timeout=self.timeout) as resp:
                dados = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detalhe = ""
            try:
                bruto = exc.read().decode("utf-8", "replace")
                erro = json.loads(bruto).get("error")
                detalhe = erro.get("message") if isinstance(erro, dict) \
                    else str(erro or bruto)
            except Exception:
                detalhe = ""
            raise ErroLLM(
                f"provedor {self.provedor} respondeu HTTP {exc.code}: "
                f"{self._sanitizar(detalhe) or 'sem detalhe'}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ErroLLM(
                f"não consegui falar com o provedor {self.provedor}: "
                f"{self._sanitizar(str(exc))}") from None
        except (ValueError, UnicodeDecodeError):
            raise ErroRespostaLLM(
                f"provedor {self.provedor} respondeu JSON inválido"
            ) from None
        if not isinstance(dados, dict):
            raise ErroRespostaLLM(
                f"provedor {self.provedor} respondeu fora do formato")
        return dados


def provedor_do_ambiente(env: Mapping[str, str] | None = None, *,
                         transporte: Transporte | None = None,
                         permitir_nuvem: bool = False,
                         classificacao: str = "publico",
                         timeout: float | None = None,
                         max_tokens: int = 1024,
                         temperatura: float = 0.2) -> ProvedorLLM | None:
    """Monta o provedor a partir do ambiente (``env`` injetável).

    - Nada configurado -> ``None`` (integrador usa regras/offline).
    - Configuração parcial/inválida (provedor explícito sem chave,
      ``compativel`` sem modelo etc.) -> :class:`ErroConfiguracaoLLM`.
    - Nuvem + ``interno``/``sigiloso`` sem ``permitir_nuvem=True``
      -> :class:`ErroNuvemNaoPermitida`, mesmo na detecção automática.
    """
    ambiente: Mapping[str, str] = os.environ if env is None else env

    def pegar(nome: str) -> str | None:
        valor = (ambiente.get(nome) or "").strip()
        return valor or None

    bruto = pegar("ODISSEU_LLM_PROVEDOR")
    if bruto:
        provedor = _normalizar_provedor(bruto)
    elif pegar("ODISSEU_OLLAMA_URL"):
        provedor = "ollama"
    elif pegar("ODISSEU_LLM_BASE_URL"):
        provedor = "compativel"
    elif pegar("OPENAI_API_KEY"):
        provedor = "openai"
    elif pegar("ANTHROPIC_API_KEY"):
        provedor = "anthropic"
    elif pegar("GEMINI_API_KEY") or pegar("GOOGLE_API_KEY"):
        provedor = "gemini"
    elif pegar("OPENROUTER_API_KEY"):
        provedor = "openrouter"
    else:
        return None

    modelo = pegar("ODISSEU_LLM_MODELO")
    if provedor == "ollama":
        modelo = modelo or pegar("ODISSEU_OLLAMA_MODELO")
        base_url = pegar("ODISSEU_LLM_BASE_URL") \
            or pegar("ODISSEU_OLLAMA_URL")
    else:
        base_url = pegar("ODISSEU_LLM_BASE_URL")
    chave = next((pegar(nome) for nome in _CHAVES_ENV[provedor]
                  if pegar(nome)), None)

    if timeout is None:
        bruto_timeout = pegar("ODISSEU_LLM_TIMEOUT")
        if bruto_timeout:
            try:
                timeout = float(bruto_timeout)
            except ValueError:
                raise ErroConfiguracaoLLM(
                    "ODISSEU_LLM_TIMEOUT inválido: "
                    f"{bruto_timeout!r} (esperado número de segundos)"
                ) from None
            if timeout <= 0:
                raise ErroConfiguracaoLLM(
                    "ODISSEU_LLM_TIMEOUT deve ser positivo")
        else:
            timeout = 60.0

    return ProvedorLLM(provedor, modelo, chave=chave, base_url=base_url,
                       transporte=transporte,
                       permitir_nuvem=permitir_nuvem,
                       classificacao=classificacao, timeout=timeout,
                       max_tokens=max_tokens, temperatura=temperatura)


# -- planejamento validado ------------------------------------------------

def _catalogo(playbooks: Any) -> dict[str, dict]:
    """Normaliza o catálogo: nome -> {descricao, parametros{chave: tipo}}.

    Aceita o ``PLAYBOOKS`` do projeto (dict com ``descricao`` e
    ``parametros_padrao`` — as chaves/tipos do padrão viram o schema),
    um dict ``nome -> {"descricao": ..., "parametros": {...}}`` ou uma
    lista de nomes (sem parâmetros aceitos).
    """
    catalogo: dict[str, dict] = {}
    if isinstance(playbooks, Mapping):
        itens = playbooks.items()
    elif isinstance(playbooks, (list, tuple, set)):
        itens = [(nome, {}) for nome in playbooks]
    else:
        raise TypeError("playbooks deve ser dict ou lista de nomes")
    for nome, dados in itens:
        if not isinstance(nome, str) or not nome:
            continue
        dados = dados if isinstance(dados, Mapping) else {}
        padrao = dados.get("parametros_padrao")
        if not isinstance(padrao, Mapping):
            padrao = dados.get("parametros")
        parametros: dict[str, type | None] = {}
        if isinstance(padrao, Mapping):
            for chave, valor in padrao.items():
                if isinstance(valor, type):
                    parametros[str(chave)] = valor
                elif valor is None or isinstance(
                        valor, (str, int, float, bool, list, dict)):
                    parametros[str(chave)] = type(valor)
                else:
                    parametros[str(chave)] = None
        catalogo[nome] = {"descricao": str(dados.get("descricao") or ""),
                          "parametros": parametros}
    if not catalogo:
        raise ValueError("catálogo de playbooks vazio")
    return catalogo


def _tipo_ok(valor: Any, esperado: type | None) -> bool:
    # Só primitivos: o LLM nunca define lista/dict (usa o padrão).
    if not (valor is None or isinstance(valor, (str, int, float, bool))):
        return False
    if isinstance(valor, str) and len(valor) > _MAX_PARAM_STR:
        return False
    if esperado is None:
        return True
    if esperado is bool:
        return isinstance(valor, bool)
    if esperado is int:
        return isinstance(valor, int) and not isinstance(valor, bool)
    if esperado is float:
        return isinstance(valor, (int, float)) \
            and not isinstance(valor, bool)
    if esperado is type(None):
        return valor is None
    if esperado in (list, dict):
        return False  # estrutura vem do padrão, nunca do LLM
    return isinstance(valor, esperado)


def _extrair_json(texto: str) -> Any:
    limpo = (texto or "").strip()
    if limpo.startswith("```"):
        limpo = limpo.strip("`").strip()
        if limpo.lower().startswith("json"):
            limpo = limpo[4:].strip()
    try:
        return json.loads(limpo)
    except ValueError:
        inicio, fim = limpo.find("{"), limpo.rfind("}")
        if 0 <= inicio < fim:
            try:
                return json.loads(limpo[inicio:fim + 1])
            except ValueError:
                return None
        return None


def planejar_com_llm(tarefa: str, provedor: Any,
                     playbooks: Any) -> dict | None:
    """Pede ao LLM um playbook + parâmetros, validando a saída.

    Devolve ``{"playbook": nome, "parametros": {...}}`` ou ``None``
    quando não há provedor ou a saída é inválida/fora do catálogo
    (JSON quebrado, playbook inventado, chave extra como
    ``ferramenta``/``acao``/``aprovado``, parâmetro desconhecido ou
    não primitivo) — ``None`` é o sinal para cair nas regras.
    Erros do provedor (:class:`ErroLLM`, incl. recusa de nuvem)
    propagam: falha de configuração não pode ser silenciosa.

    O LLM só escolhe; executar e aprovar ação definitiva continua
    sendo do agente + humano.
    """
    if provedor is None:
        return None
    catalogo = _catalogo(playbooks)
    linhas = []
    for nome, dados in catalogo.items():
        aceitos = [f"{chave} ({tipo.__name__})"
                   for chave, tipo in dados["parametros"].items()
                   if tipo in (str, int, float, bool)]
        detalhe = ("parâmetros aceitos: " + ", ".join(aceitos)) \
            if aceitos else "sem parâmetros"
        linhas.append(f"- {nome}: {dados['descricao']} [{detalhe}]")
    sistema = (
        "Você é o planejador de um agente jurídico. Escolha UM "
        "playbook do catálogo para a tarefa e responda SOMENTE com "
        'JSON válido no formato {"playbook": "<nome>", '
        '"parametros": {...}}. Use só parâmetros aceitos do playbook '
        "escolhido, com valores primitivos (texto/número/booleano); "
        "na dúvida, parametros vazio. Você NÃO executa ferramentas, "
        "NÃO aprova ações definitivas (protocolar, enviar, excluir) "
        "e NÃO inventa playbook, ferramenta ou parâmetro — aprovação "
        "é sempre humana. Se nenhum playbook servir, responda "
        '{"playbook": null, "parametros": {}}.\n\nCatálogo:\n'
        + "\n".join(linhas))
    texto = provedor.gerar(f"Tarefa: {tarefa}", sistema=sistema)

    dados = _extrair_json(texto)
    if not isinstance(dados, dict):
        return None
    if not set(dados) <= {"playbook", "parametros"}:
        return None  # ferramenta/acao/aprovado/...: fora do contrato
    nome = dados.get("playbook")
    if not isinstance(nome, str) or nome not in catalogo:
        return None
    parametros = dados.get("parametros", {})
    if not isinstance(parametros, dict):
        return None
    schema = catalogo[nome]["parametros"]
    for chave, valor in parametros.items():
        if chave not in schema or not _tipo_ok(valor, schema[chave]):
            return None
    return {"playbook": nome, "parametros": dict(parametros)}


def resumir_com_llm(texto: str, provedor: Any) -> str:
    """Resume texto com o LLM (mascarado antes, se for nuvem).

    Sem provedor levanta :class:`ErroConfiguracaoLLM` — aqui não há
    fallback determinístico, então falhar alto é melhor que fingir.
    """
    if provedor is None:
        raise ErroConfiguracaoLLM(
            "nenhum provedor de LLM configurado para resumir "
            "(configure ODISSEU_LLM_PROVEDOR/chave ou Ollama local)")
    if not isinstance(texto, str) or not texto.strip():
        raise ValueError("texto vazio")
    sistema = ("Resuma o texto em português, de forma fiel e curta, "
               "destacando prazos, decisões e próximos passos. Não "
               "invente datas, valores nem fatos que não estejam no "
               "texto.")
    return provedor.gerar(texto, sistema=sistema)


__all__ = [
    "BASES_PADRAO", "MODELOS_PADRAO", "PROVEDORES", "ErroConfiguracaoLLM",
    "ErroLLM", "ErroNuvemNaoPermitida", "ErroRespostaLLM", "ProvedorLLM",
    "Transporte", "planejar_com_llm", "provedor_do_ambiente",
    "resumir_com_llm",
]
