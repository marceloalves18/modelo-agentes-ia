#!/usr/bin/env bash
# Prepara esta cópia do projeto, uma vez por máquina ([R-SETUP]): liga o pre-commit e confere os
# requisitos. Não instala nada: mostra o comando para este sistema. No Windows, rode no Git Bash.
# Sai com erro enquanto faltar algum requisito.
cd "$(dirname "$0")/.." || exit 1
RAIZ="$(git rev-parse --show-toplevel)" || exit 1
cd "$RAIZ" || exit 1

GITLEAKS_MINIMO="8.19.0"
case "$(uname -s)" in
    Darwin) sistema=macos ;;
    MINGW* | MSYS* | CYGWIN*) sistema=windows ;;
    *) sistema=linux ;;
esac

faltas=0
falta() {
    echo "✗ $1"
    shift
    printf '    %s\n' "$@"
    faltas=$((faltas + 1))
}

# --- pre-commit -----------------------------------------------------------
atual="$(git config --local core.hooksPath)"
if [[ -n "$atual" && "$atual" != ".githooks" ]]; then
    falta "pre-commit: este clone já usa outra pasta de hooks ($atual); não mudei." \
        "Se puder trocar: git config core.hooksPath .githooks"
elif git config core.hooksPath .githooks; then
    echo "✓ pre-commit ligado"
else
    falta "pre-commit: não consegui gravar a configuração do git."
fi

# --- Python (hooks dos agentes) -------------------------------------------
python=""
for candidato in python3 python py; do
    if "$candidato" -c 'import sys; sys.exit(sys.version_info < (3, 8))' < /dev/null > /dev/null 2>&1; then
        python="$candidato"
        break
    fi
done
if [[ -n "$python" ]]; then
    echo "✓ $("$python" --version 2>&1) ($python)"
else
    case "$sistema" in
        windows) como="winget install 9NQ7512CXL7T   (Python install manager; depois abra um terminal novo)" ;;
        macos) como="brew install python3" ;;
        *) como="sudo apt install python3   (ou o gerenciador de pacotes da sua distribuição)" ;;
    esac
    falta "Python 3.8 ou mais novo não encontrado: sem ele, os hooks negam toda ação dos agentes." "$como"
fi

# --- gitleaks (segredo dentro dos arquivos) -------------------------------
versao="$(gitleaks version 2> /dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)"
if [[ -n "$versao" && "$(printf '%s\n' "$GITLEAKS_MINIMO" "$versao" | sort -V | head -1)" == "$GITLEAKS_MINIMO" ]]; then
    echo "✓ gitleaks $versao"
else
    case "$sistema" in
        windows) como="winget install Gitleaks.Gitleaks   (depois abra um terminal novo)" ;;
        macos) como="brew install gitleaks" ;;
        *) como="Release oficial, sem sudo: comandos no README.md (o do apt costuma ser antigo demais)" ;;
    esac
    falta "gitleaks ${versao:-não encontrado}: precisa da versão $GITLEAKS_MINIMO ou mais nova." "$como"
fi

if ((faltas > 0)); then
    echo "Falta resolver $faltas item(ns). Depois, rode de novo: scripts/preparar.sh"
    exit 1
fi
echo "Tudo pronto nesta máquina. Cada agente ainda pode pedir a sua própria aprovação na primeira vez: veja o README.md."
