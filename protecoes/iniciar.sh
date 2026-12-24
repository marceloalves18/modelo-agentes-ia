#!/bin/sh
# Chama o guarda.py com o Python que houver nesta máquina. Uso: iniciar.sh <agente>
#
# Os agentes chamam por um alias do git, que está no PATH em qualquer sistema e traz o próprio sh:
#   git -c "alias.guarda=!sh protecoes/iniciar.sh <agente> || exit 2" guarda
# (o "|| exit 2" nega mesmo que este arquivo suma; no agy, no lugar dele, a resposta em JSON)
# Assim funciona igual em sh, PowerShell e cmd.exe, e sempre a partir da raiz do repositório.
#
# Sem Python, ou se o guarda.py nem rodar, a ação é negada: hook que falha não pode liberar.
agente="$1"

negar() {
    if [ "$agente" = agy ]; then   # o agy só entende JSON; código de erro, para ele, libera
        printf '{"decision": "deny", "reason": "%s"}\n' "$1"
        exit 0
    fi
    echo "$1" >&2
    exit 2
}

pasta="$(dirname "$0")"
for python in python3 python py; do
    # No Windows, "python3" pode ser só o atalho da Microsoft Store: por isso executa, em vez de só procurar.
    "$python" -c 'import sys; sys.exit(sys.version_info < (3, 8))' < /dev/null > /dev/null 2>&1 || continue
    "$python" "$pasta/guarda.py" "$@"
    codigo=$?
    # 2 é bloqueio, menos no agy: lá o guarda.py responde sempre com 0 (e o Python sai com 2 se o arquivo sumir).
    if [ "$codigo" -ne 0 ] && { [ "$codigo" -ne 2 ] || [ "$agente" = agy ]; }; then
        negar "Bloqueado pelo hook do projeto: o guarda.py nao rodou (codigo $codigo). Mostre esta mensagem ao usuario."
    fi
    exit "$codigo"
done
negar "Bloqueado pelo hook do projeto: Python 3.8 ou mais novo nao encontrado. Peca ao usuario para rodar scripts/preparar.sh."
