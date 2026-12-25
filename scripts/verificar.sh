#!/usr/bin/env bash
# Verificação única do projeto ([R-VERIFICAR]).
#
#   scripts/verificar.sh            checagens do repositório + testes
#   scripts/verificar.sh --staged   só as checagens do que está no stage (usado pelo pre-commit)
#
# Commit autorizado de um "dado" ([R-PROTEGIDOS]): PERMITIR_DADOS=1 git commit ...
# Sem -u: o bash 3.2 do macOS trata lista vazia como variável não definida.
set -o pipefail

RAIZ="$(git rev-parse --show-toplevel)" || exit 1
cd "$RAIZ" || exit 1

MODO="completo"
if [[ "${1:-}" == "--staged" ]]; then
    MODO="staged"
fi

LIMITE_AGENTS=24000   # [R-TAMANHO]: o Antigravity corta acima disso; o Codex, em 32 KiB somando o global
LIMITE_CONTEXT=20480

falhas=0
falha() {
    echo "✗ $*" >&2
    falhas=$((falhas + 1))
}

# --- .caminhos-protegidos -------------------------------------------------
tipos=()
padroes=()
if [[ -f .caminhos-protegidos ]]; then
    while read -r tipo padrao _; do
        [[ -z "$tipo" || "$tipo" == \#* ]] && continue
        tipos+=("$tipo")
        padroes+=("$padrao")
    done < .caminhos-protegidos
fi

# Padrão com "/" casa o caminho inteiro; sem "/", só o nome do arquivo.
casa() {
    local caminho="$1" padrao="$2"
    if [[ "$padrao" == */* ]]; then
        [[ "$caminho" == $padrao ]]
    else
        [[ "${caminho##*/}" == $padrao ]]
    fi
}

if [[ "$MODO" == "staged" ]]; then
    lista_cmd=(git diff --cached --name-only --diff-filter=ACMR -z)
else
    lista_cmd=(git ls-files -z)
fi

# "permitido" vale antes dos outros tipos (ex.: .env.exemplo apesar de "segredo .env.*").
permitido() {
    local i
    for i in "${!padroes[@]}"; do
        [[ "${tipos[$i]}" == "permitido" ]] && casa "$1" "${padroes[$i]}" && return 0
    done
    return 1
}

while IFS= read -r -d '' arquivo; do
    permitido "$arquivo" && continue
    for i in "${!padroes[@]}"; do
        casa "$arquivo" "${padroes[$i]}" || continue
        case "${tipos[$i]}" in
            segredo)
                falha "segredo no repositório: $arquivo (padrão '${padroes[$i]}'). Tire do stage/índice: git rm --cached -- '$arquivo'"
                ;;
            dado)
                # No modo completo, dado já versionado foi escolha consciente; só o stage é barrado.
                if [[ "$MODO" == "staged" && "${PERMITIR_DADOS:-}" != "1" ]]; then
                    falha "dado real no stage: $arquivo (padrão '${padroes[$i]}'). Só com ordem explícita do usuário: PERMITIR_DADOS=1 git commit ..."
                fi
                ;;
        esac
        break
    done
done < <("${lista_cmd[@]}")

# --- Tamanho das instruções ([R-TAMANHO]) ---------------------------------
tamanho() {
    if [[ "$MODO" == "staged" ]]; then
        git cat-file -s ":$1" 2>/dev/null || echo 0
    elif [[ -f "$1" ]]; then
        wc -c < "$1"
    else
        echo 0
    fi
}

for par in "AGENTS.md:$LIMITE_AGENTS" "CONTEXT.md:$LIMITE_CONTEXT"; do
    arquivo="${par%%:*}"
    limite="${par##*:}"
    bytes="$(tamanho "$arquivo")"
    if (( bytes > limite )); then
        falha "$arquivo tem $bytes bytes, acima do limite de $limite. Mova detalhes para docs/modulos/ ou docs/planejamentos/ ([R-TAMANHO], [R-DOC])."
    fi
done

# --- Modelo não preenchido -----------------------------------------------
# No próprio repositório do modelo as marcações são o conteúdo, não pendência.
# Vale também o nome anterior, modelo-projeto-ia, de cópias que ainda o usam.
eh_o_modelo() {
    [[ "${GITHUB_REPOSITORY:-}" =~ /modelo-(agentes|projeto)-ia$ ]] \
        || git remote get-url origin 2> /dev/null | grep -qE '/modelo-(agentes|projeto)-ia(\.git)?$'
}
if ! eh_o_modelo; then
    pendentes="$(cat AGENTS.md README.md 2> /dev/null | grep -c -e '<!-- PREENCHER' -e '^> \*\*Projeto novo:\*\*')"
    if (( pendentes > 0 )); then
        echo "⚠ $pendentes linha(s) do modelo ainda por preencher no AGENTS.md/README.md (<!-- PREENCHER -->): agentes estão lendo regras com lacunas." >&2
    fi
fi

# --- Segredo no conteúdo ([R-SETUP]) -------------------------------------
# Sem gitleaks >= 8.19 o commit passa com aviso: bloquear levaria ao --no-verify,
# que desliga também a checagem por nome acima.
GITLEAKS_MINIMO="8.19.0"
gitleaks_versao="$(gitleaks version 2> /dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)"
if [[ -z "$gitleaks_versao" ]]; then
    echo "⚠ gitleaks não instalado nesta máquina: segredo dentro dos arquivos não é varrido. Rode scripts/preparar.sh — [R-SETUP]." >&2
elif [[ "$(printf '%s\n' "$GITLEAKS_MINIMO" "$gitleaks_versao" | sort -V | head -1)" != "$GITLEAKS_MINIMO" ]]; then
    echo "⚠ gitleaks $gitleaks_versao é antigo (mínimo $GITLEAKS_MINIMO): varredura de conteúdo pulada. Rode scripts/preparar.sh — [R-SETUP]." >&2
elif [[ "$MODO" == "staged" ]]; then
    gitleaks git --pre-commit --staged --redact --no-banner \
        || falha "gitleaks encontrou possível segredo no que está no stage."
else
    # Só o que é versionado (histórico inteiro): arquivo ignorado, como venv/ ou
    # cookie local, não é problema do repositório.
    gitleaks git --redact --no-banner \
        || falha "gitleaks encontrou possível segredo no histórico do repositório."
fi

# --- Testes das proteções (só no modo completo) ---------------------------
# DENTRO_DO_TESTE: a cópia descartável do tests/testar_protecoes.sh não roda testes.
if [[ "$MODO" == "completo" && -z "${DENTRO_DO_TESTE:-}" ]]; then
    tests/testar_protecoes.sh || falha "testes das proteções (tests/testar_protecoes.sh)."
fi

# --- Checagens e testes do projeto ----------------------------------------
# Ficam em scripts/verificar-projeto.sh, que é do projeto: este arquivo é igual em todos.
# Ele roda nos dois modos e recebe o modo em $1 ("completo" ou "staged"). Exemplo para Python:
#   set -o pipefail        # o script roda em outro bash: sem isto, "pytest | tee" esconde a falha
#   [[ "$1" == completo ]] || exit 0
#   # DENTRO_DO_TESTE: numa cópia descartável, chamar os testes de novo não teria fim.
#   [[ -n "${DENTRO_DO_TESTE:-}" ]] && exit 0
#   falhou=0
#   # Antes da variável: os testes das proteções do projeto rodam também no job de CI que a define.
#   tests/testar_protecoes_projeto.sh || falhou=1
#   if [[ -z "${VERIFICAR_SEM_TESTES_DO_PROJETO:-}" ]]; then
#       venv/bin/ruff check . || falhou=1
#       venv/bin/pytest -q    || falhou=1
#   fi
#   exit "$falhou"
# VERIFICAR_SEM_TESTES_DO_PROJETO=1: para o job de CI em que os testes do projeto já rodam em
# outros jobs. Não exige o venv/; as demais checagens continuam.
sem_venv=""
# Projeto Python: sem venv/ os testes e o lint seriam pulados sem ninguém ver. Aqui é falha, não aviso;
# o CI cria o venv (.github/workflows/verificar.yml).
if [[ "$MODO" == "completo" && -z "${DENTRO_DO_TESTE:-}${VERIFICAR_SEM_TESTES_DO_PROJETO:-}" \
    && -f requirements.txt && ! -x venv/bin/python && ! -x venv/Scripts/python.exe ]]; then
    falha "venv/ ausente: python3 -m venv venv && venv/bin/pip install -r requirements.txt (README)."
    sem_venv=1
fi

if [[ -z "$sem_venv" ]]; then
    if [[ -f scripts/verificar-projeto.sh ]]; then
        bash scripts/verificar-projeto.sh "$MODO" || falha "checagens do projeto (scripts/verificar-projeto.sh)."
    elif [[ "$MODO" == "completo" && -z "${DENTRO_DO_TESTE:-}${VERIFICAR_SEM_TESTES_DO_PROJETO:-}" ]]; then
        echo "⚠ nenhum teste do projeto configurado: crie o scripts/verificar-projeto.sh (exemplo no scripts/verificar.sh)." >&2
    fi
fi

if (( falhas > 0 )); then
    echo "verificar.sh: $falhas problema(s) — corrija antes de seguir." >&2
    exit 1
fi
echo "verificar.sh: ok ($MODO)"
