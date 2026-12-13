"""Núcleo do agente: planejar → executar → observar, com travas.

Guardrails implementados aqui (não só documentados):

- **Limite de passos** e **timeout** por tarefa.
- **Allowlist** de ferramentas por playbook: passo fora da lista é
  recusado antes de executar.
- **Aprovação humana**: passo de risco ``definitiva`` pausa a tarefa
  como ``aguardando_aprovacao``; só retoma com ``aprovar`` explícito.
  ``rejeitar`` encerra sem executar o passo (sem efeito).
- **Retry com backoff** em falha de ferramenta (tentativas limitadas).
- **Idempotência**: mesma tarefa (playbook + parâmetros) não duplica —
  reexecutar devolve a tarefa existente.
- **Estado persistente** em SQLite e **log estruturado** de cada passo
  com entrada/saída mascaradas (ver ``seguranca.py``).
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .ferramentas import Ferramenta, registro_padrao
from .seguranca import mascarar, resumir

STATUS = ("pendente", "executando", "aguardando_aprovacao",
          "concluida", "rejeitada", "falhou")


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat()


class Agente:
    def __init__(self, db: str | Path = "odisseu-agente.db",
                 pasta_trabalho: str | Path = "trabalho-agente",
                 ferramentas: dict[str, Ferramenta] | None = None,
                 max_passos: int = 20, timeout_s: float = 120.0,
                 tentativas: int = 3, backoff_s: float = 0.5,
                 dormir: Callable[[float], None] = time.sleep):
        self.db_path = Path(db)
        self.pasta_trabalho = Path(pasta_trabalho)
        self.pasta_trabalho.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.pasta_trabalho, 0o700)
        except OSError:
            pass
        self._fernet = self._carregar_cripto()
        if ferramentas is None:
            from .esteira import registro_esteira
            ferramentas = registro_esteira()
        self.ferramentas = ferramentas
        self.max_passos = max_passos
        self.timeout_s = timeout_s
        self.tentativas = tentativas
        self.backoff_s = backoff_s
        self._dormir = dormir
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._criar_tabelas()
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    @staticmethod
    def _carregar_cripto():
        """Criptografia opcional em repouso (extra [cripto]).

        Com ODISSEU_AGENTE_CHAVE_CRIPTO definida (chave Fernet), os
        parâmetros e resultados das tarefas são gravados cifrados no
        SQLite. Sem a variável, comportamento normal. Chave definida
        sem a biblioteca instalada é erro claro — nunca grava em claro
        fingindo que cifrou.
        """
        chave = os.environ.get("ODISSEU_AGENTE_CHAVE_CRIPTO", "")
        if not chave:
            return None
        try:
            from cryptography.fernet import Fernet
        except ImportError as exc:
            raise RuntimeError(
                "ODISSEU_AGENTE_CHAVE_CRIPTO definida, mas o extra "
                "[cripto] não está instalado: pip install "
                "'odisseu-agente[cripto]'") from exc
        return Fernet(chave.encode())

    def _cifrar(self, texto: str) -> str:
        if self._fernet is None:
            return texto
        return "fernet:" + self._fernet.encrypt(
            texto.encode()).decode()

    def _decifrar(self, texto: str | None) -> str | None:
        if texto and texto.startswith("fernet:"):
            if self._fernet is None:
                raise RuntimeError(
                    "banco cifrado: defina ODISSEU_AGENTE_CHAVE_CRIPTO")
            return self._fernet.decrypt(
                texto[7:].encode()).decode()
        return texto

    # -- persistência ----------------------------------------------------
    def _criar_tabelas(self) -> None:
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS tarefas (
                id TEXT PRIMARY KEY,
                chave_idempotencia TEXT UNIQUE,
                playbook TEXT, descricao TEXT, parametros TEXT,
                plano TEXT, allowlist TEXT, status TEXT,
                passo_atual INTEGER DEFAULT 0,
                resultado TEXT, criado_em TEXT, atualizado_em TEXT);
            CREATE TABLE IF NOT EXISTS auditoria (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tarefa_id TEXT, evento TEXT, detalhe TEXT,
                hash_anterior TEXT, hash TEXT, criado_em TEXT);
            CREATE TABLE IF NOT EXISTS passos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tarefa_id TEXT, ordem INTEGER, ferramenta TEXT,
                risco TEXT, entrada TEXT, saida TEXT, status TEXT,
                tentativas INTEGER, duracao_ms REAL, registrado_em TEXT);
        """)
        colunas = {l[1] for l in self._conn.execute(
            "PRAGMA table_info(tarefas)")}
        for coluna, tipo in (("prioridade", "INTEGER DEFAULT 0"),
                             ("prazo", "TEXT"),
                             ("aprovador", "TEXT")):
            if coluna not in colunas:
                self._conn.execute(
                    f"ALTER TABLE tarefas ADD COLUMN {coluna} {tipo}")
        self._conn.commit()

    def _auditar(self, tarefa_id: str, evento: str,
                 detalhe: Any = None) -> str:
        """Trilha de auditoria com hash encadeado (tamper-evident)."""
        anterior = self._conn.execute(
            "SELECT hash FROM auditoria ORDER BY id DESC LIMIT 1"
        ).fetchone()
        hash_anterior = anterior[0] if anterior else "0" * 64
        criado = _agora()
        detalhe_txt = resumir(detalhe, limite=500)
        digest = hashlib.sha256(
            f"{hash_anterior}|{tarefa_id}|{evento}|{detalhe_txt}|"
            f"{criado}".encode()).hexdigest()
        self._conn.execute(
            "INSERT INTO auditoria (tarefa_id, evento, detalhe, "
            "hash_anterior, hash, criado_em) VALUES (?,?,?,?,?,?)",
            (tarefa_id, evento, detalhe_txt, hash_anterior, digest,
             criado))
        self._conn.commit()
        return digest

    def auditoria(self, tarefa_id: str | None = None) -> list[dict]:
        sql = "SELECT * FROM auditoria"
        args: tuple = ()
        if tarefa_id:
            sql += " WHERE tarefa_id=?"
            args = (tarefa_id,)
        return [dict(l) for l in self._conn.execute(
            sql + " ORDER BY id", args)]

    def verificar_auditoria(self) -> dict:
        anterior = "0" * 64
        eventos = self.auditoria()
        for ev in eventos:
            esperado = hashlib.sha256(
                f"{anterior}|{ev['tarefa_id']}|{ev['evento']}|"
                f"{ev['detalhe']}|{ev['criado_em']}".encode()).hexdigest()
            if ev["hash_anterior"] != anterior or \
                    ev["hash"] != esperado:
                return {"ok": False, "eventos": len(eventos),
                        "quebrou_em": ev["id"]}
            anterior = ev["hash"]
        return {"ok": True, "eventos": len(eventos)}

    def _salvar(self, tarefa: dict) -> None:
        tarefa["atualizado_em"] = _agora()
        self._conn.execute(
            """INSERT INTO tarefas (id, chave_idempotencia, playbook,
                   descricao, parametros, plano, allowlist, status,
                   passo_atual, resultado, criado_em, atualizado_em)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET status=excluded.status,
                   passo_atual=excluded.passo_atual,
                   resultado=excluded.resultado,
                   atualizado_em=excluded.atualizado_em""",
            (tarefa["id"], tarefa["chave_idempotencia"], tarefa["playbook"],
             tarefa["descricao"], self._cifrar(json.dumps(
                 tarefa["parametros"], ensure_ascii=False)),
             json.dumps(tarefa["plano"], ensure_ascii=False),
             json.dumps(tarefa["allowlist"]),
             tarefa["status"], tarefa["passo_atual"],
             self._cifrar(json.dumps(tarefa.get("resultado"),
                                     ensure_ascii=False)),
             tarefa["criado_em"], tarefa["atualizado_em"]))
        self._conn.execute(
            "UPDATE tarefas SET prioridade=?, prazo=?, aprovador=? "
            "WHERE id=?",
            (tarefa.get("prioridade", 0), tarefa.get("prazo"),
             tarefa.get("aprovador"), tarefa["id"]))
        self._conn.commit()

    def _registrar_passo(self, tarefa_id: str, ordem: int, ferramenta: str,
                         risco: str, entrada: Any, saida: Any,
                         status: str, tentativas: int,
                         duracao_ms: float) -> None:
        self._conn.execute(
            """INSERT INTO passos (tarefa_id, ordem, ferramenta, risco,
                   entrada, saida, status, tentativas, duracao_ms,
                   registrado_em) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (tarefa_id, ordem, ferramenta, risco, resumir(entrada),
             resumir(saida), status, tentativas, duracao_ms, _agora()))
        self._conn.commit()

    # -- consulta ----------------------------------------------------------
    def obter(self, tarefa_id: str) -> dict | None:
        linha = self._conn.execute(
            "SELECT * FROM tarefas WHERE id=?", (tarefa_id,)).fetchone()
        if linha is None:
            return None
        tarefa = dict(linha)
        for campo in ("parametros", "plano", "allowlist", "resultado"):
            bruto = tarefa[campo]
            if campo in ("parametros", "resultado"):
                bruto = self._decifrar(bruto)
            tarefa[campo] = json.loads(bruto) if bruto else None
        tarefa["passos"] = [dict(p) for p in self._conn.execute(
            "SELECT * FROM passos WHERE tarefa_id=? ORDER BY ordem, id",
            (tarefa_id,))]
        return mascarar(tarefa)

    def listar(self) -> list[dict]:
        return [mascarar(dict(l)) for l in self._conn.execute(
            "SELECT id, playbook, descricao, status, passo_atual, "
            "prioridade, prazo, aprovador, criado_em, atualizado_em "
            "FROM tarefas ORDER BY criado_em")]

    # -- execução ------------------------------------------------------------
    def executar(self, playbook: str, descricao: str, plano: list[dict],
                 parametros: dict | None = None,
                 allowlist: list[str] | None = None,
                 aprovador: Callable[[dict], bool] | None = None,
                 prioridade: int = 0,
                 prazo: str | None = None) -> dict:
        """Cria (ou reaproveita, por idempotência) e executa a tarefa.

        ``aprovador`` opcional: função que recebe o passo definitivo e
        devolve True/False (modo interativo). Sem ele, a tarefa pausa
        como ``aguardando_aprovacao``.
        """
        parametros = parametros or {}
        chave = hashlib.sha256(json.dumps(
            {"playbook": playbook, "parametros": parametros},
            ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        existente = self._conn.execute(
            "SELECT id FROM tarefas WHERE chave_idempotencia=?",
            (chave,)).fetchone()
        if existente:
            tarefa = self.obter(existente["id"])
            tarefa["idempotente"] = True
            return tarefa
        tarefa = {
            "id": uuid.uuid4().hex[:12], "chave_idempotencia": chave,
            "playbook": playbook, "descricao": descricao,
            "parametros": parametros, "plano": plano,
            "allowlist": allowlist or sorted({p["ferramenta"]
                                              for p in plano}),
            "status": "pendente", "passo_atual": 0, "resultado": None,
            "prioridade": prioridade, "prazo": prazo, "aprovador": None,
            "criado_em": _agora(), "atualizado_em": _agora(),
        }
        self._salvar(tarefa)
        self._auditar(tarefa["id"], "tarefa_criada",
                      {"playbook": playbook})
        return self._rodar(tarefa, aprovador)

    def enfileirar(self, playbook: str, descricao: str,
                   plano: list[dict], parametros: dict | None = None,
                   allowlist: list[str] | None = None,
                   prioridade: int = 0,
                   prazo: str | None = None) -> dict:
        """Coloca na fila persistente sem executar (status pendente)."""
        parametros = parametros or {}
        chave = hashlib.sha256(json.dumps(
            {"playbook": playbook, "parametros": parametros},
            ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        existente = self._conn.execute(
            "SELECT id FROM tarefas WHERE chave_idempotencia=?",
            (chave,)).fetchone()
        if existente:
            tarefa = self.obter(existente["id"])
            tarefa["idempotente"] = True
            return tarefa
        tarefa = {
            "id": uuid.uuid4().hex[:12], "chave_idempotencia": chave,
            "playbook": playbook, "descricao": descricao,
            "parametros": parametros, "plano": plano,
            "allowlist": allowlist or sorted({p["ferramenta"]
                                              for p in plano}),
            "status": "pendente", "passo_atual": 0, "resultado": None,
            "prioridade": prioridade, "prazo": prazo, "aprovador": None,
            "criado_em": _agora(), "atualizado_em": _agora(),
        }
        self._salvar(tarefa)
        self._auditar(tarefa["id"], "tarefa_enfileirada",
                      {"playbook": playbook, "prioridade": prioridade,
                       "prazo": prazo})
        return self.obter(tarefa["id"])

    def fila(self) -> list[dict]:
        """Pendentes ordenadas por prazo (antes) e prioridade (maior)."""
        return [mascarar(dict(l)) for l in self._conn.execute(
            "SELECT id, playbook, descricao, status, prioridade, prazo, "
            "criado_em FROM tarefas WHERE status='pendente' "
            "ORDER BY (prazo IS NULL), prazo, prioridade DESC, "
            "criado_em")]

    def processar_fila(self, limite: int = 10) -> list[dict]:
        """Executa pendentes na ordem da fila; pausa em aprovação."""
        resultados = []
        for item in self.fila()[:limite]:
            tarefa = self.obter(item["id"])
            # obter() mascara: parâmetros reais vêm do banco decifrado
            linha = self._conn.execute(
                "SELECT parametros, plano, allowlist FROM tarefas "
                "WHERE id=?", (item["id"],)).fetchone()
            tarefa["parametros"] = json.loads(
                self._decifrar(linha["parametros"]) or "{}")
            tarefa["plano"] = json.loads(linha["plano"])
            tarefa["allowlist"] = json.loads(linha["allowlist"])
            resultados.append(self._rodar(tarefa, None))
        return resultados

    def resumo_status(self) -> dict:
        contagem = {status: 0 for status in STATUS}
        for linha in self._conn.execute(
                "SELECT status, COUNT(*) FROM tarefas GROUP BY status"):
            contagem[linha[0]] = linha[1]
        aguardando = [t["id"] for t in self.listar()
                      if t["status"] == "aguardando_aprovacao"]
        return {"por_status": contagem,
                "aguardando_aprovacao": aguardando,
                "alertas": [f"tarefa {i} aguardando aprovação humana"
                            for i in aguardando]}

    def aprovar(self, tarefa_id: str, aprovador: str = "") -> dict:
        tarefa = self._exigir(tarefa_id, "aguardando_aprovacao")
        tarefa["aprovador"] = aprovador or None
        self._salvar(tarefa)
        self._auditar(tarefa_id, "aprovada",
                      {"aprovador": aprovador or "não identificado"})
        return self._rodar(tarefa, aprovador=lambda passo: True,
                           aprovado_previamente=True)

    def rejeitar(self, tarefa_id: str, motivo: str = "",
                 aprovador: str = "") -> dict:
        tarefa = self._exigir(tarefa_id, "aguardando_aprovacao")
        passo = tarefa["plano"][tarefa["passo_atual"]]
        self._registrar_passo(tarefa_id, tarefa["passo_atual"],
                              passo["ferramenta"], "definitiva",
                              passo.get("argumentos", {}),
                              {"rejeitado": True, "motivo": motivo},
                              "rejeitado", 0, 0.0)
        tarefa["aprovador"] = aprovador or tarefa.get("aprovador")
        self._auditar(tarefa_id, "rejeitada",
                      {"aprovador": aprovador or "não identificado",
                       "motivo": motivo})
        tarefa["status"] = "rejeitada"
        tarefa["resultado"] = {"motivo": motivo or "rejeitado pelo "
                               "humano; nenhum efeito executado"}
        self._salvar(tarefa)
        return self.obter(tarefa_id)

    def _exigir(self, tarefa_id: str, status: str) -> dict:
        tarefa = self.obter(tarefa_id)
        if tarefa is None:
            raise ValueError(f"tarefa não encontrada: {tarefa_id}")
        if tarefa["status"] != status:
            raise ValueError(f"tarefa {tarefa_id} está "
                             f"{tarefa['status']!r}, esperado {status!r}")
        return tarefa

    def _rodar(self, tarefa: dict,
               aprovador: Callable[[dict], bool] | None,
               aprovado_previamente: bool = False) -> dict:
        inicio = time.monotonic()
        tarefa["status"] = "executando"
        self._salvar(tarefa)
        saidas: list[Any] = []
        plano = tarefa["plano"]
        if len(plano) > self.max_passos:
            return self._falhar(tarefa, f"plano com {len(plano)} passos "
                                f"excede o limite de {self.max_passos}")
        while tarefa["passo_atual"] < len(plano):
            if time.monotonic() - inicio > self.timeout_s:
                return self._falhar(tarefa, "timeout da tarefa excedido")
            ordem = tarefa["passo_atual"]
            passo = plano[ordem]
            nome = passo["ferramenta"]
            argumentos = self._resolver(passo.get("argumentos", {}),
                                        tarefa, saidas)
            ferramenta = self.ferramentas.get(nome)
            if ferramenta is None or nome not in tarefa["allowlist"]:
                self._registrar_passo(tarefa["id"], ordem, nome, "?",
                                      argumentos,
                                      {"erro": "ferramenta fora da "
                                               "allowlist"}, "recusado",
                                      0, 0.0)
                return self._falhar(tarefa, f"ferramenta {nome!r} fora "
                                    "da allowlist do playbook")
            if ferramenta.risco == "definitiva" and \
                    not aprovado_previamente:
                decisao = aprovador(passo) if aprovador else None
                if decisao is None:
                    tarefa["status"] = "aguardando_aprovacao"
                    tarefa["resultado"] = {
                        "aguardando": {"passo": ordem, "ferramenta": nome,
                                       "argumentos": mascarar(argumentos),
                                       "risco": "definitiva"}}
                    self._salvar(tarefa)
                    self._auditar(tarefa["id"], "aguardando_aprovacao",
                                  {"ferramenta": nome})
                    return self.obter(tarefa["id"])
                if not decisao:
                    tarefa["status"] = "aguardando_aprovacao"
                    self._salvar(tarefa)
                    return self.rejeitar(tarefa["id"],
                                         "rejeitado na aprovação")
            aprovado_previamente = False
            saida, erro, tentativas, duracao = self._chamar(
                ferramenta, argumentos)
            self._registrar_passo(tarefa["id"], ordem, nome,
                                  ferramenta.risco, argumentos,
                                  saida if erro is None else {"erro": erro},
                                  "ok" if erro is None else "erro",
                                  tentativas, duracao)
            if erro is not None:
                return self._falhar(tarefa, f"passo {ordem} "
                                    f"({nome}) falhou: {erro}")
            saidas.append(saida)
            tarefa["passo_atual"] += 1
            self._salvar(tarefa)
        self._auditar(tarefa["id"], "concluida",
                      {"passos": len(plano)})
        tarefa["status"] = "concluida"
        tarefa["resultado"] = {"passos_executados": len(plano),
                               "ultima_saida": mascarar(saidas[-1])
                               if saidas else None}
        self._salvar(tarefa)
        return self.obter(tarefa["id"])

    def _chamar(self, ferramenta: Ferramenta,
                argumentos: dict) -> tuple[Any, str | None, int, float]:
        inicio = time.monotonic()
        erro = None
        for tentativa in range(1, self.tentativas + 1):
            try:
                saida = ferramenta.funcao(**argumentos)
                return saida, None, tentativa, \
                    (time.monotonic() - inicio) * 1000
            except Exception as exc:  # falha de ferramenta: retry
                erro = f"{type(exc).__name__}: {exc}"
                if tentativa < self.tentativas:
                    self._dormir(self.backoff_s * (2 ** (tentativa - 1)))
        return None, erro, self.tentativas, \
            (time.monotonic() - inicio) * 1000

    def _resolver(self, argumentos: Any, tarefa: dict,
                  saidas: list) -> Any:
        """Resolve placeholders: {param:x}, {trabalho}, {saida:N.campo}."""
        if isinstance(argumentos, dict):
            return {k: self._resolver(v, tarefa, saidas)
                    for k, v in argumentos.items()}
        if isinstance(argumentos, list):
            return [self._resolver(v, tarefa, saidas) for v in argumentos]
        if isinstance(argumentos, str):
            if argumentos == "{trabalho}":
                return str(self.pasta_trabalho / tarefa["id"])
            if argumentos.startswith("{param:") and \
                    argumentos.endswith("}"):
                return tarefa["parametros"].get(argumentos[7:-1])
            if argumentos.startswith("{saida:") and \
                    argumentos.endswith("}"):
                ref = argumentos[7:-1]
                indice, _, campo = ref.partition(".")
                # saídas de passos anteriores já executados nesta rodada;
                # ao retomar após aprovação, relê do log resumido não é
                # possível — playbooks evitam depender disso após a pausa.
                base = saidas[int(indice)] if int(indice) < len(saidas) \
                    else None
                return base.get(campo) if isinstance(base, dict) else base
        return argumentos

    def _falhar(self, tarefa: dict, motivo: str) -> dict:
        self._auditar(tarefa["id"], "falhou", {"motivo": motivo})
        tarefa["status"] = "falhou"
        tarefa["resultado"] = {"erro": motivo}
        self._salvar(tarefa)
        return self.obter(tarefa["id"])
