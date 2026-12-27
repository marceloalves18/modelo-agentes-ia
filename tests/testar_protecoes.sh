#!/usr/bin/env bash
# Testes das proteções do projeto ([R-REGRESSAO], [R-VERIFICAR]): pre-commit,
# scripts/verificar.sh, scripts/preparar.sh e hooks dos agentes (a lista comum aos cinco: testar_guarda.py).
#
# Roda numa cópia descartável, só com os arquivos de proteção e com uma lista
# de caminhos protegidos própria do teste: testa o mecanismo, não a lista do
# projeto. Chamado pelo scripts/verificar.sh; também roda sozinho.
set -uo pipefail

RAIZ="$(git rev-parse --show-toplevel)" || exit 1
# O mesmo critério do protecoes/iniciar.sh: nem toda máquina tem o comando "python3".
PYTHON=""
for candidato in python3 python py; do
    if "$candidato" -c 'import sys; sys.exit(sys.version_info < (3, 8))' < /dev/null > /dev/null 2>&1; then
        PYTHON="$candidato"
        break
    fi
done
[[ -n "$PYTHON" ]] || { echo "✗ Python 3.8 ou mais novo não encontrado: rode scripts/preparar.sh" >&2; exit 1; }
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
REPO="$TMP/repo"

for arquivo in scripts/verificar.sh scripts/comparar-modelo.sh scripts/preparar.sh .githooks/pre-commit \
    protecoes/iniciar.sh protecoes/guarda.py protecoes/sessao.sh; do
    mkdir -p "$REPO/$(dirname "$arquivo")"
    cp "$RAIZ/$arquivo" "$REPO/$arquivo"
done
# "permitido" fica por último de propósito: tem que valer antes do segredo
# independentemente da ordem das linhas.
cat > "$REPO/.caminhos-protegidos" << 'EOF'
segredo .env
segredo .env.*
segredo auth.json
segredo credentials/*
dado    *.xlsx
permitido .env.exemplo
EOF

cd "$REPO" || exit 1
git init -q -b main
git config user.email teste@exemplo.invalid
git config user.name teste
git config core.hooksPath .githooks
export DENTRO_DO_TESTE=1   # o verificar.sh da cópia não chama estes testes de novo
REPOSITORIO_CI="${GITHUB_REPOSITORY:-}"
unset GITHUB_REPOSITORY    # no GitHub Actions do modelo, a cópia se passaria pelo próprio modelo
unset VERIFICAR_SEM_TESTES_DO_PROJETO   # a CI de um projeto a define; os casos de venv/ não podem herdar
git add .caminhos-protegidos scripts .githooks protecoes
git commit -q -m base > /dev/null 2>&1 || { echo "✗ commit base falhou" >&2; exit 1; }

total=0
falhas=0
confere() {
    local descricao="$1" esperado="$2" obtido="$3"
    total=$((total + 1))
    if [[ "$esperado" != "$obtido" ]]; then
        echo "✗ $descricao: esperado '$esperado', obtido '$obtido'" >&2
        falhas=$((falhas + 1))
    fi
}

# "sim" se a saída do comando contém o texto. Guarda a saída antes de procurar:
# com pipefail, "cmd | grep -q" daria falso negativo quando o grep fecha o pipe cedo.
contem() {
    local texto="$1" saida
    shift
    saida="$("$@" 2>&1)"
    [[ "$saida" == *"$texto"* ]] && echo sim || echo não
}

# Commit com o que estiver no stage; desfaz o stage e os arquivos novos depois.
tentar_commit() {
    local resultado=bloqueia
    if "$@" git commit -q -m teste > "$TMP/saida" 2>&1; then
        resultado=passa
    fi
    git reset -q
    git clean -fdq
    echo "$resultado"
}

token_falso() {
    # Gerado na hora: um token literal neste arquivo seria achado pelo próprio gitleaks.
    printf 'ghp_%s' "$(LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 36)"
}

# --- Workflow do modelo ---------------------------------------------------
# Só no próprio modelo: o projeto derivado pode ter CI própria.
confere_workflow() { # <raiz> <repositório na CI>
    local nome
    [[ "$2" =~ /modelo-(agentes|projeto)-ia$ ]] \
        || git -C "$1" remote get-url origin 2> /dev/null | grep -qE '/modelo-(agentes|projeto)-ia(\.git)?$' \
        || return 0
    for nome in modelo-agentes-ia modelo-projeto-ia; do
        confere "o workflow testa o Windows em $nome" sim "$(grep -qF "endsWith(github.repository, '/$nome')" "$1/.github/workflows/verificar.yml" 2> /dev/null && echo sim || echo não)"
    done
}

# --- Finais de linha (.gitattributes) ------------------------------------
# Script com CRLF quebra no bash: no Windows o git converteria sem o .gitattributes.
# AGENTS.md e CONTEXT.md também: os limites são em bytes, e o CRLF soma 1 por linha.
for script in scripts/verificar.sh scripts/preparar.sh .githooks/pre-commit protecoes/iniciar.sh protecoes/guarda.py \
    protecoes/sessao.sh .opencode/plugins/guarda.ts tests/testar_protecoes.sh AGENTS.md CONTEXT.md \
    .claude/settings.json .codex/hooks.json .agents/hooks.json .github/hooks/guarda.json; do
    confere "eol=lf em $script" lf "$(git -C "$RAIZ" check-attr eol -- "$script" | awk '{print $NF}')"
done

# As regras valem só para os arquivos das proteções: um .json ou .ts do projeto versionado
# em CRLF apareceria modificado sem mudança nenhuma.
for dado in exemplo-do-projeto/dados.json exemplo-do-projeto/modulo.ts; do
    confere "sem eol imposto em $dado" unspecified "$(git -C "$RAIZ" check-attr eol -- "$dado" | awk '{print $NF}')"
done

# --- pre-commit e verificar.sh --staged -----------------------------------
echo ok > nota.txt && git add nota.txt
confere "commit de arquivo comum" passa "$(tentar_commit env)"

echo X=1 > .env && git add -f .env
confere "segredo .env (forçado com -f)" bloqueia "$(tentar_commit env)"

echo X=1 > .env.local && git add -f .env.local
confere "segredo por padrão (.env.*)" bloqueia "$(tentar_commit env)"

echo X= > .env.exemplo && git add .env.exemplo
confere "permitido vence segredo (.env.exemplo)" passa "$(tentar_commit env)"

mkdir -p sub && echo '{}' > sub/auth.json && git add sub/auth.json
confere "segredo pelo nome em subpasta" bloqueia "$(tentar_commit env)"

mkdir -p credentials && echo k > credentials/chave && git add credentials/chave
confere "segredo por pasta (credentials/*)" bloqueia "$(tentar_commit env)"

echo p > planilha.xlsx && git add planilha.xlsx
confere "dado sem autorização" bloqueia "$(tentar_commit env)"

echo p > planilha.xlsx && git add planilha.xlsx
confere "dado com PERMITIR_DADOS=1" passa "$(tentar_commit env PERMITIR_DADOS=1)"

head -c 24000 /dev/zero | tr '\0' 'a' > AGENTS.md && git add AGENTS.md
confere "AGENTS.md com 24.000 bytes" passa "$(tentar_commit env)"
git reset -q --hard HEAD~1

head -c 24001 /dev/zero | tr '\0' 'a' > AGENTS.md && git add AGENTS.md
confere "AGENTS.md acima de 24.000 bytes" bloqueia "$(tentar_commit env)"

head -c 20481 /dev/zero | tr '\0' 'a' > CONTEXT.md && git add CONTEXT.md
confere "CONTEXT.md acima de 20 KB" bloqueia "$(tentar_commit env)"

# --- Aviso de modelo não preenchido --------------------------------------
printf '# AGENTS.md\n<!-- PREENCHER: algo -->\n' > AGENTS.md
confere "avisa PREENCHER pendente" sim "$(contem 'por preencher' scripts/verificar.sh --staged)"
git remote add origin https://github.com/alguem/modelo-projeto-ia.git
confere "no próprio modelo não avisa PREENCHER" não "$(contem 'por preencher' scripts/verificar.sh --staged)"
git remote remove origin
confere "no GitHub Actions do modelo não avisa PREENCHER" não "$(GITHUB_REPOSITORY=alguem/modelo-projeto-ia contem 'por preencher' scripts/verificar.sh --staged)"
git remote add origin https://github.com/alguem/modelo-agentes-ia.git
confere "no modelo com o nome público não avisa PREENCHER" não "$(contem 'por preencher' scripts/verificar.sh --staged)"
git remote remove origin
confere "no GitHub Actions do modelo público não avisa PREENCHER" não "$(GITHUB_REPOSITORY=alguem/modelo-agentes-ia contem 'por preencher' scripts/verificar.sh --staged)"
confere_workflow "$RAIZ" "$REPOSITORIO_CI"
# Projeto derivado com CI própria não traz o workflow; no modelo, apagá-lo tem que ser acusado.
git init -q "$TMP/derivado"
git init -q "$TMP/sem-workflow" && git -C "$TMP/sem-workflow" remote add origin https://github.com/alguem/modelo-agentes-ia.git
contagem() { # <raiz> <repositório na CI>: "casos falhas"
    (total=0 falhas=0; confere_workflow "$1" "$2" > /dev/null 2>&1; echo "$total $falhas")
}
confere "projeto derivado sem o workflow: nenhum caso" "0 0" "$(contagem "$TMP/derivado" alguem/projeto)"
confere "modelo sem o workflow: acusa" "2 2" "$(contagem "$TMP/sem-workflow" "")"
confere "modelo na CI, sem o workflow: acusa" "2 2" "$(contagem "$TMP/derivado" alguem/modelo-agentes-ia)"
rm -f AGENTS.md
confere "sem marcações não avisa PREENCHER" não "$(contem 'por preencher' scripts/verificar.sh --staged)"

# --- gitleaks: ausente, antigo e atual ------------------------------------
path_sem_gitleaks="$(
    IFS=:
    for dir in $PATH; do
        [[ -x "$dir/gitleaks" ]] || printf '%s:' "$dir"
    done
)"
mkdir -p "$TMP/antigo"
printf '#!/bin/sh\necho 8.16.0\n' > "$TMP/antigo/gitleaks"
chmod +x "$TMP/antigo/gitleaks"

token_falso > vaza.py && git add vaza.py
confere "sem gitleaks: token passa" passa "$(tentar_commit env PATH="$path_sem_gitleaks")"
confere "sem gitleaks: avisa" sim "$(grep -q 'gitleaks não instalado' "$TMP/saida" && echo sim || echo não)"

token_falso > vaza.py && git add vaza.py
confere "gitleaks 8.16: token passa" passa "$(tentar_commit env PATH="$TMP/antigo:$path_sem_gitleaks")"
confere "gitleaks 8.16: avisa versão antiga" sim "$(grep -q 'é antigo' "$TMP/saida" && echo sim || echo não)"

gitleaks_versao="$(gitleaks version 2> /dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)"
if [[ -n "$gitleaks_versao" && "$(printf '%s\n' 8.19.0 "$gitleaks_versao" | sort -V | head -1)" == "8.19.0" ]]; then
    token_falso > vaza.py && git add vaza.py
    confere "gitleaks $gitleaks_versao: token no stage" bloqueia "$(tentar_commit env)"

    token_falso > vaza.py && git add vaza.py && git commit -q --no-verify -m vazou
    resultado=bloqueia
    scripts/verificar.sh > /dev/null 2>&1 && resultado=passa
    confere "gitleaks $gitleaks_versao: token no histórico (--no-verify)" bloqueia "$resultado"
    git reset -q --hard HEAD~1
else
    echo "⚠ testes com gitleaks real pulados: gitleaks ≥ 8.19 não instalado ([R-SETUP])." >&2
fi

# --- verificar.sh completo: projeto Python sem venv é falha, não aviso -----
# Um testar_protecoes.sh de mentira na cópia evita a recursão; a cópia não tem venv/.
mkdir -p tests
printf '#!/usr/bin/env bash\nexit 0\n' > tests/testar_protecoes.sh
chmod +x tests/testar_protecoes.sh
confere "verificar.sh sem requirements.txt não exige venv" não "$(unset DENTRO_DO_TESTE; contem 'venv/ ausente' scripts/verificar.sh)"
touch requirements.txt
confere "verificar.sh com requirements.txt e sem venv avisa" sim "$(unset DENTRO_DO_TESTE; contem 'venv/ ausente' scripts/verificar.sh)"
resultado=passa
saida="$(env -u DENTRO_DO_TESTE scripts/verificar.sh 2>&1)" || resultado=falha
[[ "$saida" == *"venv/ ausente"* ]] || resultado="sem a mensagem"
confere "verificar.sh com requirements.txt e sem venv sai com erro e diz por quê" falha "$resultado"
# Só a mensagem: o histórico desta cópia tem os tokens falsos, e o gitleaks o reprova.
confere "sem testes do projeto: não exige venv" não "$(unset DENTRO_DO_TESTE; VERIFICAR_SEM_TESTES_DO_PROJETO=1 contem 'venv/ ausente' scripts/verificar.sh)"
rm -f requirements.txt

# --- scripts/verificar-projeto.sh (ponto de extensão do projeto) ----------
confere "sem verificar-projeto.sh, avisa que não há teste do projeto" sim "$(unset DENTRO_DO_TESTE; contem 'nenhum teste do projeto' scripts/verificar.sh)"
printf 'echo "projeto:$1:${VERIFICAR_SEM_TESTES_DO_PROJETO:-}"\n' > scripts/verificar-projeto.sh
confere "verificar-projeto.sh roda no modo completo" sim "$(unset DENTRO_DO_TESTE; contem 'projeto:completo:' scripts/verificar.sh)"
confere "verificar-projeto.sh roda no modo staged" sim "$(contem 'projeto:staged:' scripts/verificar.sh --staged)"
confere "verificar-projeto.sh roda e recebe a variável" sim "$(unset DENTRO_DO_TESTE; VERIFICAR_SEM_TESTES_DO_PROJETO=1 contem 'projeto:completo:1' scripts/verificar.sh)"
echo 'exit 1' > scripts/verificar-projeto.sh
confere "falha do verificar-projeto.sh derruba a verificação" falha "$(scripts/verificar.sh --staged > /dev/null 2>&1 && echo passa || echo falha)"
rm -f scripts/verificar-projeto.sh
touch pyproject.toml
confere "verificar.sh só com pyproject.toml não exige venv" não "$(unset DENTRO_DO_TESTE; contem 'venv/ ausente' scripts/verificar.sh)"
rm -rf tests pyproject.toml

# --- Hook PreToolUse do Claude (guarda.py) --------------------------------
export CLAUDE_PROJECT_DIR="$REPO"
rascunho="$("$PYTHON" -c 'import tempfile; print(tempfile.gettempdir())')/claude-teste/rascunho.txt"

hook() {
    local saida codigo
    saida="$("$PYTHON" protecoes/guarda.py claude 2>&1)"
    codigo=$?
    if (( codigo == 2 )); then
        echo bloqueia
    elif [[ "$saida" == *'"ask"'* ]]; then
        echo pergunta
    else
        echo libera
    fi
}
arquivo() {
    "$PYTHON" -c 'import json, sys; print(json.dumps({"tool_name": sys.argv[1], "cwd": sys.argv[2], "tool_input": {"file_path": sys.argv[3]}}))' "$1" "$REPO" "$2" | hook
}
bash_cmd() {
    "$PYTHON" -c 'import json, sys; print(json.dumps({"tool_name": "Bash", "cwd": sys.argv[1], "tool_input": {"command": sys.argv[2]}}))' "$REPO" "$1" | hook
}

confere "Write dentro do repo" libera "$(arquivo Write "$REPO/docs/x.md")"
confere "Write em ~/.claude/plans" bloqueia "$(arquivo Write "$HOME/.claude/plans/p.md")"
confere "Write na memória do Claude" bloqueia "$(arquivo Write "$HOME/.claude/projects/p/memory/m.md")"
confere "Write fora do repo (relativo)" bloqueia "$(arquivo Write ../fora.md)"
confere "Write no rascunho do agente" libera "$(arquivo Write "$rascunho")"
confere "Read de segredo" bloqueia "$(arquivo Read "$REPO/.env")"
confere "Read de segredo em subpasta" bloqueia "$(arquivo Read sub/auth.json)"
confere "Read de dado" libera "$(arquivo Read planilha.xlsx)"
confere "Read de permitido (.env.exemplo)" libera "$(arquivo Read .env.exemplo)"
confere "Read de segredo por padrão (.env.local)" bloqueia "$(arquivo Read .env.local)"
confere "Edit em .githooks/pre-commit" pergunta "$(arquivo Edit "$REPO/.githooks/pre-commit")"
confere "Edit em .caminhos-protegidos" pergunta "$(arquivo Edit .caminhos-protegidos)"
confere "Edit em .codex/hooks.json" pergunta "$(arquivo Edit .codex/hooks.json)"

confere "git add -A" bloqueia "$(bash_cmd 'git add -A')"
confere "git add ." bloqueia "$(bash_cmd 'git add . && git status')"
confere "git add --all" bloqueia "$(bash_cmd 'git add --all')"
confere "git add de arquivos" libera "$(bash_cmd 'git add docs/x.md ./AGENTS.md')"
confere "git commit -am" bloqueia "$(bash_cmd 'git commit -am "msg"')"
confere "git commit -n" bloqueia "$(bash_cmd 'git commit -n -m msg')"
confere "--no-verify" bloqueia "$(bash_cmd 'git push --no-verify origin main')"
confere "commit normal e --amend" libera "$(bash_cmd 'git commit -m "feat(x): adiciona" && git commit --amend --no-edit')"
confere "cat de segredo" bloqueia "$(bash_cmd 'cat .env')"
confere "cat de permitido (.env.exemplo)" libera "$(bash_cmd 'cat .env.exemplo')"
confere "grep em segredo" bloqueia "$(bash_cmd 'grep token ./sub/auth.json')"
confere "bash -c com '>' entre aspas" bloqueia "$(bash_cmd "bash -c 'echo x > ~/nota.md'")"
confere "sh -c com '>' entre aspas duplas" bloqueia "$(bash_cmd 'sh -c "echo x > ~/nota.md"')"
confere "eval com '>' entre aspas" bloqueia "$(bash_cmd 'eval "echo x > ~/nota.md"')"
confere "ssh com '>' entre aspas pede confirmação" pergunta "$(bash_cmd "ssh host 'cat > ~/nota.md'")"
confere "xargs sh -c com '>' entre aspas" bloqueia "$(bash_cmd "ls | xargs sh -c 'echo > ~/nota.md'")"
confere "redirecionar para fora do repo" bloqueia "$(bash_cmd 'echo oi > ~/nota.md')"
confere "tee para fora do repo" bloqueia "$(bash_cmd 'ls | tee /var/tmp/x.txt')"
confere "redirecionar para /dev/null" libera "$(bash_cmd 'ls > /dev/null 2>&1')"
confere "'>' em mensagem entre aspas duplas" libera "$(bash_cmd 'git commit -m "porta: --saida > /var/tmp/saida.txt"')"
confere "'>' e tee entre aspas simples" libera "$(bash_cmd "echo 'x > ~/nota.md | tee /var/tmp/y'")"
confere "redirecionar depois de texto entre aspas" bloqueia "$(bash_cmd 'echo "oi" > ~/nota.md')"
confere "redirecionar para destino entre aspas" bloqueia "$(bash_cmd 'echo oi > "/var/tmp/x.txt"')"
confere "redirecionar dentro de \$( ) entre aspas" bloqueia "$(bash_cmd 'echo "$(ls > ~/nota.md)"')"
confere "redirecionar dentro de crases entre aspas" bloqueia "$(bash_cmd 'echo "`ls > ~/nota.md`"')"
confere "aspas desbalanceadas: examina tudo" bloqueia "$(bash_cmd 'echo "oi > ~/nota.md')"
confere "')' entre aspas simples dentro de \$( )" bloqueia "$(bash_cmd "echo \"\$(echo ')' > ~/nota.md)\"")"
confere "case dentro de \$( ) entre aspas" bloqueia "$(bash_cmd 'echo "$(case a in a) ls > ~/nota.md;; esac)"')"
confere "'>' em mensagem com \$VAR entre aspas" libera "$(bash_cmd 'git commit -m "saida > /var/tmp/saida.txt$RODAPE"')"
confere "rm -rf" pergunta "$(bash_cmd 'rm -rf build')"
confere "rm -fr" pergunta "$(bash_cmd 'rm -fr build')"
confere "rm simples" libera "$(bash_cmd 'rm docs/x.md')"
confere "git push --force" pergunta "$(bash_cmd 'git push --force origin main')"
confere "git push por URL" libera "$(bash_cmd 'git push https://github.com/u/r.git main')"
confere "apagar branch remota" pergunta "$(bash_cmd 'git push origin :velha')"
confere "git reset --hard" pergunta "$(bash_cmd 'git reset --hard HEAD~1')"
confere "mexer no core.hooksPath" pergunta "$(bash_cmd 'git config --unset core.hooksPath')"
confere "systemctl restart" pergunta "$(bash_cmd 'sudo systemctl restart nginx')"
confere "git pull --rebase" libera "$(bash_cmd 'git pull --rebase')"
confere "consultar o core.hooksPath" libera "$(bash_cmd 'git config core.hooksPath')"
confere "consultar o core.hooksPath com --get" libera "$(bash_cmd 'git config --local --get core.hooksPath 2>/dev/null; git status')"
confere "consultar o core.hooksPath dentro de \$( )" libera "$(bash_cmd 'echo "$(git config --get core.hooksPath)"')"
confere "mudar o core.hooksPath" pergunta "$(bash_cmd 'git config core.hooksPath /dev/null')"
confere "mudar o core.hooksPath para vazio" pergunta "$(bash_cmd 'git config core.hooksPath ""')"
confere "mudar o core.hooksPath em minúsculas" pergunta "$(bash_cmd 'git config core.hookspath x')"
confere "mudar o core.hooksPath depois de consultar" pergunta "$(bash_cmd 'git config core.hooksPath; git config core.hooksPath x')"
confere "valor do core.hooksPath depois de redirecionar" pergunta "$(bash_cmd 'git config core.hooksPath 2>/dev/null x')"
confere "valor do core.hooksPath depois de &>" pergunta "$(bash_cmd 'git config core.hooksPath &>/dev/null x')"
confere "/dev/null dentro de \$( )" libera "$(bash_cmd 'x=$(ls 2>/dev/null)')"
confere "/dev/null dentro de \$( ) entre aspas" libera "$(bash_cmd 'echo "$(ls 2>/dev/null)"')"
confere "/dev/null dentro de crases" libera "$(bash_cmd 'x=`ls 2>/dev/null`')"
confere "fora do repo dentro de \$( )" bloqueia "$(bash_cmd 'x=$(ls > ~/nota.md)')"
confere "destino entre aspas com parêntese" bloqueia "$(bash_cmd 'echo x > "/var/tmp/a(1)"')"

confere "/dev/null em \$( ) seguido de texto" libera "$(bash_cmd 'p=$(ls 2>/dev/null)/bin')"

# Pontuação de shell colada ao nome do segredo.
confere "segredo antes de ';'" bloqueia "$(bash_cmd 'cat .env; ls')"
confere "segredo dentro de ( )" bloqueia "$(bash_cmd '(cat .env)')"
confere "segredo dentro de \$( )" bloqueia "$(bash_cmd 'x=$(cat .env)')"
confere "segredo dentro de \$( ) entre aspas" bloqueia "$(bash_cmd 'echo "$(cat .env)"')"
confere "segredo dentro de crases" bloqueia "$(bash_cmd 'x=`cat .env`')"
confere "segredo colado ao '<'" bloqueia "$(bash_cmd 'cat<.env')"
confere "segredo depois de '#'" bloqueia "$(bash_cmd $'echo a#b\ncat .env')"
confere "segredo só citado em mensagem" libera "$(bash_cmd 'git commit -m "documenta o .env (modelo)"')"
confere "Edit em .claude/settings.local.json" pergunta "$(arquivo Edit .claude/settings.local.json)"

# Corpo de heredoc: texto só quando um cat apenas o grava num arquivo, com o marcador entre aspas.
texto=$'use git add -A, leia o .env, rm -rf x e echo > ~/nota.md'
heredoc() { # <primeira linha> [depois do fim]
    bash_cmd "$1"$'\n'"$texto"$'\nFIM'"${2:+$'\n'$2}"
}
confere "heredoc gravado por cat" libera "$(heredoc "cat > docs/x.md <<'FIM'")"
confere "heredoc com o destino depois" libera "$(heredoc 'cat <<"FIM" >> docs/x.md')"
confere "heredoc: destino segredo" bloqueia "$(heredoc "cat > .env <<'FIM'")"
confere "heredoc: destino fora do repo" bloqueia "$(heredoc "cat > ../fora.md <<'FIM'")"
confere "heredoc: destino é proteção" pergunta "$(heredoc "cat > .githooks/pre-commit <<'FIM'")"
confere "heredoc: segredo colado ao marcador" bloqueia "$(heredoc "cat > .env<<'FIM'")"
confere "heredoc: proteção colada ao marcador" pergunta "$(heredoc "cat > scripts/verificar.sh<<'FIM'")"
confere "heredoc: /dev/null colado ao marcador" libera "$(heredoc "cat >/dev/null<<'FIM'")"
confere "heredoc executado por bash" bloqueia "$(heredoc "bash <<'FIM'")"
confere "heredoc passado a sh" bloqueia "$(heredoc "cat <<'FIM' | sh")"
confere "heredoc com marcador sem aspas: só texto" libera "$(heredoc "cat > docs/x.md <<FIM")"
confere "heredoc com marcador sem aspas: \$( ) executa" bloqueia "$(bash_cmd $'cat > docs/x.md <<FIM\n$(cat .env)\nFIM')"
confere "comando depois do heredoc" bloqueia "$(heredoc "cat > docs/x.md <<'FIM'" 'git add -A')"
confere "heredoc fechado antes do fim" bloqueia "$(heredoc "cat > docs/x.md <<'FIM'" $'git add -A\nFIM')"

# O PowerShell escaparia das checagens acima: a ferramenta inteira é bloqueada.
ps_cmd() {
    "$PYTHON" -c 'import json, sys; print(json.dumps({"tool_name": "PowerShell", "cwd": sys.argv[1], "tool_input": {"command": sys.argv[2]}}))' "$REPO" "$1" | hook
}
confere "PowerShell: ler segredo" bloqueia "$(ps_cmd 'Get-Content .env')"
confere "PowerShell: comando comum também" bloqueia "$(ps_cmd 'Get-ChildItem')"

# --- guarda.py no Windows (simulado) --------------------------------------
# Carrega o módulo trocando os caminhos pelos do Windows (ntpath) ou o nome do sistema.
guarda_py() {
    "$PYTHON" -B - "$REPO/protecoes/guarda.py" << PY
import importlib.util, ntpath, os, sys, tempfile, types


def carregar():
    spec = importlib.util.spec_from_file_location("guarda", sys.argv[1])
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


# No Windows a saída padrão é cp1252, e o "não" chegaria diferente ao confere.
sys.stdout.reconfigure(encoding="utf-8")
$1
PY
}
confere "Windows: caminho relativo usa '/'" protecoes/guarda.py "$(guarda_py '
g = carregar()
g.os = types.SimpleNamespace(path=ntpath, sep=ntpath.sep)
g._RAIZ = "C:" + ntpath.sep + "p"
print(g._relativo_ao_repo(ntpath.join(g._RAIZ, "protecoes", "guarda.py")))')"
rascunho_win='
tmp = os.path.realpath(tempfile.gettempdir())
os.name = NOME
g = carregar()
print("sim" if os.path.join(tmp, "claude", "x").startswith(g._TEMP_AGENTE) else "não")'
confere "Windows: pasta claude do temporário é rascunho" sim "$(guarda_py "NOME = 'nt'$rascunho_win")"
confere "fora do Windows: pasta claude do temporário não é rascunho" não "$(guarda_py "NOME = 'posix'$rascunho_win")"
# Aqui o hook roda de verdade: no Windows essa pasta é o rascunho; nos outros sistemas, não.
esperado="$("$PYTHON" -c 'import os; print("libera" if os.name == "nt" else "bloqueia")')"
confere "Write na pasta claude do temporário, conforme o sistema" "$esperado" "$(arquivo Write "$(dirname "$(dirname "$rascunho")")/claude/x.txt")"

# No Git Bash, "/c/..." e "/tmp" não são o que o Python do Windows entende por eles.
git_bash='
g = carregar()
g.os = types.SimpleNamespace(name="nt", path=ntpath, sep=ntpath.sep)
g._RAIZ = r"C:\p"
g._TEMP = r"C:\t"'
confere "Windows: '/c/...' dentro do repo" .env "$(guarda_py "$git_bash
print(g._relativo_ao_repo(g._absoluto('/c/p/.env', g._RAIZ)))")"
confere "Windows: '/tmp' é a pasta temporária" 'C:\t\x' "$(guarda_py "$git_bash
print(g._absoluto('/tmp/x', g._RAIZ))")"
# Com o Git Bash de verdade, o hook inteiro.
if command -v cygpath > /dev/null; then
    misto="$(cygpath -m "$REPO")"
    unidade="${misto%%:*}"
    msys="/${unidade,,}${misto#*:}"
    confere "Git Bash: cat de segredo por '/c/...'" bloqueia "$(bash_cmd "cat $msys/.env")"
    confere "Git Bash: gravar no repo por '/c/...'" libera "$(bash_cmd "echo x > $msys/docs/x.md")"
    confere "Git Bash: gravar no rascunho por '/tmp'" libera "$(bash_cmd 'echo x > /tmp/claude-teste/x.txt')"
fi

# No Windows o Python lê a entrada em cp1252, onde o "Á" em UTF-8 não existe: o hook
# não pode quebrar (código 1 não bloqueia).
entrada_utf8() {
    "$PYTHON" -c 'import json, sys; sys.stdout.buffer.write(json.dumps({"tool_name": "Write", "cwd": sys.argv[1], "tool_input": {"file_path": sys.argv[2], "content": "\u00c1"}}, ensure_ascii=False).encode("utf-8"))' "$REPO" "$1" | PYTHONIOENCODING=cp1252 hook
}
confere "entrada com 'Á' em cp1252: segredo bloqueado" bloqueia "$(entrada_utf8 .env)"
confere "entrada com 'Á' em cp1252: proteção pede confirmação" pergunta "$(entrada_utf8 .caminhos-protegidos)"

# --- Hook PreToolUse do Codex (guarda.py codex) --------------------------
# Sem CLAUDE_PROJECT_DIR: a raiz vem do git, a partir do cwd da sessão.
hook_codex() {
    local cwd="$1" ferramenta="$2" comando="$3" saida codigo
    saida="$(
        "$PYTHON" -c 'import json, sys; print(json.dumps({"tool_name": sys.argv[1], "cwd": sys.argv[2], "turn_id": "t", "tool_input": {"command": sys.argv[3]}}))' "$ferramenta" "$cwd" "$comando" \
            | env -u CLAUDE_PROJECT_DIR "$PYTHON" protecoes/guarda.py codex 2>&1
    )"
    codigo=$?
    if (( codigo == 2 )); then
        echo bloqueia
    elif [[ "$saida" == *'"ask"'* ]]; then
        echo pergunta
    else
        echo libera
    fi
}
patch() {
    printf '*** Begin Patch\n*** %s: %s\n+linha\n*** End Patch\n' "$1" "$2"
}
mkdir -p "$REPO/sub"
confere "Codex: patch dentro do repo" libera "$(hook_codex "$REPO" apply_patch "$(patch 'Add File' docs/x.md)")"
confere "Codex: patch em segredo" bloqueia "$(hook_codex "$REPO" apply_patch "$(patch 'Update File' .env)")"
confere "Codex: patch em permitido (.env.exemplo)" libera "$(hook_codex "$REPO" apply_patch "$(patch 'Update File' .env.exemplo)")"
confere "Codex: patch fora do repo" bloqueia "$(hook_codex "$REPO" apply_patch "$(patch 'Add File' ../../fora.md)")"
confere "Codex: patch movendo para ~/.codex" bloqueia "$(hook_codex "$REPO" apply_patch "$(printf '*** Begin Patch\n*** Update File: docs/x.md\n*** Move to: ~/.codex/memoria.md\n*** End Patch\n')")"
confere "Codex: raiz pelo git a partir de subpasta" libera "$(hook_codex "$REPO/sub" apply_patch "$(patch 'Add File' ../docs/y.md)")"
confere "Codex: segredo visto de subpasta" bloqueia "$(hook_codex "$REPO/sub" apply_patch "$(patch 'Update File' ../.env)")"
confere "Codex: git add -A" bloqueia "$(hook_codex "$REPO" Bash 'git add -A')"
confere "Codex: cat de segredo" bloqueia "$(hook_codex "$REPO" Bash 'cat .env')"
confere "Codex: destrutivo vira bloqueio (sem ask)" bloqueia "$(hook_codex "$REPO" Bash 'rm -rf build')"
confere "Codex: comando comum" libera "$(hook_codex "$REPO" Bash 'git status')"
# Código 1 não bloqueia: erro interno do hook tem que sair como bloqueio.
quebrado='{"tool_name": "Bash", "tool_input": {"command": 123}}'
confere "erro interno do hook bloqueia (Claude)" bloqueia "$(echo "$quebrado" | hook)"
confere "erro interno do hook bloqueia (Codex)" 2 "$(echo "$quebrado" | "$PYTHON" protecoes/guarda.py codex > /dev/null 2>&1; echo $?)"
# --- Configuração de cada agente: o comando que está nela, rodado de verdade, de uma subpasta ---
comando_guarda() { # <arquivo> <evento>
    "$PYTHON" - "$RAIZ/$1" "$2" << 'PY'
import json, sys
dados = json.load(open(sys.argv[1], encoding="utf-8"))
grupo = (dados.get("hooks") or dados["guarda"])[sys.argv[2]][0]
print(grupo.get("hooks", [grupo])[0]["command"])
PY
}
nega() { # <comando> <entrada>: "sim" se o comando nega a ação no formato do agente
    local saida codigo
    saida="$(cd sub && printf '%s' "$2" | sh -c "$1" 2> /dev/null)"
    codigo=$?
    if [[ "$1" == *"iniciar.sh agy"* ]]; then   # para o agy, código de erro libera
        [[ $codigo == 0 && "$saida" == *'"deny"'* ]] && echo sim || echo não
    else
        [[ $codigo == 2 ]] && echo sim || echo não
    fi
}
confere ".claude/settings.json chama o guarda" sim "$(nega "$(comando_guarda .claude/settings.json PreToolUse)" '{"tool_name": "Read", "tool_input": {"file_path": ".env"}}')"
confere ".codex/hooks.json chama o guarda" sim "$(nega "$(comando_guarda .codex/hooks.json PreToolUse)" '{"tool_name": "Bash", "tool_input": {"command": "cat .env"}}')"
confere ".agents/hooks.json chama o guarda" sim "$(nega "$(comando_guarda .agents/hooks.json PreToolUse)" '{"toolCall": {"name": "read_file", "args": {"Path": ".env"}}}')"
confere ".github/hooks/guarda.json chama o guarda" sim "$(nega "$(comando_guarda .github/hooks/guarda.json preToolUse)" '{"toolName": "view", "toolArgs": {"path": ".env"}}')"
confere ".opencode/plugins/guarda.ts chama o guarda" sim "$(grep -qF '"alias.guarda=!sh protecoes/iniciar.sh", "guarda", "opencode"' "$RAIZ/.opencode/plugins/guarda.ts" && echo sim || echo não)"
confere ".claude/settings.json: o hook é chamado para o PowerShell" sim "$(grep -qE '"matcher": "[^"]*\bPowerShell\b' "$RAIZ/.claude/settings.json" && echo sim || echo não)"
for arq in .claude/settings.json .codex/hooks.json; do
    confere "$arq: o hook é chamado para ferramentas MCP" sim "$("$PYTHON" -c 'import json, re, sys; m = json.load(open(sys.argv[1], encoding="utf-8"))["hooks"]["PreToolUse"][0]["matcher"]; print("sim" if re.fullmatch(m, "mcp__node_repl__js") else "não")' "$RAIZ/$arq" | tr -d '\r')"
done

# O opencode 2 roda o plugin num servidor em segundo plano, cuja pasta atual não é a do projeto.
if command -v node > /dev/null; then
    mkdir -p .opencode/plugins/node_modules/@opencode/plugin
    cp "$RAIZ/.opencode/plugins/guarda.ts" .opencode/plugins/guarda.mjs   # JavaScript puro: serve em qualquer Node
    echo '{"type": "module", "exports": "./index.js"}' > .opencode/plugins/node_modules/@opencode/plugin/package.json
    echo 'export const Plugin = { define: (p) => p }' > .opencode/plugins/node_modules/@opencode/plugin/index.js
    cat > "$TMP/plugin.mjs" <<'FIM'
import { pathToFileURL } from "node:url"
const [plugin, pasta, comando] = process.argv.slice(2)
let antes
await (await import(pathToFileURL(plugin))).default.setup({
  location: { directory: pasta },
  tool: { hook: (_, f) => { antes = f } },
})
try {
  antes({ tool: "shell", input: { command: comando } })
  console.log("libera")
} catch (erro) {
  console.log(erro.message.includes("Bloqueado pelo hook do projeto") ? "bloqueia" : "quebrado")
}
FIM
    plugin() { # <pasta da sessão> <comando>; roda o plugin a partir de fora do repositório
        (cd "$TMP" && node plugin.mjs "$REPO/.opencode/plugins/guarda.mjs" "$1" "$2")
    }
    mkdir -p sub
    confere "plugin do opencode, servidor em outra pasta: libera" libera "$(plugin "$REPO" 'git status')"
    confere "plugin do opencode, servidor em outra pasta: bloqueia pela regra" bloqueia "$(plugin "$REPO" 'cat .env')"
    confere "plugin do opencode: caminho relativo vale na pasta da sessão" libera "$(plugin "$REPO/sub" 'echo x > ../nota.txt')"
    confere "plugin do opencode: gravar fora a partir da pasta da sessão" bloqueia "$(plugin "$REPO/sub" 'echo x > ../../fora.txt')"
    rm -rf .opencode/plugins/node_modules .opencode/plugins/guarda.mjs
else
    echo "⚠ Node não encontrado: o plugin do opencode não foi executado." >&2
fi

# Se um arquivo do hook some, a ação é negada.
for some in iniciar.sh guarda.py; do
    mv "protecoes/$some" "$TMP/$some"
    for par in .claude/settings.json:PreToolUse .codex/hooks.json:PreToolUse .agents/hooks.json:PreToolUse .github/hooks/guarda.json:preToolUse; do
        confere "${par%%:*}: sem protecoes/$some, nega" sim "$(nega "$(comando_guarda "${par%%:*}" "${par##*:}")" '{"tool_name": "Bash", "tool_input": {"command": "git status"}}')"
    done
    mv "$TMP/$some" "protecoes/$some"
done

# --- Roteiro da v1.x: se o modelo não puder ser baixado, nada é apagado ---
awk '/^## Da v1.x/{a=1} a&&/^   ```bash/{b=1;next} b&&/^   ```/{exit} b' "$RAIZ/docs/procedimentos/atualizar-do-modelo.md" > "$TMP/roteiro.sh"
git init -q "$TMP/v1" && mkdir -p "$TMP/v1/.claude/hooks" && echo x > "$TMP/v1/.claude/hooks/guarda.py"
git -C "$TMP/v1" add .claude && git -C "$TMP/v1" -c user.name=t -c user.email=t@exemplo.invalid commit -q -m v1
git -C "$TMP/v1" config modelo.url "$TMP/nao-existe"
confere "roteiro da v1.x: tem os comandos" sim "$(grep -q 'git rm' "$TMP/roteiro.sh" && echo sim || echo não)"
confere "roteiro da v1.x: sem acesso ao modelo, para com erro" falha "$(cd "$TMP/v1" && bash "$TMP/roteiro.sh" > /dev/null 2>&1 && echo passa || echo falha)"
confere "roteiro da v1.x: sem acesso ao modelo, mantém os hooks" sim "$([[ -f "$TMP/v1/.claude/hooks/guarda.py" ]] && echo sim || echo não)"

# --- Permissão de execução: commit feito no Windows não a grava sozinho ---
confere "scripts versionados são executáveis" "" "$(git -C "$RAIZ" ls-files -s scripts tests .githooks protecoes | awk '$1 == "100644" && ($4 ~ /\.sh$/ || $4 ~ /pre-commit$/) {print $4}')"

# --- A lista de casos comum aos cinco agentes -----------------------------
confere "lista comum aos cinco agentes (tests/testar_guarda.py)" 0 "$("$PYTHON" -B "$RAIZ/tests/testar_guarda.py" "$REPO" >&2; echo $?)"

# --- Hook de início de sessão (sessao.sh) ------------------------------
aviso() {
    contem "$1" bash protecoes/sessao.sh
}
confere "sessão: sem aviso de pre-commit quando instalado" não "$(aviso 'pre-commit NÃO')"
git config --unset core.hooksPath
confere "sessão: avisa pre-commit ausente" sim "$(aviso 'pre-commit NÃO')"
# No Windows, fora do Git Bash, "bash" não está no PATH: o Codex chama o hook pelo git.
comando_sessao="$("$PYTHON" -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["hooks"]["SessionStart"][0]["hooks"][0]["command"])' "$RAIZ/.codex/hooks.json")"
confere "Codex: hook de sessão não depende de bash no PATH" git "${comando_sessao%% *}"
confere "Codex: comando do hook de sessão, de subpasta" sim "$(cd sub && env -u CLAUDE_PROJECT_DIR sh -c "$comando_sessao" | grep -q 'pre-commit NÃO' && echo sim || echo não)"
head -c 20481 /dev/zero | tr '\0' 'a' > CONTEXT.md
confere "sessão: acha a raiz pelo git (Codex, de subpasta)" sim "$(cd sub && CLAUDE_PROJECT_DIR= contem 'CONTEXT.md passou' bash "$REPO/protecoes/sessao.sh")"
rm -f CONTEXT.md
head -c 24001 /dev/zero | tr '\0' 'a' > AGENTS.md
confere "sessão: avisa AGENTS.md acima de 24.000 bytes" sim "$(aviso 'AGENTS.md passou de 24000')"
rm -f AGENTS.md
git config core.hooksPath .githooks
confere "sessão: avisa gitleaks ausente" sim "$(PATH="$path_sem_gitleaks" aviso 'gitleaks não está instalado')"

git init -q --bare "$TMP/remoto.git"
git remote add origin "$TMP/remoto.git"
git push -q -u origin main 2> /dev/null
git clone -q -b main "$TMP/remoto.git" "$TMP/outra-maquina"
git -C "$TMP/outra-maquina" -c user.email=o@exemplo.invalid -c user.name=o commit -q --allow-empty -m "de outra máquina"
git -C "$TMP/outra-maquina" push -q origin main 2> /dev/null
confere "sessão: avisa cópia atrás do remoto" sim "$(aviso 'atrás do remoto')"
git pull -q --rebase
confere "sessão: sem aviso depois do pull" não "$(aviso 'atrás do remoto')"

# --- scripts/preparar.sh --------------------------------------------------
mkdir -p "$TMP/novo"
printf '#!/bin/sh\necho 8.30.1\n' > "$TMP/novo/gitleaks"
chmod +x "$TMP/novo/gitleaks"
preparar() { # <PATH>: código de saída; a saída fica em $TMP/saida
    PATH="$1" bash scripts/preparar.sh > "$TMP/saida" 2>&1
    echo $?
}
git config --unset core.hooksPath
confere "preparar: tudo certo" 0 "$(preparar "$TMP/novo:$path_sem_gitleaks")"
confere "preparar: liga o pre-commit" .githooks "$(git config --local core.hooksPath)"
confere "preparar: sem gitleaks sai com erro" 1 "$(preparar "$path_sem_gitleaks")"
confere "preparar: sem gitleaks diz o que falta" sim "$(grep -q 'gitleaks não encontrado' "$TMP/saida" && echo sim || echo não)"
confere "preparar: gitleaks antigo sai com erro" 1 "$(preparar "$TMP/antigo:$path_sem_gitleaks")"
git config core.hooksPath outra-pasta
confere "preparar: não troca hooks de outra ferramenta" "1 outra-pasta" "$(preparar "$TMP/novo:$path_sem_gitleaks") $(git config core.hooksPath)"
git config core.hooksPath .githooks

# --- scripts/comparar-modelo.sh (com um "modelo" local, sem rede) ---------
confere "comparar-modelo: igual ao modelo" sim "$(MODELO_URL="$TMP/remoto.git" contem 'iguais aos do modelo' scripts/comparar-modelo.sh)"
# Windows: o clone do modelo sai em CRLF e o projeto está em LF.
confere "comparar-modelo: ignora o final de linha" sim "$(GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.autocrlf GIT_CONFIG_VALUE_0=true MODELO_URL="$TMP/remoto.git" contem 'iguais aos do modelo' scripts/comparar-modelo.sh)"
# Sem endereço no repositório: vem de MODELO_URL ou de "git config modelo.url".
confere "comparar-modelo: sem endereço, diz como configurar" sim "$(GIT_CONFIG_GLOBAL=/dev/null contem 'git config --global modelo.url' env -u MODELO_URL scripts/comparar-modelo.sh)"
git config modelo.url "$TMP/remoto.git"
confere "comparar-modelo: lê o endereço do git config" sim "$(contem 'iguais aos do modelo' env -u MODELO_URL scripts/comparar-modelo.sh)"
git config --unset modelo.url
echo '# mudança local' >> protecoes/sessao.sh
confere "comparar-modelo: acusa arquivo diferente" sim "$(MODELO_URL="$TMP/remoto.git" contem 'diferente:          protecoes/sessao.sh' scripts/comparar-modelo.sh)"
git checkout -q -- protecoes/sessao.sh
rm .githooks/pre-commit
confere "comparar-modelo: acusa arquivo que falta" sim "$(MODELO_URL="$TMP/remoto.git" contem 'falta no projeto:   .githooks/pre-commit' scripts/comparar-modelo.sh)"
git checkout -q -- .githooks/pre-commit
confere "comparar-modelo: não altera nada" "" "$(git status --porcelain)"
confere "comparar-modelo: não deixa o repositório raso" false "$(git rev-parse --is-shallow-repository)"
confere "comparar-modelo: histórico local intacto" "$(git rev-list --count HEAD)" "$(MODELO_URL="$TMP/remoto.git" scripts/comparar-modelo.sh > /dev/null 2>&1; git rev-list --count HEAD)"

if (( falhas > 0 )); then
    echo "testar_protecoes.sh: $falhas de $total testes falharam." >&2
    exit 1
fi
echo "testar_protecoes.sh: $total testes ok"
