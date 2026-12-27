#!/usr/bin/env python3
"""Hook que roda antes de cada ação do agente: garante [R-FORA-DO-REPO], [R-PROTEGIDOS] e
[R-DESTRUTIVO]. A lógica é uma só; o que muda por agente é o formato da entrada e da resposta.

Uso (sempre pelo protecoes/iniciar.sh): guarda.py claude|codex|agy|copilot|opencode

Escrita em servidor (ssh, scp, rsync, sftp) pede confirmação, salvo se declarada no .excecoes-guarda.

Bloqueio: código 2 com o motivo no stderr. No agy: JSON no stdout e código 0, porque para ele
qualquer outro código libera a ação. Confirmação do usuário: no Claude e no Copilot; nos outros, bloqueio.

Como funciona: o comando é separado em instruções e palavras como o shell faria (_LeitorBash e
_LeitorPowerShell), e cada instrução é examinada (_Exame). Nada é procurado no texto solto: por isso
uma mensagem de commit que cita "rm -rf" passa, e um "sh -c 'rm -rf x'" não.
Na dúvida, barra: nos comandos que o guarda não conhece, o texto todo é procurado (_Exame.rede).
Só a biblioteca padrão, para funcionar em qualquer máquina com Python 3.8 ou mais novo.
"""
import fnmatch
import json
import os
import posixpath
import re
import socket
import sys
import tempfile

_AGENTES = ("claude", "codex", "agy", "copilot", "opencode")
_agente = ""  # definido em main()
_RAIZ = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
# O Codex e o agy não dizem ao hook qual é o shell: no Windows é o PowerShell; nos outros, o sh.
_SHELL_E_POWERSHELL = os.name == "nt"

# Rascunho de sessão do agente (descartável, permitido por [R-FORA-DO-REPO]).
# No Windows a pasta do Claude Code é <temporário>\claude\, sem hífen.
_TEMP = os.path.realpath(tempfile.gettempdir())
_TEMP_AGENTE = (os.path.join(_TEMP, "claude-"),)
if os.name == "nt":
    _TEMP_AGENTE += (os.path.join(_TEMP, "claude") + os.sep,)

# Arquivos que enfraquecem as proteções se alterados: pedem confirmação.
_PROTECOES = (
    ".caminhos-protegidos",
    ".excecoes-guarda",
    ".githooks/*",
    ".git/config",
    ".git/hooks/*",
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".codex/*",
    ".agents/hooks.json",
    ".github/hooks/*",
    ".opencode/*",
    "opencode.json*",
    "protecoes/*",
    "scripts/verificar.sh",
    "scripts/verificar-projeto.sh",
    "tests/testar_protecoes_projeto.sh",
)


# --- Resposta ao agente ---------------------------------------------------
def _bloquear(motivo):
    motivo = f"Bloqueado pelo hook do projeto: {motivo}"
    if _agente == "agy":
        print(json.dumps({"decision": "deny", "reason": motivo}, ensure_ascii=False))
        sys.exit(0)
    if _agente == "copilot":
        # Ele só mostra o motivo se vier em JSON; o código 2 nega mesmo que ele não entenda o JSON.
        print(json.dumps({"permissionDecision": "deny", "permissionDecisionReason": motivo}, ensure_ascii=False))
    print(motivo, file=sys.stderr)
    sys.exit(2)


def _perguntar(motivo):
    # No agy, "force_ask" não serve: com --dangerously-skip-permissions ele executa sem perguntar.
    if _agente == "copilot":
        print(json.dumps({"permissionDecision": "ask", "permissionDecisionReason": motivo}, ensure_ascii=False))
        sys.exit(0)
    if _agente != "claude":
        _bloquear(f"{motivo} Aqui o hook não pede confirmação: mostre a ação ao usuário e deixe que ele a faça.")
    saida = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": motivo,
        }
    }
    print(json.dumps(saida, ensure_ascii=False))
    sys.exit(0)


# --- Caminhos -------------------------------------------------------------
def _carregar_protegidos():
    regras = []
    try:
        with open(os.path.join(_RAIZ, ".caminhos-protegidos"), encoding="utf-8") as arquivo:
            for linha in arquivo:
                partes = linha.split()
                if len(partes) >= 2 and not partes[0].startswith("#"):
                    regras.append((partes[0], partes[1]))
    except FileNotFoundError:
        pass
    return regras


def _casa_nome(nome, padrao):
    if os.name == "nt":  # o Windows abre ".ENV" como ".env"
        nome, padrao = nome.lower(), padrao.lower()
    return fnmatch.fnmatchcase(nome, padrao)


def _casa(relativo, padrao):
    # Mesma regra do scripts/verificar.sh: com "/" casa o caminho, sem "/" casa o nome.
    if "/" in padrao:
        return _casa_nome(relativo, padrao)
    return _casa_nome(relativo.rsplit("/", 1)[-1], padrao)


def _segredo(relativo, regras):
    """O padrão de segredo que o caminho casa, ou None. "permitido" vale antes (.env.exemplo)."""
    if any(tipo == "permitido" and _casa(relativo, padrao) for tipo, padrao in regras):
        return None
    return next((padrao for tipo, padrao in regras if tipo == "segredo" and _casa(relativo, padrao)), None)


def _do_git_bash(caminho):
    # No Git Bash, "/c/x" é C:\x e "/tmp" é a pasta temporária; o Python do Windows não sabe disso.
    if caminho == "/tmp" or caminho.startswith("/tmp/"):
        return _TEMP + caminho[4:]
    unidade = re.match(r"/([a-zA-Z])(?=/|$)", caminho)
    if unidade:
        return unidade.group(1).upper() + ":" + (caminho[2:] or "/")
    return caminho


# $NOME, ${NOME}, $env:NOME, ${env:NOME} (PowerShell) e %NOME% (cmd).
_VARIAVEL = re.compile(r"\$(\{)?(env:)?(\w+)(?(1)\})|%(\w+)%", re.IGNORECASE)
_VARIAVEL_COM_PADRAO = re.compile(r"\$\{(\w+):?[-=]([^{}]*)\}")


def _expandir(caminho, cwd, variaveis=None, powershell=False):
    """Troca as variáveis conhecidas; a desconhecida fica como está, com o "$"."""
    variaveis = variaveis or {}

    def valor(achado):
        nome = achado[3] or achado[4]
        do_ambiente = achado[2] or achado[4]
        if nome.upper() == "HOME" or (do_ambiente and nome.upper() == "USERPROFILE"):
            return os.path.expanduser("~")
        if nome.upper() == "PWD" and not do_ambiente:
            return cwd
        if not do_ambiente and (nome.lower() if powershell else nome) in variaveis:
            return variaveis[nome.lower() if powershell else nome]
        if do_ambiente or not powershell:
            return os.environ.get(nome, achado[0])
        return achado[0]

    caminho = _VARIAVEL_COM_PADRAO.sub(lambda m: variaveis.get(m[1]) or os.environ.get(m[1]) or m[2], caminho)
    return os.path.expanduser(_VARIAVEL.sub(valor, caminho))


def _absoluto(caminho, cwd, segue_link=True):
    caminho = _expandir(caminho, cwd)
    if os.name == "nt":
        caminho = _do_git_bash(caminho)
        local = re.match(r"[/\\]{2}(?:localhost|127\.0\.0\.1|[.?])[/\\](?:([a-z])\$|([a-z]):)", caminho, re.IGNORECASE)
        if local:
            caminho = (local[1] or local[2]) + ":" + caminho[local.end() :]
    else:
        caminho = re.sub(r"^//+", "/", caminho)
    caminho = os.path.join(cwd, caminho)
    return os.path.realpath(caminho) if segue_link and _local(caminho) else os.path.normpath(caminho)


def _local(absoluto):
    """Não é pasta de rede: consultar o servidor pode demorar mais que o prazo do hook."""
    return not re.match(r"[/\\]{2}", absoluto)


def _relativo_ao_repo(absoluto):
    raiz = os.path.normcase(_RAIZ)
    if os.path.normcase(absoluto) == raiz or os.path.normcase(absoluto).startswith(raiz + os.sep):
        # Os padrões usam "/"; no Windows o relpath devolve "\".
        return os.path.relpath(absoluto, _RAIZ).replace(os.sep, "/")
    return None


def _toca_protecao(relativo):
    """O caminho é uma proteção, ou uma pasta que contém alguma."""
    if relativo == "." or any(_casa_nome(relativo, padrao) for padrao in _PROTECOES):
        return True
    return any(_casa_nome(padrao, relativo.replace("[", "[[]") + "/*") for padrao in _PROTECOES)


# --- Servidor (ssh) --------------------------------------------------------
# Lá não dá para resolver link nem variável: o caminho vale como está escrito.
_MEMORIA_REMOTA = re.compile(r"(?:^|/)(?:\.claude|\.gemini|\.codex|\.copilot|\.config/opencode|\.local/share/opencode)(?:/|$)")


def _excecoes():
    """(caminhos, comandos, mensagem de erro) do .excecoes-guarda; os dois primeiros, pares (destino, texto)."""
    pares, comandos = [], []
    try:
        with open(os.path.join(_RAIZ, ".excecoes-guarda"), encoding="utf-8") as arquivo:
            for numero, linha in enumerate(arquivo, 1):
                partes = linha.strip().split(None, 2)
                if not partes or partes[0].startswith("#"):
                    continue
                if len(partes) == 3 and partes[0] == "comando":
                    comandos.append((partes[1], partes[2]))
                elif len(partes) == 3 and partes[0] == "remoto" and re.fullmatch(r"(?:/|~/)\S*", partes[2]):
                    pares.append((partes[1], partes[2]))
                else:
                    return [], [], (f"linha {numero} inválida no .excecoes-guarda (formatos: remoto <destino> </caminho "
                                    "ou ~/caminho>; comando <destino> <comando exato>)")
    except FileNotFoundError:
        pass
    return pares, comandos, None


def _esta_maquina(host):
    host = host.lower().rstrip(".")
    nomes = {"localhost", "ip6-localhost", "::1", "0.0.0.0"}
    proprio = socket.gethostname().lower()
    nomes |= {proprio, proprio.split(".")[0], proprio.split(".")[0] + ".local"}
    return host in nomes or bool(re.fullmatch(r"127(?:\.\d+){1,3}", host))


def _host(destino):
    """O nome da máquina em usuario@maquina ou ssh://usuario@maquina:porta."""
    uri = re.match(r"(?:ssh|sftp|scp|rsync)://([^/]*)", destino)
    host = (uri[1] if uri else destino).rsplit("@", 1)[-1]
    if host.startswith("["):
        return host[1:].partition("]")[0]
    return host.partition(":")[0] if uri else host


def _expandir_remoto(texto, variaveis):
    def valor(achado):
        nome = achado[3] or achado[4]
        if nome == "HOME":
            return "~"
        return variaveis.get(nome, achado[0])

    return _VARIAVEL.sub(valor, texto)


# Uma exceção só vale se a chamada inteira for uma destas formas. Qualquer coisa antes, depois ou em
# volta (sudo, xargs, variável, pipe, outra opção) poderia mudar o que de fato vai para o servidor.
_SSH_SIMPLES = re.compile(r"ssh(?: -[tnq])* (\w[\w.@-]*) '([^']*)'")
_SCP_SIMPLES = re.compile(r"scp(?: -[qp])*(?: (?!-)[\w./@+,=-]+)+ (\w[\w.@-]*):((?:/|~/)[\w./@+,=-]*)")


def _chamada_simples(texto, powershell):
    """("ssh", destino, comando), ("scp", destino, caminho) ou None."""
    for programa, forma in (("ssh", _SSH_SIMPLES), ("scp", _SCP_SIMPLES)):
        achado = forma.fullmatch(texto.strip())
        if achado and not (powershell and '"' in achado[2]):  # o PowerShell come as aspas duplas
            return programa, achado[1], achado[2]
    return None


# --- Leitura do comando ---------------------------------------------------
_DESCONHECIDO = "\0"  # parte da palavra que só se conhece ao rodar: $(...), crase, (expressão)


class _Aberto(Exception):
    """Aspas ou parênteses sem par."""


class _Palavra(str):
    aspas = False  # tinha aspas ou escape
    itens = ()  # elementos de uma lista do PowerShell (a, b)


class _Instrucao:
    def __init__(self, anterior=None, grupo=()):
        self.palavras = []
        self.grava = []  # destinos de > e afins
        self.le = []  # origem de <
        self.texto = None  # heredoc ou <<<
        self.anterior = anterior  # quem escreve no pipe
        self.grupo = grupo  # o que veio antes: { ...; } | e ( ... ) |
        self.dentro = []  # sequências em $(...), crase, { }
        self.metodos = []  # PowerShell: ("[IO.File]::WriteAllText", sequência dos argumentos)

    def vazia(self):
        return not (self.palavras or self.grava or self.le or self.dentro)


def _palavra(partes, aspas=False, itens=None):
    palavra = _Palavra("".join(partes))
    palavra.aspas = aspas
    palavra.itens = tuple(itens) if itens else (str(palavra),)
    return palavra


class _LeitorBash:
    """Separa um comando de sh/bash em instruções. Uma sequência é uma lista de _Instrucao e, para
    cada ( ... ), de outra sequência."""

    _OPERADORES = ("&>>", "&>", "<<<", "<<-", "<<", "<>", "<&", ">>", ">|", ">&", ">", "<")

    def __init__(self, texto):
        self.t = texto
        self.i = 0
        self.heredocs = []

    def ler(self, fim=""):
        t, sequencia, atual, casos = self.t, [], _Instrucao(), 0
        while self.i < len(t):
            c = t[self.i]
            if c in " \t\r":
                self.i += 1
            elif t.startswith("\\\n", self.i):
                self.i += 2
            elif c == "#":
                quebra = t.find("\n", self.i)
                self.i = len(t) if quebra < 0 else quebra
            elif t.startswith("((", self.i) and not atual.palavras and self._conta(self.i + 2):
                self._le_conta(atual, self.i + 2)
            elif c == "(":
                self.i += 1
                sequencia.append(atual)
                sequencia.append(self.ler(")"))
                atual = _Instrucao()
            elif c in ";&|\n)" and not t.startswith("&>", self.i):
                operador = t[self.i : self.i + 2]
                self.i += 2 if operador in ("&&", "||", ";;", "|&") else 1
                sequencia.append(atual)
                atual = _Instrucao(atual, list(sequencia)) if c == "|" and operador != "||" else _Instrucao()
                if c == "\n":
                    self._ler_heredocs()
                elif c == ")" and fim and not casos:  # dentro de case, ")" só fecha o padrão
                    return [i for i in sequencia if isinstance(i, list) or not i.vazia()]
            elif c in "<>&":
                self._redirecionamento(atual)
            else:
                palavra = self._palavra(atual)
                if palavra is None:
                    continue
                atual.palavras.append(palavra)
                if palavra == "case" and all(p in _CHAVES for p in atual.palavras[:-1]):
                    casos += 1
                elif palavra == "esac":
                    casos = max(0, casos - 1)
        if fim or self.heredocs:
            raise _Aberto
        sequencia.append(atual)
        return [i for i in sequencia if isinstance(i, list) or not i.vazia()]

    def _conta(self, inicio):
        """Posição do "))" que fecha a conta aberta em `inicio`, ou 0 se não é conta."""
        nivel, i = 0, inicio
        while i < len(self.t):
            if self.t[i] == "(":
                nivel += 1
            elif self.t[i] == ")":
                if not nivel:
                    return i if self.t.startswith("))", i) else 0
                nivel -= 1
            i += 1
        return 0

    def _le_conta(self, atual, inicio):
        fim = self._conta(inicio)
        self.i = fim + 2
        atual.palavras += [] if atual.palavras else [_palavra([_DESCONHECIDO])]
        self._substituicoes(atual, self.t[inicio:fim])

    def _redirecionamento(self, atual):
        if self.t[self.i : self.i + 2] in ("<(", ">("):
            self.i += 2
            atual.dentro.append(self.ler(")"))
            atual.palavras.append(_palavra([_DESCONHECIDO]))
            return
        operador = next(o for o in self._OPERADORES if self.t.startswith(o, self.i))
        self.i += len(operador)
        while self.i < len(self.t) and self.t[self.i] in " \t":
            self.i += 1
        if self.t[self.i : self.i + 2] in ("<(", ">("):
            self._redirecionamento(atual)
            return
        alvo = self._palavra(atual)
        if not alvo:
            return
        if operador in ("<<", "<<-"):
            self.heredocs.append((atual, alvo, operador == "<<-"))
        elif operador == "<<<":
            atual.texto = str(alvo)
        elif operador in ("<", "<>", "<&"):
            atual.le.append(alvo)
            if operador == "<>":
                atual.grava.append(alvo)
        elif not (operador == ">&" and re.fullmatch(r"\d*-?", alvo)):
            atual.grava.append(alvo)

    def _ler_heredocs(self):
        for instrucao, marcador, recuo in self.heredocs:
            corpo = []
            while self.i < len(self.t):
                quebra = self.t.find("\n", self.i)
                quebra = len(self.t) if quebra < 0 else quebra
                linha = self.t[self.i : quebra].rstrip("\r")
                self.i = quebra + 1
                if recuo:
                    linha = linha.lstrip("\t")
                if linha == marcador:
                    break
                corpo.append(linha)
            else:
                raise _Aberto  # sem a linha final: pode nem ser heredoc
            instrucao.texto = "\n".join(corpo)
            if not marcador.aspas:  # sem aspas no marcador, o shell executa os $(...) do corpo
                self._substituicoes(instrucao, instrucao.texto)
        self.heredocs = []

    def _substituicoes(self, atual, texto):
        leitor = type(self)(texto)
        leitor._entre_aspas(atual, "")

    def _executa(self, atual):
        """Lê $(...), crase ou ${...} na posição atual; devolve o que entra na palavra, ou None."""
        t = self.t
        if t.startswith("$((", self.i) and self._conta(self.i + 3):
            fim = self._conta(self.i + 3)
            self._substituicoes(atual, t[self.i + 3 : fim])
            self.i = fim + 2
            return _DESCONHECIDO
        if t.startswith("$(", self.i):
            self.i += 2
            atual.dentro.append(self.ler(")"))
            return _DESCONHECIDO
        if t[self.i] == "`":
            fim = re.compile(r"(?:[^`\\]|\\.)*`", re.DOTALL).match(t, self.i + 1)
            if not fim:
                raise _Aberto
            atual.dentro.append(type(self)(re.sub(r"\\([`\\$])", r"\1", t[self.i + 1 : fim.end() - 1])).ler())
            self.i = fim.end()
            return _DESCONHECIDO
        if t.startswith("${", self.i):
            fim, nivel = self.i + 2, 1
            while fim < len(t) and nivel:
                nivel += {"{": 1, "}": -1}.get(t[fim], 0)
                fim += 1
            if nivel:
                raise _Aberto
            trecho = t[self.i : fim]
            self.i = fim
            self._substituicoes(atual, trecho[2:-1])
            return trecho
        return None

    def _entre_aspas(self, atual, fim):
        t, partes = self.t, []
        while self.i < len(t):
            c = t[self.i]
            if c == fim:
                self.i += 1
                return "".join(partes)
            if c == "\\" and self.i + 1 < len(t) and t[self.i + 1] in '$`"\\\n':
                partes.append("" if t[self.i + 1] == "\n" else t[self.i + 1])
                self.i += 2
                continue
            trecho = self._executa(atual) if c in "$`" else None
            if trecho is None:
                trecho = c
                self.i += 1
            partes.append(trecho)
        if fim:
            raise _Aberto
        return "".join(partes)

    def _palavra(self, atual):
        t, partes, aspas = self.t, [], False
        while self.i < len(t):
            c = t[self.i]
            if c in "<>" and partes and not aspas and "".join(partes).isdigit():
                return None  # descritor: o "2" de 2>
            if c in " \t\r\n;&|()<>":
                break
            if c == "\\":
                if self.i + 1 < len(t) and t[self.i + 1] != "\n":
                    partes.append(t[self.i + 1])
                    aspas = True
                self.i += 2
            elif c == "'" or t.startswith("$'", self.i):
                inicio = self.i + (1 if c == "'" else 2)
                padrao = r"[^']*'" if c == "'" else r"(?:[^'\\]|\\.)*'"
                fim = re.compile(padrao, re.DOTALL).match(t, inicio)
                if not fim:
                    raise _Aberto
                partes.append(t[inicio : fim.end() - 1])
                self.i = fim.end()
                aspas = True
            elif c == '"':
                self.i += 1
                partes.append(self._entre_aspas(atual, '"'))
                aspas = True
            else:
                trecho = self._executa(atual) if c in "$`" else None
                if trecho is None:
                    trecho = c
                    self.i += 1
                partes.append(trecho)
        return _palavra(partes, aspas)

    @staticmethod
    def sem_pares(texto):
        """Para aspas ou parênteses sem par: tudo vira comando, e nada é tratado como texto."""
        return re.sub(r"[()`]|\$\(", " ; ", re.sub(r"['\"]", " ", texto)).replace("${", " ").replace("<<", " ")


class _LeitorPowerShell:
    """O mesmo para o PowerShell."""

    # O PowerShell aceita as aspas curvas e os travessões como os comuns.
    _TIPOGRAFICOS = str.maketrans("\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u2013\u2014\u2015", "'" * 4 + '"' * 3 + "-" * 3)
    _ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": " "}

    def __init__(self, texto):
        self.t = texto.replace("\r\n", "\n").translate(self._TIPOGRAFICOS)
        self.i = 0

    def ler(self, fim=""):
        t, sequencia, atual = self.t, [], _Instrucao()
        while self.i < len(t):
            c = t[self.i]
            if c in " \t\r":
                self.i += 1
            elif t.startswith("`\n", self.i):
                self.i += 2
            elif c == "#" or t.startswith("<#", self.i):
                marca = "\n" if c == "#" else "#>"
                quebra = t.find(marca, self.i)
                self.i = len(t) if quebra < 0 else quebra + (0 if c == "#" else 2)
            elif c in ";|&\n)}":
                operador = t[self.i : self.i + 2]
                self.i += 2 if operador in ("&&", "||") else 1
                sequencia.append(atual)
                atual = _Instrucao(atual, list(sequencia)) if c == "|" and operador != "||" else _Instrucao()
                if c == fim:
                    return [i for i in sequencia if not i.vazia()]
            elif c == "{":
                self.i += 1
                atual.dentro.append(self.ler("}"))
                atual.palavras.append(_palavra([_DESCONHECIDO]))
            elif c == ">":
                self._redirecionamento(atual)
            else:
                palavra = self._palavra(atual)
                if palavra is not None:
                    atual.palavras.append(palavra)
        if fim:
            raise _Aberto
        sequencia.append(atual)
        return [i for i in sequencia if not i.vazia()]

    def _redirecionamento(self, atual):
        self.i += 2 if self.t.startswith(">>", self.i) else 1
        descritor = re.compile(r"&\d").match(self.t, self.i)
        if descritor:
            self.i = descritor.end()
            return
        while self.i < len(self.t) and self.t[self.i] in " \t":
            self.i += 1
        alvo = self._palavra(atual)
        if alvo:
            atual.grava.append(alvo)

    def _entre_aspas(self, atual, texto):
        """O texto de uma string com aspas duplas; os $(...) são examinados."""
        leitor = type(self)(texto)
        partes = []
        while leitor.i < len(leitor.t):
            c = leitor.t[leitor.i]
            if leitor.t.startswith("$(", leitor.i):
                leitor.i += 2
                atual.dentro.append(leitor.ler(")"))
                partes.append(_DESCONHECIDO)
                continue
            if c == "`" and leitor.i + 1 < len(leitor.t):
                leitor.i += 1
                c = self._ESCAPES.get(leitor.t[leitor.i], leitor.t[leitor.i])
            partes.append(c)
            leitor.i += 1
        return "".join(partes)

    def _fim_das_aspas(self, inicio):
        """Posição da aspa dupla que fecha a string, pulando as que estão dentro de $(...)."""
        t, i = self.t, inicio
        while i < len(t):
            if t[i] == "`" or t.startswith('""', i):
                i += 2
            elif t[i] == '"':
                return i
            elif t.startswith("$(", i):
                leitor = type(self)(t)
                leitor.i = i + 2
                leitor.ler(")")
                i = leitor.i
            else:
                i += 1
        raise _Aberto

    def _palavra(self, atual):
        t, partes, aspas, itens = self.t, [], False, []
        while self.i < len(t):
            c = t[self.i]
            texto = "".join(partes)
            if c == ">" and not aspas and (texto.isdigit() or texto == "*"):
                return None  # descritor: o "2" de 2>
            if c in " \t" and re.compile(r"[ \t]+,").match(t, self.i):
                self.i = t.index(",", self.i)
                c = ","
            if c in " \t\r\n;|&)}>":
                break
            if c == ",":
                itens.append(texto)
                partes = []
                self.i = re.compile(r"\s*").match(t, self.i + 1).end()
                continue
            if c == "=" and not aspas and not itens:
                if texto[:1] in ("$", "[") and not atual.palavras and not t.startswith("==", self.i):
                    return _palavra([texto.rstrip("+-*/%")])  # $x=...: a atribuição vira três palavras
                if not texto and len(atual.palavras) == 1:
                    self.i += 1
                    return _palavra(["="])
            bloco = re.compile(r"@(['\"])[ \t]*\n(?:(.*?)\n)?\1@", re.DOTALL).match(t, self.i) if c == "@" else None
            if bloco:
                corpo = bloco[2] or ""
                partes.append(corpo if bloco[1] == "'" else self._entre_aspas(atual, corpo))
                self.i = bloco.end()
                aspas = True
            elif c == "'":
                fim = re.compile(r"(?:[^']|'')*'").match(t, self.i + 1)
                if not fim:
                    raise _Aberto
                partes.append(t[self.i + 1 : fim.end() - 1].replace("''", "'"))
                self.i = fim.end()
                aspas = True
            elif c == '"':
                fim = self._fim_das_aspas(self.i + 1)
                partes.append(self._entre_aspas(atual, t[self.i + 1 : fim].replace('""', '"')))
                self.i = fim + 1
                aspas = True
            elif c == "`":
                if self.i + 1 < len(t) and t[self.i + 1] != "\n":
                    partes.append(t[self.i + 1])
                self.i += 2
            elif c == "(":
                self.i += 1
                dentro = self.ler(")")
                atual.dentro.append(dentro)
                if re.search(r"\]::\w+$|\bIO\.(?:StreamWriter|FileStream)$", texto):
                    atual.metodos.append((texto, dentro))
                partes.append(_DESCONHECIDO)
            elif c == "{" and texto.endswith("$"):
                fim = t.find("}", self.i)
                if fim < 0:
                    raise _Aberto
                partes.append(t[self.i : fim + 1])
                self.i = fim + 1
            elif c == "{":
                if not texto.endswith("@"):
                    break
                self.i += 1
                atual.dentro.append(self.ler("}"))
                partes.append(_DESCONHECIDO)
            else:
                partes.append(c)
                self.i += 1
        itens.append("".join(partes))
        return _palavra([",".join(itens)], aspas, itens)

    @staticmethod
    def sem_pares(texto):
        return re.sub(r"[(){}]", " ; ", re.sub(r"@?['\"]@?", " ", texto))


def _separar(texto, powershell):
    leitor = _LeitorPowerShell if powershell else _LeitorBash
    try:
        return leitor(texto).ler()
    except _Aberto:
        return leitor(leitor.sem_pares(texto)).ler()


# --- Opções de comandos ---------------------------------------------------
def _opcoes(argumentos, curtas="", longas=(), coladas=""):
    """Separa opções (nome, valor) e argumentos soltos, no estilo getopt. `curtas` e `longas`: as que têm valor;
    `coladas`: as que só o têm na mesma palavra (-uno)."""
    opcoes, soltos, fila = [], [], list(argumentos)
    while fila:
        a = fila.pop(0)
        if a == "--":
            soltos += fila
            break
        if a.startswith("--"):
            nome, igual, valor = a[2:].partition("=")
            if not igual and nome in longas and fila:
                valor = fila.pop(0)
            opcoes.append((nome, valor))
        elif a.startswith("-") and len(a) > 1:
            for k, letra in enumerate(a[1:], 2):
                if letra in curtas:
                    opcoes.append((letra, a[k:] or (fila.pop(0) if fila else "")))
                    break
                opcoes.append((letra, ""))
                if letra in coladas:
                    break
        else:
            soltos.append(a)
    return opcoes, soltos


def _tem(opcoes, *nomes):
    """Alguma das opções aparece? As longas valem abreviadas (--no-verif), como no git e no GNU."""
    return any(nome == n or (len(nome) > 3 and n.startswith(nome)) for nome, _ in opcoes for n in nomes)


def _valores(opcoes, *nomes):
    return [valor for nome, valor in opcoes if valor and any(nome == n or (len(nome) > 3 and n.startswith(nome)) for n in nomes)]


# Opções com valor do ssh e do sftp.
_SSH_COM_VALOR, _SFTP_COM_VALOR = "BbcDEeFIiJLlmOoPpQRSWw", "BbcDFiJloPRSsX"
_SHELLS = ("sh", "bash", "zsh", "dash", "ksh", "csh", "fish")
# Interpretadores: opções com valor, as que trazem código, e as que só têm valor colado.
_INTERPRETES = {
    "python": ("cmWX", (), ("c",), ""), "py": ("cmWX", (), ("c",), ""),
    "node": ("epr", ("eval", "print", "require", "import"), ("e", "p", "eval", "print"), ""),
    "perl": ("eEI", (), ("e", "E"), "iMm"), "ruby": ("eIr", (), ("e",), "i"), "php": ("rBREFfdc", (), ("r", "B", "R", "E"), ""),
}
_BANCOS = ("psql", "mysql", "mariadb", "sqlite3", "sqlcmd", "sqlplus", "osql", "invoke-sqlcmd")
# Comandos cujos argumentos são dados, não outro comando. Os que têm exame próprio já estão nele.
_SO_DADOS = frozenset((  # noqa: SIM905 (lista longa: como texto lê melhor)
    "echo printf write-output write-host write-error write-warning write-verbose git gh grep egrep fgrep rg ls dir cat head tail less "
    "more wc sort uniq cut tr sed jq diff cmp comm test [ [[ true false pwd type which date sleep basename dirname "
    "realpath readlink stat file tee cp mv ln install rsync scp touch mkdir truncate curl wget rm rmdir unlink shred "
    "dd for case select in get-content gc select-string sls get-childitem gci get-item gi test-path get-location select-object "
    "where-object foreach-object sort-object measure-object join-path split-path resolve-path out-null out-string "
    "convertto-json convertfrom-json get-date gitleaks ruff"
).split()) | frozenset(("set-content", "add-content", "clear-content", "out-file", "tee-object", "new-item", "export-csv",
                        "export-clixml", "copy-item", "move-item", "remove-item", "rename-item", "invoke-webrequest",
                        "invoke-restmethod"))
_CHAVES = ("then", "do", "else", "elif", "if", "while", "until", "!", "{", "time", "noglob", "coproc")
# Comandos que executam outro: as opções deles que têm valor.
_ENVOLVE = {
    "sudo": "ugpCDhrtTR", "doas": "uC", "env": "uCS", "nice": "n", "nohup": "", "command": "", "builtin": "",
    "exec": "a", "time": "fo", "timeout": "ks", "stdbuf": "ioe", "setsid": "", "ionice": "cnp", "xargs": "ILnPsdEa",
    "wsl": "du", "sshpass": "fpdP",
}
_ENVOLVE_LONGAS = ("user", "group", "signal", "kill-after", "max-args", "max-procs", "delimiter", "arg-file", "unset",
                   "chdir", "adjustment")

# Comandos que gravam: opções com valor. No último argumento, ou em todos.
_GRAVA_NO_ULTIMO = {
    "cp": ("tS", ("target-directory", "suffix")), "mv": ("tS", ("target-directory", "suffix")),
    "ln": ("tS", ("target-directory", "suffix")),
    "install": ("mogtS", ("mode", "owner", "group", "target-directory", "suffix")),
    "rsync": ("efBTM", ("rsh", "rsync-path", "exclude", "include", "filter", "exclude-from", "include-from", "files-from")),
    "scp": ("PiFcloSJ", ()),
}
_GRAVA_EM_TODOS = {
    "touch": ("dtr", ("date", "reference", "time")), "mkdir": ("m", ("mode",)),
    "truncate": ("sr", ("size", "reference")), "tee": ("", ()),
}
_DESCARTE = ("/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty", "$null", "nul")

# PowerShell: posição do destino entre os argumentos sem nome.
_PS_GRAVA = {"set-content": 0, "add-content": 0, "clear-content": 0, "out-file": 0, "tee-object": 0, "new-item": 0,
             "export-csv": 0, "export-clixml": 0, "copy-item": 1, "move-item": 1}
_PS_APELIDOS = {
    "ac": "add-content", "clc": "clear-content", "sc": "set-content", "ni": "new-item", "md": "new-item",
    "mkdir": "new-item", "epcsv": "export-csv", "tee": "tee-object", "cpi": "copy-item", "cp": "copy-item",
    "copy": "copy-item", "mi": "move-item", "mv": "move-item", "move": "move-item", "ri": "remove-item",
    "rm": "remove-item", "del": "remove-item", "erase": "remove-item", "rd": "remove-item", "rmdir": "remove-item",
    "rni": "rename-item", "ren": "rename-item", "iwr": "invoke-webrequest", "curl": "invoke-webrequest",
    "wget": "invoke-webrequest", "irm": "invoke-restmethod",
}
_PS_SEM_VALOR = ("force", "recurse", "nonewline", "append", "passthru", "noclobber", "confirm", "whatif", "verbose",
                 "debug", "notypeinformation", "usebasicparsing", "asbytestream", "container")
_PS_ORIGEM = ("path", "literalpath", "pspath", "filepath")
# .NET: grava no 1º argumento, grava no 2º, ou apaga.
_PS_NET_GRAVA = re.compile(r"IO\.File\]::(?:Write|Append|Create|Open(?!Read|Text))|IO\.Directory\]::Create|IO\.(?:StreamWriter|FileStream)\b", re.IGNORECASE)
_PS_NET_COPIA = re.compile(r"IO\.(?:File|Directory)\]::(?:Copy|Move|Replace)", re.IGNORECASE)
_PS_NET_APAGA = re.compile(r"IO\.(File|Directory)\]::(?:Delete|Move)", re.IGNORECASE)


def _nome(palavra):
    nome = palavra.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
    return re.sub(r"\.(?:exe|cmd|bat)$", "", nome)


def _parametros_powershell(argumentos):
    nomeados, soltos, nome = {}, [], None
    for a in argumentos:
        if not a.aspas and re.match(r"-[A-Za-z]", a):
            nome, dois_pontos, valor = a[1:].partition(":")
            nome = nome.lower()
            nomeados[nome] = _palavra([valor]) if valor else None
            sem_valor = nome == "a" or any(s.startswith(nome) for s in _PS_SEM_VALOR)
            if valor or (sem_valor and not dois_pontos):
                nome = None
        elif nome:
            nomeados[nome] = a
            nome = None
        elif re.fullmatch(r"/[A-Za-z]", a):  # opção do cmd: rd /s /q
            nomeados[a.lower()] = None
        else:
            soltos.append(a)
    return nomeados, soltos


def _nomeado(nomeados, *completos):
    """O PowerShell aceita o nome abreviado: -Dest por -Destination."""
    for nome, valor in nomeados.items():
        if (nome == "p" or len(nome) > 1) and any(c.startswith(nome) for c in completos):
            return valor
    return None


# --- Exame ----------------------------------------------------------------
_PONTUACAO = re.compile(r"[\s'\"();<>&|`,=\[\]{}]+")
# Código que roda outros comandos; sem isso, "git reset --hard" num programa é só texto.
_EXECUTA = re.compile(r"subprocess|system|popen|exec|spawn|child_process|pty|`|%x|\bqx\b", re.IGNORECASE)
_REDE_PROIBIDOS = (
    (r"\bgit\W+(?:\S+\s+)*?add\W+(?:-A|--all|\.)(?![\w/.])",
     "git add -A/--all/. pode levar segredo ou dado real ao commit: use git add <arquivo> ([R-PROTEGIDOS])."),
    (r"\bgit\s+commit\s[^;&|\n]*(?<!\S)-[a-zA-Z]*[an][a-zA-Z]*(?!\S)", "git commit -a/-n pula as proteções ([R-PROTEGIDOS])."),
    (r"--no-verify\b", "--no-verify pula os hooks de git ([R-PROTEGIDOS])."),
)
_REDE_DESTRUTIVOS = (
    (r"\bgit\b[^;&|\n]*\breset\b[^;&|\n]*--hard", "git reset --hard"),
    (r"\bgit\b[^;&|\n]*\bpush\b[^;&|\n]*\s(?:-f\b|--force)", "git push --force"),
    (r"\bgit\b[^;&|\n]*\bclean\b[^;&|\n]*\s-\w*f", "git clean -f"),
    (r"\bgit\b[^;&|\n]*\bbranch\b[^;&|\n]*\s(?-i:-D)\b", "git branch -D"),
    (r"\bgit\b[^;&|\n]*\bconfig\b[^;&|\n]*core\.hookspath", "mudar core.hooksPath"),
    (r"\bRemove-Item\b[^;|\n]*\s-r", "apagar pasta inteira"),
    (r"\b(?:DROP|TRUNCATE)\s+(?:TABLE|DATABASE|SCHEMA)\b", "apagar tabela/banco"),
)


class _Estado:
    def __init__(self, cwd, variaveis=None):
        self.cwd = cwd
        self.pilha = [cwd]  # pushd e cd -
        self.visitadas = [cwd]  # um cd pode falhar ou nem rodar: segredo é conferido a partir de todas
        self.incerta = None  # pasta anterior, se o último cd foi para uma que não existe
        self.variaveis = dict(variaveis or {})
        self.remoto = None  # destino do ssh; None: esta máquina

    @classmethod
    def no_servidor(cls, destino):
        estado = cls("~")  # cwd None: pasta que só se conhece lá
        estado.remoto = destino
        return estado

    def copia(self):
        novo = _Estado(self.cwd, self.variaveis)
        novo.remoto = self.remoto
        novo.pilha, novo.visitadas, novo.incerta = list(self.pilha), self.visitadas, self.incerta
        return novo

    def muda(self, destino):
        self.incerta = None if _local(destino) and os.path.isdir(destino) else self.cwd
        self.pilha.append(self.cwd)
        self.cwd = destino
        self.visitadas.append(destino)

    def volta(self, desempilha=False):
        anterior = self.pilha.pop() if len(self.pilha) > 1 else self.pilha[0]
        if not desempilha:
            self.pilha.append(self.cwd)
        self.cwd, self.incerta = anterior, None


class _Exame:
    """Bloqueia na hora; o que só precisa de confirmação fica em `confirmar`, para depois de tudo examinado."""

    def __init__(self, regras):
        self.regras = regras
        self.confirmar = []
        self.chamada = None  # a chamada inteira, se tiver a forma que aceita exceção
        self.entrada_por_fora = False  # há "|" ou "<" em algum ponto da chamada

    def concluir(self):
        if self.confirmar:
            _perguntar(" ".join(dict.fromkeys(self.confirmar)))

    # Arquivos
    def segredo(self, absoluto):
        relativo = _relativo_ao_repo(absoluto)
        padrao = relativo and _segredo(relativo, self.regras)
        if padrao:
            _bloquear(
                f"'{relativo}' é segredo (padrão '{padrao}' em .caminhos-protegidos): "
                "não pode ser lido, exibido nem alterado por agente ([R-PROTEGIDOS])."
            )
        return relativo

    def arquivo(self, caminho, cwd, escrita):
        absoluto = _absoluto(caminho, cwd)
        relativo = self.segredo(absoluto)
        self.segredo(_absoluto(caminho, cwd, segue_link=False))  # .env que é link para fora
        if not escrita:
            return
        if relativo is None:
            if not absoluto.startswith(_TEMP_AGENTE):
                _bloquear(
                    f"gravação fora do repositório ({absoluto}): todo artefato vive dentro do repo "
                    "([R-FORA-DO-REPO]); memória de agente é proibida ([R-MEMORIA])."
                )
        elif any(_casa_nome(relativo, p) for p in _PROTECOES):
            self.muda_protecao(relativo)

    def segredo_remoto(self, caminho):
        partes = [p for p in posixpath.normpath(caminho).split("/") if p not in ("", ".", "..", "~")]
        for inicio in range(len(partes)):
            padrao = _segredo("/".join(partes[inicio:]), self.regras)
            if padrao:
                _bloquear(
                    f"'{caminho}' no servidor é segredo (padrão '{padrao}' em .caminhos-protegidos): "
                    "não pode ser lido, exibido nem alterado por agente ([R-PROTEGIDOS])."
                )

    def escreve_remoto(self, caminho, estado):
        """`caminho`: como escrito no comando, ou None se só se conhece ao rodar."""
        absoluto = None
        if caminho is not None and (caminho.startswith(("/", "~")) or estado.cwd is not None):
            junto = caminho if caminho.startswith(("/", "~")) else posixpath.join(estado.cwd, caminho)
            absoluto = posixpath.normpath(junto)
            if _MEMORIA_REMOTA.search(absoluto):
                _bloquear(f"gravação na memória de um agente no servidor ({absoluto}) ([R-MEMORIA]).")
            self.segredo_remoto(absoluto)
            if caminho.endswith("/"):
                absoluto += "/"
        pares, _, erro = _excecoes()
        if erro:
            _bloquear(f"{erro}. Mostre ao usuário.")
        # A exceção só vale para caminho escrito por inteiro: a pasta em que o servidor está não dá
        # para saber (cd que falha, sudo -D, env -C), e curinga e chaves ele expande depois.
        duvidoso = caminho is not None and (not caminho.startswith(("/", "~/")) or re.search(r"[{*?\[]", caminho))
        # No comando do ssh, "$", crase e xargs podem acrescentar destino depois desta leitura.
        forma = self.chamada
        fixa = forma and forma[1] == estado.remoto and (forma[0] == "scp" or not re.search(r"[$`]|\bxargs\b", forma[2]))
        if absoluto and fixa and not duvidoso:
            if any(destino == estado.remoto and fnmatch.fnmatchcase(absoluto, padrao) for destino, padrao in pares):
                return
        self.confirmar.append(
            f"Escrever no servidor '{estado.remoto}' ({absoluto or 'destino que o hook não consegue ver'}) — "
            "confirme com o usuário ([R-DESTRUTIVO]). Para liberar de vez, o usuário declara no .excecoes-guarda."
        )

    def muda_protecao(self, relativo):
        self.confirmar.append(f"Alterar '{relativo}' muda as proteções do projeto. Confirma?")

    def destrutivo(self, descricao):
        self.confirmar.append(f"Comando destrutivo ({descricao}) — confirme com o usuário ([R-DESTRUTIVO]).")

    def busca(self, filtro):
        """Filtro de nome de uma ferramenta de busca (glob): ela lê até arquivo ignorado pelo git."""
        filtros = [filtro]
        while any("{" in f for f in filtros):
            abertos = []
            for f in filtros:
                chaves = re.search(r"\{([^{}]*)\}", f)
                if chaves:
                    abertos += [f[: chaves.start()] + parte + f[chaves.end() :] for parte in chaves[1].split(",")]
                else:
                    abertos.append(f.replace("{", ""))
            filtros = abertos
        filtros = [f.replace("**/", "").lstrip("/") for f in re.split(r"[\s,]+", " ".join(filtros)) if f and f[0] != "!"]
        for f in filtros:
            self.segredo(os.path.join(_RAIZ, *f.split("/")) if "*" not in f and "?" not in f else os.path.join(_RAIZ, f.strip("*")))
        for pasta, pastas, arquivos in os.walk(_RAIZ):
            pastas[:] = [p for p in pastas if p not in (".git", "node_modules", "venv", ".venv")]
            for nome in arquivos:
                relativo = os.path.relpath(os.path.join(pasta, nome), _RAIZ).replace(os.sep, "/")
                if any(_casa(relativo, f) for f in filtros) and _segredo(relativo, self.regras):
                    _bloquear(f"a busca com '{filtro}' leria '{relativo}', que é segredo: use um filtro que não o inclua ([R-PROTEGIDOS]).")

    # Palavras do comando
    def resolver(self, palavra, estado, powershell):
        """O caminho com as variáveis trocadas, ou None se parte dele só se conhece ao rodar."""
        if estado.remoto:
            caminho = _expandir_remoto(palavra, estado.variaveis)
            return None if _DESCONHECIDO in caminho or "$" in caminho else caminho
        caminho = _expandir(palavra, estado.cwd, estado.variaveis, powershell)
        if powershell:
            caminho = caminho.replace("\\", "/")
        return None if _DESCONHECIDO in caminho or "$" in caminho else caminho

    def le_palavra(self, palavra, estado, powershell):
        for item in palavra.itens or (palavra,):
            candidatos = [item]
            if item.startswith("--") or (powershell and re.match(r"-[\w-]+:", item)):
                valor = re.match(r"--?(?!-?exclude|-?ignore)[\w-]+[:=](.+)", item, re.DOTALL)
                candidatos = [valor[1]] if valor else []
            elif item.startswith("-"):
                candidatos = [item[2:]]  # curl -T.env
            envio = re.search(r"=[@<]([^;]+)", item)  # curl -F campo=@.env
            if envio:
                candidatos.append(envio[1])
            for candidato in candidatos:
                self.le_caminho(candidato.lstrip("@"), estado, powershell)

    def le_caminho(self, texto, estado, powershell):
        if estado.remoto:
            caminho = _expandir_remoto(texto, estado.variaveis)
            if caminho and "\n" not in caminho:
                self.segredo_remoto(caminho)
            return
        caminho = _expandir(texto, estado.cwd, estado.variaveis, powershell)
        if powershell:
            caminho = caminho.replace("\\", "/")
        if not caminho or "\n" in caminho:
            return
        partes = caminho.split("/")
        desconhecidas = [k for k, parte in enumerate(partes) if _DESCONHECIDO in parte or "$" in parte]
        if desconhecidas:  # "$X/.env": confere o que vem depois da parte desconhecida
            resto = "/".join(partes[desconhecidas[-1] + 1 :])
            if resto:
                self.segredo(_absoluto(resto, _RAIZ, segue_link=False))
            return
        for cwd in dict.fromkeys(estado.visitadas):
            self.segredo(_absoluto(caminho, cwd))
            self.segredo(_absoluto(caminho, cwd, segue_link=False))

    def grava(self, destino, estado, powershell):
        if destino and destino.lower() in _DESCARTE:
            return
        caminho = self.resolver(destino, estado, powershell) if destino else None
        if estado.remoto:
            self.escreve_remoto(caminho, estado)
            return
        if caminho is None:
            if powershell:
                _bloquear("não dá para saber onde este comando grava: escreva o caminho do destino por extenso ([R-FORA-DO-REPO]).")
            return
        if powershell and re.match(r"(?:env|variable|function|alias):", caminho, re.IGNORECASE):
            return
        if powershell and re.match(r"hk\w+:|registry::", caminho, re.IGNORECASE):
            _bloquear("gravação no registro do Windows: fora do repositório ([R-FORA-DO-REPO]).")
        self.arquivo(caminho, estado.cwd, True)
        if estado.incerta:
            self.arquivo(caminho, estado.incerta, True)

    def copia_para(self, destino, origens, estado, powershell):
        """Destino que é pasta: o arquivo atingido é destino/nome-da-origem."""
        pasta = self.resolver(destino, estado, powershell) if destino else None
        if pasta is None or estado.remoto:
            return
        absoluto = _absoluto(pasta, estado.cwd)
        relativo = _relativo_ao_repo(absoluto)
        if relativo is None:
            return
        if any(_casa_nome(relativo + "/x", p) and p.endswith("/*") for p in _PROTECOES):
            self.muda_protecao(relativo)
        elif _local(absoluto) and os.path.isdir(absoluto):
            for origem in origens:
                nome = origem.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
                if nome not in ("", ".", "..") and _toca_protecao(os.path.normpath(relativo + "/" + nome).replace(os.sep, "/")):
                    self.muda_protecao(nome)

    def apaga(self, alvo, estado, powershell):
        caminho = self.resolver(alvo, estado, powershell)
        if estado.remoto:  # apagar também é escrever no servidor
            self.escreve_remoto(caminho, estado)
            return
        relativo = _relativo_ao_repo(_absoluto(caminho, estado.cwd)) if caminho else None
        if relativo and _toca_protecao(relativo):
            self.muda_protecao(relativo)

    def programa(self, texto, estado):
        """Código entregue a um interpretador (python -c): só dá para procurar nomes."""
        aspas = {p for m in re.finditer(r"(['\"`])(.*?)\1", texto, re.DOTALL) for p in _PONTUACAO.split(m[2])}
        # Fora de aspas, "i.key" é um atributo, não um arquivo: não vale para padrão com curinga na frente.
        exatas = [r for r in self.regras if r[0] == "permitido" or not r[1].startswith("*")]
        for palavra in set(_PONTUACAO.split(texto)):
            if not palavra or palavra.startswith("-"):
                continue
            todas = self.regras
            if estado.remoto:
                self.regras = todas if palavra in aspas else exatas
                try:
                    self.segredo_remoto(palavra)
                finally:
                    self.regras = todas
                continue
            for cwd in dict.fromkeys(estado.visitadas):
                absoluto = _absoluto(palavra, cwd)
                self.regras = todas if palavra in aspas or (_local(absoluto) and os.path.isfile(absoluto)) else exatas
                try:
                    self.segredo(absoluto)
                finally:
                    self.regras = todas
        if _EXECUTA.search(texto):
            self.rede(texto, estado, nomes=False)

    def rede(self, texto, estado, nomes=True):
        """Para o que o guarda não sabe analisar: procura no texto todo, como quem lê sem entender."""
        if nomes:
            for palavra in set(_PONTUACAO.split(texto)):
                if palavra and not palavra.startswith("-"):
                    self.le_caminho(palavra, estado, False)
        for padrao, motivo in _REDE_PROIBIDOS:
            if re.search(padrao, texto):
                _bloquear(motivo)
        for padrao, descricao in _REDE_DESTRUTIVOS:
            if re.search(padrao, texto, re.IGNORECASE):
                self.destrutivo(descricao)
        for opcoes in re.findall(r"\brm((?:\s+-[\w-]+)+)", texto):
            curtas = "".join(re.findall(r"(?<!\S)-(\w+)", opcoes)).lower()
            if ("r" in curtas or "--recursive" in opcoes) and ("f" in curtas or "--force" in opcoes):
                self.destrutivo("rm recursivo forçado")

    # Comandos
    def comando(self, texto, estado, powershell):
        self.sequencia(_separar(texto, powershell), estado, powershell)

    def sequencia(self, sequencia, estado, powershell):
        for item in sequencia:
            if isinstance(item, list):
                self.sequencia(item, estado.copia(), powershell)
            else:
                self.instrucao(item, estado, powershell)

    def instrucao(self, ins, estado, powershell):
        for dentro in ins.dentro:
            self.sequencia(dentro, estado if powershell else estado.copia(), powershell)
        for origem in ins.le:
            self.le_palavra(origem, estado, powershell)
        for destino in ins.grava:
            self.grava(destino, estado, powershell)
        for metodo, argumentos in ins.metodos:
            primeira = argumentos[0].palavras if argumentos and argumentos[0].palavras else [_palavra([_DESCONHECIDO])]
            itens = list(primeira[0].itens) + [None]
            if _PS_NET_GRAVA.search(metodo):
                self.grava(itens[0], estado, True)
            if _PS_NET_COPIA.search(metodo):
                self.grava(itens[1], estado, True)
            apaga = _PS_NET_APAGA.search(metodo)
            if apaga:
                self.apaga(itens[0], estado, True)
                if apaga[1].lower() == "directory":
                    self.destrutivo("apagar ou mover pasta inteira")

        palavras = self.atribuicoes(list(ins.palavras), estado, powershell)
        palavras = self.trocar_variaveis(palavras, estado, powershell)
        codigo = ()
        for anterior, palavra in zip([""] + palavras, palavras):  # noqa: B905 (strict= só no 3.10)
            codigo = _INTERPRETES.get(re.sub(r"[\d.]+$", "", _nome(anterior)), (0, 0, codigo))[2] if anterior else codigo
            if not (anterior.startswith("-") and anterior.lstrip("-") in codigo):  # node -e "...": é com programa()
                self.le_palavra(palavra, estado, powershell)
        palavras = self.desembrulhar(palavras, ins, estado, powershell)
        if palavras and estado.remoto and (_DESCONHECIDO in palavras[0] or "$" in palavras[0]):
            self.confirmar.append(f"Rodar no servidor '{estado.remoto}' um comando que o hook não consegue ver — confirme ([R-DESTRUTIVO]).")
        if palavras:
            self.executar(_nome(palavras[0]), palavras[1:], ins, estado, powershell, palavras[0])

    @staticmethod
    def trocar_variaveis(palavras, estado, powershell):
        """C='rm -rf x'; $C — só as variáveis atribuídas no próprio comando."""
        novas = []
        for palavra in palavras:
            texto = _VARIAVEL.sub(
                lambda m: m[0] if m[2] or m[4] else estado.variaveis.get(m[3].lower() if powershell else m[3], m[0]), palavra)
            if texto == palavra:
                novas.append(palavra)
            elif palavra.aspas or powershell:
                novas.append(_palavra([texto], palavra.aspas))
            else:
                novas += [_palavra([p]) for p in texto.split()]
        return novas

    def atribuicoes(self, palavras, estado, powershell):
        if powershell:
            if len(palavras) > 1 and re.fullmatch(r"(?:[-+*/%]|\?\?)?=", palavras[1]) and palavras[0][:1] in ("$", "["):
                nome = re.search(r"\$\{?(\w+)\}?$", palavras[0])
                if nome and len(palavras) == 3 and palavras[1] == "=" and _DESCONHECIDO not in palavras[2]:
                    estado.variaveis[nome[1].lower()] = str(palavras[2])
                elif nome:
                    estado.variaveis.pop(nome[1].lower(), None)
                return palavras[2:]
            return palavras
        if palavras and palavras[0] in ("export", "local", "declare", "readonly"):
            palavras = [p for p in palavras[1:] if not p.startswith("-")]
        while palavras and re.match(r"\w+\+?=", palavras[0]):
            nome, _, valor = palavras.pop(0).partition("=")
            nome = nome.rstrip("+")
            if _DESCONHECIDO in valor:
                estado.variaveis.pop(nome, None)
            else:
                estado.variaveis[nome] = (_expandir_remoto(valor, estado.variaveis) if estado.remoto
                                          else _expandir(valor, estado.cwd, estado.variaveis))
        return palavras

    def desembrulhar(self, palavras, ins, estado, powershell):
        """Tira o que vem antes do comando de verdade: sudo -n, time, xargs, then..."""
        recebeu = False
        while palavras:
            nome = _nome(palavras[0])
            if nome == "function":
                palavras = palavras[2:]
                continue
            if (nome in _CHAVES and nome != "time") or (powershell and nome in ("return", "throw", "exit", ".")):
                palavras = palavras[1:]
                continue
            if nome not in _ENVOLVE:
                return palavras
            palavras = palavras[1:]
            while palavras and palavras[0].startswith("-") and len(palavras[0]) > 1:
                opcao = palavras.pop(0)
                if opcao == "--":
                    break
                if opcao.startswith("--"):
                    if opcao[2:] in _ENVOLVE_LONGAS and palavras:
                        palavras.pop(0)
                    continue
                for k, letra in enumerate(opcao[1:], 2):
                    if letra in _ENVOLVE[nome]:
                        valor = opcao[k:] or (palavras.pop(0) if palavras else "")
                        if nome == "env" and letra == "S":
                            self.comando(valor, estado.copia(), powershell)
                        break
            if nome == "timeout" and palavras:
                palavras.pop(0)
            while palavras and nome in ("sudo", "env") and re.match(r"\w+=", palavras[0]):
                variavel, _, valor = palavras.pop(0).partition("=")
                estado.variaveis[variavel] = valor
            if nome == "xargs" and not recebeu:
                recebeu = True  # uma vez só: "echo xargs | xargs" não teria fim
                palavras = palavras + [_palavra([p]) for p in (self.entrada(ins) or "").split()]
        return palavras

    def entrada(self, ins):
        """O texto que a instrução recebe, se der para saber: heredoc, <<< ou echo ... |."""
        if ins.texto is not None or ins.anterior is None:
            return ins.texto
        antes = ins.anterior
        if not antes.palavras or antes.palavras[0] in ("}", "done", "fi", "esac"):
            fila, textos = list(ins.grupo), []
            while fila:
                item = fila.pop(0)
                if isinstance(item, list):
                    fila = item + fila
                elif item.palavras:
                    limpas = [p for p in item.palavras if p not in _CHAVES]
                    if limpas and _nome(limpas[0]) in ("echo", "printf"):
                        textos.append(" ".join(limpas[1:]))
                    elif item.texto:
                        textos.append(item.texto)
            return "\n".join(textos) or None
        nome = _nome(antes.palavras[0])
        if nome in ("echo", "printf", "write-output", "write-host"):
            return " ".join(p for p in antes.palavras[1:] if not re.fullmatch(r"-\w+", p)).replace("\\n", "\n")
        if antes.palavras[0].aspas and len(antes.palavras) == 1:
            return str(antes.palavras[0])
        if nome in ("cat", "tee"):
            return self.entrada(antes)
        return None

    def executar(self, nome, argumentos, ins, estado, powershell, original):
        entrada = self.entrada(ins)
        if nome in _SHELLS:
            opcoes, soltos = _opcoes(argumentos, "oO", ("rcfile", "init-file"))
            if any(letra == "c" for letra, _ in opcoes) and soltos:
                self.comando(soltos[0], estado.copia(), False)
            elif entrada and (not soltos or _tem(opcoes, "s")):
                self.comando(entrada, estado.copia(), False)
            elif ins.anterior and not soltos:
                self.destrutivo("executar um texto que o hook não consegue ver")
        elif nome in ("eval", "iex", "invoke-expression"):
            self.comando(" ".join(argumentos) or entrada or "", estado, powershell)
        elif nome == "su":
            for texto in _valores(_opcoes(argumentos, "cgGsw", ("command",))[0], "c", "command"):
                self.comando(texto, estado.copia(), False)
        elif nome in ("ssh", "sftp"):
            self.ssh(nome, argumentos, ins, entrada, estado)
        elif nome == "watch":
            self.comando(" ".join(self.apos_opcoes(argumentos, "n")), estado.copia(), False)
        elif nome in ("powershell", "pwsh"):
            self.powershell(argumentos, entrada, estado)
        elif nome == "cmd":
            inicio = next((k for k, a in enumerate(argumentos) if re.fullmatch(r"//?[ck]", a, re.IGNORECASE)), None)
            if inicio is not None:
                self.comando(" ".join(argumentos[inicio + 1 :]), estado.copia(), True)
        elif nome == "find":
            for k, a in enumerate(argumentos):
                if a in ("-exec", "-execdir", "-ok", "-okdir"):
                    fim = next((j for j in range(k, len(argumentos)) if argumentos[j] in (";", "+")), len(argumentos))
                    interna = _Instrucao()
                    interna.palavras = argumentos[k + 1 : fim]
                    self.instrucao(interna, estado.copia(), powershell)
        elif re.sub(r"[\d.]+$", "", nome) in _INTERPRETES:
            curtas, longas, codigo, coladas = _INTERPRETES[re.sub(r"[\d.]+$", "", nome)]
            opcoes, soltos = _opcoes(argumentos, curtas, longas, coladas)
            self.programa("\n".join([entrada or ""] + _valores(opcoes, *codigo)), estado)
            if nome in ("perl", "ruby") and _tem(opcoes, "i"):
                for alvo in soltos:
                    self.grava(alvo, estado, powershell)
        elif nome in ("apply_patch", "applypatch"):
            for caminho in _PATCH_ARQUIVO.findall("\n".join(argumentos + [entrada or ""])):
                if estado.remoto:
                    self.grava(caminho, estado, False)
                else:
                    self.arquivo(caminho, estado.cwd, True)
        elif nome in ("cd", "chdir", "pushd", "set-location", "sl", "push-location"):
            if powershell:
                nomeados, soltos = _parametros_powershell(argumentos)
                soltos = [d for d in [_nomeado(nomeados, *_PS_ORIGEM)] if d] or soltos
            else:
                soltos = [a for a in argumentos if a == "-" or not a.startswith("-")]
            destino = soltos[-1] if soltos else ("" if powershell or nome == "pushd" else "~")
            if destino == "-":
                estado.volta()
            elif estado.remoto:
                caminho = self.resolver(destino, estado, powershell)
                if caminho and not caminho.startswith(("/", "~")):
                    caminho = None if estado.cwd is None else posixpath.join(estado.cwd, caminho)
                estado.pilha.append(estado.cwd)
                estado.cwd = caminho
            else:
                caminho = self.resolver(destino, estado, powershell)
                if caminho:
                    estado.muda(_absoluto(caminho, estado.cwd))
        elif nome in ("popd", "pop-location"):
            estado.volta(desempilha=True)
        elif nome == "git":
            self.git(argumentos, estado)
        elif not (powershell and self.cmdlet(_PS_APELIDOS.get(nome, nome), argumentos, estado, original)):
            self.gravadores(nome, argumentos, estado, powershell)
        self.perigosos(nome, argumentos, entrada or "")
        if self.desconhecido(nome):
            self.rede(" ".join([original] + argumentos) + "\n" + (entrada or ""), estado)

    @staticmethod
    def desconhecido(nome):
        """O comando não tem exame próprio nem é dos que só recebem dados."""
        examinados = _SHELLS + ("eval", "iex", "invoke-expression", "su", "ssh", "sftp", "watch", "powershell", "pwsh", "cmd", "find",
                                "apply_patch", "applypatch", "cd", "chdir", "pushd", "popd", "set-location", "sl",
                                "push-location", "pop-location")
        return not (nome in examinados or nome in _SO_DADOS or _PS_APELIDOS.get(nome) in _SO_DADOS
                    or re.sub(r"[\d.]+$", "", nome) in _INTERPRETES)

    @staticmethod
    def ler_opcoes(argumentos, com_valor):
        """(opções, destino, resto) no estilo do ssh, que aceita opções também depois do destino."""
        fila, opcoes, destino = list(argumentos), [], None
        while fila:
            a = fila.pop(0)
            if a == "--":
                destino = destino or (fila.pop(0) if fila else None)
                break
            if a.startswith("-") and len(a) > 1:
                for k, letra in enumerate(a[1:], 2):
                    if letra in com_valor:
                        opcoes.append((letra, a[k:] or (fila.pop(0) if fila else "")))
                        break
                    opcoes.append((letra, ""))
            elif destino is None:
                destino = a
            else:
                fila.insert(0, a)
                break
        return opcoes, destino, fila

    def ssh(self, nome, argumentos, ins, entrada, estado):
        """ssh e sftp: as opções que rodam aqui são examinadas aqui; o resto, como coisa do servidor."""
        opcoes, destino, fila = self.ler_opcoes(argumentos, _SSH_COM_VALOR if nome == "ssh" else _SFTP_COM_VALOR)
        desviado, comandos_la = self.opcoes_ssh(nome, opcoes, estado)
        usuario = next((v for letra, v in opcoes if letra == "l"), None) if nome == "ssh" else None
        if destino is None:
            return
        if usuario:  # o -l vale sobre o "usuario@"
            if "@" in destino:
                desviado = True
            else:
                destino = f"{usuario}@{destino}"
        arquivo = ""
        if nome == "sftp" and not re.match(r"sftp://", destino):
            destino, _, arquivo = destino.partition(":")
        alvos = []
        if not estado.remoto and _esta_maquina(_host(destino)):  # lá o comando parte da pasta pessoal
            alvos.append(estado.copia())
            alvos[0].muda(os.path.expanduser("~"))
        # Com porta, -J ou HostName, "localhost" pode ser um túnel para outra máquina: vale como as duas.
        if not alvos or desviado:
            alvos.append(_Estado.no_servidor(destino))
        if nome == "sftp":
            if arquivo:  # "sftp maquina:arquivo destino" baixa para cá
                self.segredo_remoto(arquivo)
                baixado = fila[0] if fila else posixpath.basename(arquivo.rstrip("/"))
                if baixado:
                    self.grava(baixado, estado, False)
                    self.copia_para(baixado, [arquivo], estado, False)
            for alvo in alvos:
                self.sftp(opcoes, ins, entrada, estado, alvo)
            return
        comando = " ".join(fila)
        for alvo in alvos:
            for texto in comandos_la + ([comando] if comando else []):
                self.comando(texto, alvo.copia(), False)
        if comando and self.so_recebe_dados(comando, alvos[0]):  # "ssh h tee x": o que entra é conteúdo
            return
        if entrada:
            for alvo in alvos:
                self.comando(entrada, alvo.copia(), False)
        elif ins.anterior or ins.le or (self.entrada_por_fora and self.le_script(comando)):
            self.confirmar.append(f"Rodar em '{destino}' um texto que o hook não consegue ver — confirme ([R-DESTRUTIVO]).")

    @staticmethod
    def le_script(comando):
        """O comando remoto é vazio ou chama um shell: o que entrar vira comando."""
        return not comando or any(_nome(p) in _SHELLS for p in _PONTUACAO.split(comando) if p)

    def so_recebe_dados(self, comando, estado):
        """Todas as instruções do comando tratam a entrada como dado? Na dúvida, não."""
        fila = list(_separar(comando, False))
        while fila:
            item = fila.pop(0)
            if isinstance(item, list):
                fila += item
                continue
            palavras = self.desembrulhar(list(item.palavras), _Instrucao(), estado.copia(), False)
            if item.dentro or not palavras or any(_nome(p) == "xargs" for p in item.palavras):
                return False  # "sudo -s" abre um shell; o xargs transforma a entrada em argumentos
            if _nome(palavras[0]) not in _SO_DADOS or _nome(palavras[0]) in ("for", "case", "select"):
                return False
        return True

    def sftp(self, opcoes, ins, entrada, estado, alvo):
        """As linhas de um lote do sftp: "!" roda aqui; put, rm etc. gravam lá; get grava aqui."""
        local = not alvo.remoto
        if not local and (any(letra == "b" for letra, _ in opcoes) or (entrada is None and (ins.anterior or ins.le))):
            self.escreve_remoto(None, alvo)
        aqui = estado.copia()
        for linha in (entrada or "").splitlines():
            linha = linha.strip().lstrip("-@").strip()
            if linha.startswith("!"):
                self.comando(linha[1:], aqui.copia(), False)
                continue
            palavras = [p.strip("'\"") for p in re.findall(r"\"[^\"]*\"|'[^']*'|\S+", linha)]
            if not palavras:
                continue
            verbo, caminhos = palavras[0].lower(), [p for p in palavras[1:] if not p.startswith("-")]
            for caminho in caminhos:
                self.segredo_remoto(caminho)
                self.le_caminho(caminho, aqui, False)
            if verbo == "lcd" and caminhos:
                aqui.muda(_absoluto(caminhos[0], aqui.cwd))
            elif verbo == "lmkdir":
                for caminho in caminhos:
                    self.grava(caminho, aqui, False)
            elif verbo in ("get", "mget", "reget") and caminhos:
                self.grava(caminhos[1] if len(caminhos) > 1 else posixpath.basename(caminhos[0]) or ".", aqui, False)
            elif verbo in ("put", "mput", "reput", "rm", "rmdir", "rename", "mkdir", "chmod", "chown", "chgrp", "ln",
                           "symlink", "cp", "copy"):
                if verbo in ("put", "mput", "reput"):
                    gravados = caminhos[1:2] or [None]
                elif verbo in ("chmod", "chown", "chgrp"):
                    gravados = caminhos[1:] or [None]
                else:
                    gravados = caminhos or [None]
                for gravado in gravados:
                    if local:
                        self.grava(gravado or ".", alvo, False)
                    else:
                        self.escreve_remoto(gravado, alvo)

    def opcoes_ssh(self, nome, opcoes, estado):
        """O que roda ou grava nesta máquina. Devolve (o destino real pode não ser o escrito,
        comandos que as opções mandam para o servidor)."""
        desviado, comandos_la = self.desvia(nome, opcoes), []
        for letra, valor in opcoes:
            if letra == "E" and nome == "ssh":
                self.grava(valor, estado, False)
            elif letra == "o":
                opcao = re.match(r"\s*(\w+)(?:\s*=\s*|\s+)(.*)", valor, re.DOTALL)
                chave = opcao[1].lower() if opcao else ""
                if chave in ("proxycommand", "localcommand", "knownhostscommand") and opcao[2] != "none":
                    self.comando(opcao[2], estado.copia(), False)
                elif chave == "remotecommand" and opcao[2] != "none":
                    comandos_la.append(opcao[2])
        return desviado, comandos_la

    @staticmethod
    def desvia(nome, opcoes):
        """Alguma opção faz o destino ou o usuário reais poderem ser outros?"""
        letras = {"ssh": "FJp", "sftp": "FJPS", "scp": "FJPS"}[nome]  # no scp e no sftp, -p é outra coisa
        return any(
            letra in letras or (letra == "o" and re.match(r"\s*(?:hostname|proxycommand|proxyjump|user|port)\b", valor, re.IGNORECASE))
            for letra, valor in opcoes
        )

    def transporte_desvia(self, texto):
        """O -e do rsync (ou RSYNC_RSH): só um ssh sem opção de desvio deixa o destino como escrito."""
        instrucoes = _separar(texto, False)
        palavras = instrucoes[0].palavras if instrucoes and not isinstance(instrucoes[0], list) else []
        if not palavras or _nome(palavras[0]) != "ssh":
            return True
        opcoes = self.ler_opcoes(palavras[1:], _SSH_COM_VALOR)[0]
        return self.desvia("ssh", opcoes) or any(letra == "l" for letra, _ in opcoes)

    @staticmethod
    def parte_remota(argumento):
        """(máquina, caminho) de um argumento de scp ou rsync que aponta para outra máquina, ou None."""
        uri = re.match(r"(?:scp|rsync)://([^/]+)(?:/(.*))?$", argumento)
        if uri:  # na URI, "maquina/x" é relativo; "maquina//x" é absoluto
            return uri[1], uri[2] or "."
        nome = r"[^/\\:]{2,}" if os.name == "nt" else r"[^/\\:-][^/\\:]*"  # no Windows, "c:" é o disco
        achado = re.match(rf"({nome}|[^/\\]*\[[^\]]+\]):(.*)$", argumento, re.DOTALL)
        return (achado[1], achado[2].lstrip(":") or ".") if achado else None

    def copia_remota(self, nome, argumentos, opcoes, soltos, destino, estado):
        """scp e rsync: o que o ssh deles roda aqui e o que acontece nos servidores. Devolve True se o
        destino não é um arquivo desta pasta (já foi examinado)."""
        desviado, rsync_path = False, []
        if nome == "scp":
            desviado = self.opcoes_ssh(nome, opcoes, estado)[0]
        else:
            rsync_path = _valores(opcoes, "rsync-path")
            transportes = _valores(opcoes, "e", "rsh") or [v for v in [estado.variaveis.get("RSYNC_RSH")] if v]
            for transporte in transportes:
                self.comando(transporte, estado.copia(), False)
                desviado = desviado or self.transporte_desvia(transporte)
        apaga_origem = nome == "rsync" and "--remove-source-files" in argumentos
        for origem in soltos:
            partes = self.parte_remota(origem)
            if not partes:
                continue
            self.segredo_remoto(partes[1])
            servidor = _Estado.no_servidor(partes[0])
            for comando_la in rsync_path:
                self.comando(comando_la, servidor.copia(), False)
            if apaga_origem:
                self.escreve_remoto(partes[1], servidor)
                self.destrutivo(f"rsync apagando arquivos em '{partes[0]}'")
        partes = self.parte_remota(destino)
        if not partes:
            return False
        maquina, caminho = partes
        self.segredo_remoto(caminho)
        if not estado.remoto and _esta_maquina(_host(maquina)):  # relativo: parte da pasta pessoal
            self.grava(caminho if caminho.startswith(("/", "~", "$")) else "~/" + caminho, estado, False)
            if not desviado:
                return True
        servidor = _Estado.no_servidor(maquina)
        for comando_la in rsync_path:
            self.comando(comando_la, servidor.copia(), False)
        self.grava(caminho, servidor, False)
        if nome == "rsync" and any(a.startswith("--delete") or a in ("--del", "--remove-source-files") for a in argumentos):
            self.destrutivo(f"rsync apagando arquivos em '{maquina}'")
        return True

    @staticmethod
    def apos_opcoes(argumentos, com_valor):
        argumentos = list(argumentos)
        while argumentos and argumentos[0].startswith("-"):
            opcao = argumentos.pop(0)
            if len(opcao) == 2 and opcao[1] in com_valor and argumentos:
                argumentos.pop(0)
        return argumentos

    def powershell(self, argumentos, entrada, estado):
        com_valor = ("executionpolicy", "version", "windowstyle", "inputformat", "outputformat", "configurationname",
                     "workingdirectory", "ep", "wd")
        texto, fila = None, list(argumentos)
        while fila:
            a = fila.pop(0)
            opcao = a[1:].lower() if a[:1] in ("-", "/") else None
            if opcao is None:
                texto = " ".join([a] + fila)
                break
            if opcao == "ec" or (opcao and "encodedcommand".startswith(opcao)):
                _bloquear("comando codificado (-EncodedCommand) esconde o que faz: escreva-o por extenso.")
            if opcao and "command".startswith(opcao):
                texto = " ".join(fila)
                break
            if opcao and "file".startswith(opcao):
                return
            if opcao and any(v.startswith(opcao) for v in com_valor) and fila:
                fila.pop(0)
        if texto in (None, "-"):
            texto = entrada
        if texto:
            self.comando(texto, estado.copia(), True)

    def git(self, argumentos, estado):
        fila = list(argumentos)
        while fila and fila[0].startswith("-"):
            opcao = fila.pop(0)
            if opcao in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--exec-path") and fila:
                valor = fila.pop(0)
                if re.match(r"core\.hookspath\b", valor, re.IGNORECASE):
                    self.destrutivo("trocar core.hooksPath no comando")
                elif opcao == "-c" and re.match(r"alias\.[^=]+=!", valor):
                    self.comando(valor.partition("=!")[2], estado.copia(), False)
        if not fila:
            return
        sub, resto = fila[0], fila[1:]
        curtas = {"commit": "mFCct", "config": "f", "merge": "mFsX", "tag": "mFu", "push": "o", "clean": "e", "branch": "u"}.get(sub, "")
        longas = {"commit": ("message", "file", "author", "date", "reuse-message", "reedit-message", "template", "trailer",
                             "fixup", "squash", "cleanup"), "push": ("repo", "push-option"),
                  "config": ("file", "blob", "type", "default", "comment", "value"), "merge": ("message", "file")}.get(sub, ())
        opcoes, soltos = _opcoes(resto, curtas, longas, "uS" if sub == "commit" else "")

        if _tem(opcoes, "no-verify") or (sub == "commit" and _tem(opcoes, "n")):
            _bloquear("--no-verify (ou git commit -n) pula os hooks de git ([R-PROTEGIDOS]).")
        if sub in ("add", "stage") and (_tem(opcoes, "A", "all") or any(s in (".", "./", ":/", ".\\") for s in soltos)):
            _bloquear("git add -A/--all/. pode levar segredo ou dado real ao commit: use git add <arquivo> ([R-PROTEGIDOS]).")
        if sub == "commit" and _tem(opcoes, "a", "all"):
            _bloquear("git commit -a pula a escolha dos arquivos: use git add <arquivo> ([R-PROTEGIDOS]).")
        if sub == "push":
            if _tem(opcoes, "f", "force", "force-with-lease", "force-if-includes"):
                self.destrutivo("git push --force")
            if _tem(opcoes, "d", "delete", "mirror", "prune") or any(s[:1] in (":", "+") for s in soltos):
                self.destrutivo("apagar ou forçar branch remota")
        elif sub == "reset" and _tem(opcoes, "hard"):
            self.destrutivo("git reset --hard")
        elif sub == "clean" and _tem(opcoes, "f", "force"):
            self.destrutivo("git clean -f")
        elif sub == "branch" and (_tem(opcoes, "D") or (_tem(opcoes, "d", "delete") and _tem(opcoes, "f", "force"))):
            self.destrutivo("git branch -D")
        elif sub in ("rm", "mv"):
            for alvo in soltos if sub == "rm" else soltos[:-1]:
                self.apaga(alvo, estado, False)
            if sub == "mv" and soltos:
                self.grava(soltos[-1], estado, False)
        elif sub in ("submodule", "bisect", "rebase", "filter-branch"):  # podem executar outro comando
            self.rede(" ".join(resto), estado)
        elif sub == "config":
            acao = soltos.pop(0) if soltos and soltos[0] in ("get", "set", "unset", "list", "edit") else ""
            if soltos and soltos[0].lower() == "core.hookspath":
                le = acao == "get" or _tem(opcoes, "get", "get-all") or (len(soltos) == 1 and not acao)
                if not le or _tem(opcoes, "unset", "unset-all", "add", "replace-all"):
                    self.destrutivo("mudar core.hooksPath")

    def cmdlet(self, nome, argumentos, estado, original):
        """Cmdlets que gravam ou apagam. Devolve False se o nome não é um deles."""
        nomeados, soltos = _parametros_powershell(argumentos)
        if nome in ("invoke-webrequest", "invoke-restmethod"):
            destino = _nomeado(nomeados, "outfile")
            if destino:
                self.grava(destino, estado, True)
            return "." not in original and _nome(original) not in ("curl", "wget")  # curl.exe é o curl de verdade
        if nome in ("remove-item", "rename-item"):
            origem = _nomeado(nomeados, *_PS_ORIGEM)
            alvos = [origem] if origem else soltos if nome == "remove-item" else soltos[:1]
            for alvo in alvos:
                for item in alvo.itens:
                    self.apaga(item, estado, True)
            if nome == "remove-item" and any(n in ("/s", "rf", "fr") or "recurse".startswith(n) for n in nomeados):
                self.destrutivo("apagar pasta inteira")
            return True
        if nome not in _PS_GRAVA:
            return False
        if nome == "tee-object" and "variable" in nomeados:
            return True
        origem = _nomeado(nomeados, *_PS_ORIGEM)
        if _PS_GRAVA[nome]:
            destino = _nomeado(nomeados, "destination")
            if not origem and soltos:
                origem = soltos.pop(0)
        else:
            destino = origem
        if not destino and soltos:
            destino = soltos[0]
        destinos = list(destino.itens) if destino else [None]
        if nome == "new-item" and nomeados.get("name"):
            destinos = [f"{d or '.'}/{nomeados['name']}" for d in destinos]
        for d in destinos:
            self.grava(d, estado, True)
        if _PS_GRAVA[nome] and origem:
            for d in destinos:
                self.copia_para(d, origem.itens, estado, True)
            if nome == "move-item":
                for item in origem.itens:
                    self.apaga(item, estado, True)
        return True

    def gravadores(self, nome, argumentos, estado, powershell):
        if nome in _GRAVA_NO_ULTIMO:
            opcoes, soltos = _opcoes(argumentos, *_GRAVA_NO_ULTIMO[nome])
            destino = next(iter(_valores(opcoes, "t", "target-directory")), None) if nome not in ("rsync", "scp") else None
            if nome == "install" and _tem(opcoes, "d", "directory"):
                for alvo in soltos:
                    self.grava(alvo, estado, powershell)
                return
            if destino is None and len(soltos) > 1:
                destino = soltos.pop()
            if nome == "mv":
                for origem in soltos:
                    self.apaga(origem, estado, powershell)
            if nome in ("rsync", "scp"):
                if destino is None:
                    self.copia_remota(nome, argumentos, opcoes, soltos, "", estado)
                    return
                if self.copia_remota(nome, argumentos, opcoes, soltos, destino, estado):
                    return
            if destino is None:
                return
            self.grava(destino, estado, powershell)
            self.copia_para(destino, soltos, estado, powershell)
        elif nome in _GRAVA_EM_TODOS:
            for alvo in _opcoes(argumentos, *_GRAVA_EM_TODOS[nome])[1]:
                self.grava(alvo, estado, powershell)
        elif nome == "sed":
            opcoes, soltos = _opcoes([a for a in argumentos if not re.match(r"-[nErsz]*i|--in-place", a)], "efl", ("expression", "file"))
            if len(argumentos) != len([a for a in argumentos if not re.match(r"-[nErsz]*i|--in-place", a)]):
                for alvo in soltos if _tem(opcoes, "e", "f", "expression", "file") else soltos[1:]:
                    self.grava(alvo, estado, powershell)
        elif nome == "curl":
            opcoes, _ = _opcoes(argumentos, "oHdXuAebcFTxmwKECYyzrQPt", ("output", "output-dir"))
            for alvo in _valores(opcoes, "o", "output", "output-dir"):
                if alvo != "-":
                    self.grava(alvo, estado, powershell)
            if _tem(opcoes, "O", "remote-name") and not _valores(opcoes, "output-dir"):
                self.grava(".", estado, powershell)
        elif nome == "wget":
            opcoes, soltos = _opcoes(argumentos, "OPoaeUtTwQlARDIXiB", ("output-document", "directory-prefix", "output-file"))
            alvos = _valores(opcoes, "O", "P", "o", "a", "output-document", "directory-prefix", "output-file")
            for alvo in alvos or (["."] if soltos else []):
                if alvo != "-":
                    self.grava(alvo, estado, powershell)
        elif nome in ("rm", "unlink", "rmdir", "shred"):
            opcoes, soltos = _opcoes(argumentos)
            for alvo in soltos:
                self.apaga(alvo, estado, powershell)
            if _tem(opcoes, "r", "R", "recursive") and _tem(opcoes, "f", "force"):
                self.destrutivo("rm recursivo forçado")
        elif nome == "dd":
            for a in argumentos:
                if a.startswith("if="):
                    self.le_palavra(_palavra([a[3:]]), estado, powershell)
                elif a.startswith("of="):
                    self.destrutivo("dd gravando em dispositivo ou arquivo")

    def perigosos(self, nome, argumentos, entrada):
        soltos = [a for a in argumentos if not a.startswith("-")]
        if (nome == "systemctl" and soltos and soltos[0] in ("restart", "stop", "disable", "mask", "kill")) \
                or nome in ("stop-service", "restart-service"):
            self.destrutivo("parar/reiniciar serviço")
        elif nome in ("reboot", "shutdown", "poweroff", "halt", "restart-computer", "stop-computer", "format-volume", "clear-disk") \
                or nome.startswith("mkfs"):
            self.destrutivo("reiniciar/desligar/formatar")
        if nome in _BANCOS and re.search(
            r"\b(?:DROP|TRUNCATE)\s+(?:TABLE|DATABASE|SCHEMA)\b", " ".join(argumentos) + "\n" + entrada, re.IGNORECASE
        ):
            self.destrutivo("apagar tabela/banco")


# --- Entrada de cada agente -----------------------------------------------
# Caminhos que um apply_patch cria, altera, apaga ou para onde move.
_PATCH_ARQUIVO = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$", re.MULTILINE)
# Nome do parâmetro, sem maiúsculas nem "_", nos cinco agentes.
_COMANDO = ("command", "commandline")
_CAMINHO = ("filepath", "path", "notebookpath", "absolutepath", "targetfile")
_FILTRO = ("glob", "include", "includes", "includepattern")
_PASTA = ("cwd", "workdir")
_GRAVA = re.compile(r"write|edit|create|replace|insert|delete|move|rename|patch", re.IGNORECASE)


def _ler_entrada():
    """Devolve (ferramenta, parâmetros, pasta atual), seja qual for o formato do agente."""
    global _agente
    entrada = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
    if _agente == "claude" and "toolName" in entrada:
        _agente = "copilot"  # o Copilot CLI também lê os hooks de .claude/settings.json
    chamada = entrada.get("toolCall") or {}
    ferramenta = entrada.get("tool_name") or entrada.get("toolName") or entrada.get("tool") or chamada.get("name")
    if not ferramenta:
        raise ValueError("a entrada não diz qual é a ferramenta")
    parametros = entrada.get("tool_input") or entrada.get("toolArgs") or entrada.get("input") or chamada.get("args") or {}
    if isinstance(parametros, str):
        try:
            parametros = json.loads(parametros)
        except json.JSONDecodeError:
            parametros = {"command": parametros}  # texto puro: o patch do apply_patch
    parametros = {nome.replace("_", "").lower(): valor for nome, valor in parametros.items()}
    cwd = entrada.get("cwd") or _RAIZ
    for nome in _PASTA:
        if parametros.get(nome):
            cwd = _absoluto(parametros[nome], cwd)
    return ferramenta, parametros, cwd


def _usa_powershell(ferramenta):
    if _agente == "copilot":
        return "powershell" in ferramenta.lower()
    return _agente in ("codex", "agy") and _SHELL_E_POWERSHELL


def main():
    global _agente
    # Os agentes falam UTF-8; no Windows o padrão é cp1252, e o hook quebraria em caracteres como "Á".
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    _agente = sys.argv[1] if len(sys.argv) > 1 else ""
    if _agente not in _AGENTES:
        raise ValueError(f"agente desconhecido: {_agente!r}")
    ferramenta, parametros, cwd = _ler_entrada()
    exame = _Exame(_carregar_protegidos())

    if _agente == "claude" and ferramenta == "PowerShell":
        _bloquear("no Claude Code, use a ferramenta Bash em vez da PowerShell ([R-PROTEGIDOS], [R-FORA-DO-REPO]).")

    patches = [v for v in parametros.values() if isinstance(v, str) and "*** Begin Patch" in v]
    if patches and not any(parametros.get(nome) for nome in _CAMINHO) and re.search("patch|edit", ferramenta, re.IGNORECASE):
        for caminho in _PATCH_ARQUIVO.findall(patches[0]):
            exame.arquivo(caminho, cwd, True)
    else:
        for nome in _COMANDO + (("input",) if "shell" in ferramenta or "bash" in ferramenta else ()):
            if parametros.get(nome):
                texto, powershell = parametros[nome], _usa_powershell(ferramenta)
                exame.chamada = _chamada_simples(texto, powershell)
                exame.entrada_por_fora = "|" in texto or "<" in texto
                antes = len(exame.confirmar)
                exame.comando(texto, _Estado(cwd), powershell)
                # Linha "comando": só as confirmações saem; o que bloqueia já bloqueou.
                forma = exame.chamada
                if (forma and forma[0] == "ssh" and not _esta_maquina(_host(forma[1]))
                        and (forma[1], forma[2]) in _excecoes()[1]):
                    del exame.confirmar[antes:]
                exame.chamada = None
        # Ferramenta MCP que executa código: como um python -c. A javascript_tool do Chrome o manda em "text".
        codigo = parametros.get("text" if ferramenta.endswith("javascript_tool") else "code")
        if isinstance(codigo, str):
            exame.programa(codigo, _Estado(cwd))
        for nome in _CAMINHO:
            if parametros.get(nome):
                exame.arquivo(parametros[nome], cwd, bool(_GRAVA.search(ferramenta)))
        for nome in _FILTRO:
            valor = parametros.get(nome)
            if valor:
                exame.busca(" ".join(valor) if isinstance(valor, list) else valor)
    exame.concluir()

    if _agente == "agy":
        print('{"decision": "allow"}')


if __name__ == "__main__":
    try:
        main()
    except Exception as erro:  # sairia com código 1, que não bloqueia: a ação passaria sem checagem
        _bloquear(f"o próprio hook falhou ({type(erro).__name__}: {erro}). Mostre esta mensagem ao usuário.")
