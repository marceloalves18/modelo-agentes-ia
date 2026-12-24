#!/usr/bin/env bash
# Compara este projeto com a versão atual do modelo-agentes-ia. Só lê: não altera
# nenhum arquivo. Como trazer as melhorias: docs/procedimentos/atualizar-do-modelo.md
#
#   scripts/comparar-modelo.sh              resumo: versão e arquivos diferentes
#   scripts/comparar-modelo.sh --detalhes   mostra o diff de cada arquivo
#
# Endereço do modelo, uma vez por máquina: git config --global modelo.url <url>
# (ou, só para uma execução: MODELO_URL=<url> scripts/comparar-modelo.sh)
set -o pipefail

DETALHES=""
if [[ "${1:-}" == "--detalhes" ]]; then
    DETALHES=1
fi

RAIZ="$(git rev-parse --show-toplevel)" || exit 1
cd "$RAIZ" || exit 1

MODELO_URL="${MODELO_URL:-$(git config --get modelo.url)}"
if [[ -z "$MODELO_URL" ]]; then
    echo "✗ endereço do modelo não configurado: git config --global modelo.url <url do repositório do modelo>" >&2
    exit 1
fi

# Arquivos que vêm do modelo sem mudança por projeto. AGENTS.md e README.md
# misturam modelo e projeto: ficam para revisão à mão (ver procedimento).
ARQUIVOS=(
    .githooks/pre-commit
    scripts/verificar.sh
    scripts/comparar-modelo.sh
    tests/testar_protecoes.sh
    scripts/preparar.sh
    tests/testar_guarda.py
    protecoes/iniciar.sh
    protecoes/guarda.py
    protecoes/sessao.sh
    .claude/settings.json
    .codex/hooks.json
    .agents/hooks.json
    .github/hooks/guarda.json
    .opencode/plugins/guarda.ts
    .claude/hooks/guarda.py   # até a v1.6; na v2.0 foi para protecoes/
    .claude/hooks/sessao.sh   # idem
    .github/workflows/verificar.yml
    .gitattributes
    CLAUDE.md
    GEMINI.md
    docs/planejamentos/_modelo.md
    docs/modulos/_modelo.md
    docs/procedimentos/aplicar-em-projeto-existente.md
    docs/procedimentos/atualizar-do-modelo.md
    docs/procedimentos/caderno-de-pendencias.md
    docs/procedimentos/protecoes-automaticas.md
    docs/procedimentos/revisao-de-codigo.md
)

# O modelo é baixado numa pasta temporária à parte. Nunca "git fetch --depth" aqui
# dentro: isso deixaria o repositório do projeto raso e esconderia o histórico.
MODELO="$(mktemp -d)"
trap 'rm -rf "$MODELO"' EXIT
if ! GIT_TERMINAL_PROMPT=0 git clone -q --depth 1 --branch main "$MODELO_URL" "$MODELO/repo" 2> /dev/null; then
    echo "✗ não foi possível buscar o modelo em $MODELO_URL (rede, proxy ou acesso ao repositório privado: gh auth setup-git)." >&2
    exit 1
fi
MODELO="$MODELO/repo"

versao() {
    grep -m1 -oE 'v[0-9]+\.[0-9]+ \([0-9-]+\)'
}
versao_projeto="$(versao < AGENTS.md 2> /dev/null)"
versao_modelo="$(versao < "$MODELO/AGENTS.md" 2> /dev/null)"
echo "Projeto derivado do modelo ${versao_projeto:-(versão não encontrada no AGENTS.md)}; modelo atual: ${versao_modelo:-?}"

diferentes=0
for arquivo in "${ARQUIVOS[@]}"; do
    no_modelo=1
    [[ -e "$MODELO/$arquivo" ]] || no_modelo=""
    if [[ -z "$no_modelo" && ! -e "$arquivo" ]]; then
        continue
    elif [[ -z "$no_modelo" ]]; then
        echo "  só no projeto:      $arquivo (não existe no modelo: criado aqui, ou removido de lá)"
    elif [[ ! -e "$arquivo" ]]; then
        echo "  falta no projeto:   $arquivo"
    elif cmp -s <(tr -d '\r' < "$MODELO/$arquivo") <(tr -d '\r' < "$arquivo"); then
        continue
    else
        resumo="$(git diff --no-index --ignore-cr-at-eol --shortstat -- "$MODELO/$arquivo" "$arquivo" | sed 's/^ *//')"
        echo "  diferente:          $arquivo ($resumo)"
        [[ -n "$DETALHES" ]] && git --no-pager diff --no-index --ignore-cr-at-eol -- "$MODELO/$arquivo" "$arquivo"
    fi
    diferentes=$((diferentes + 1))
done

if (( diferentes == 0 )); then
    echo "Arquivos de proteção iguais aos do modelo."
else
    echo "$diferentes arquivo(s) diferente(s). No diff, '-' é o modelo e '+' é o projeto. Procedimento: docs/procedimentos/atualizar-do-modelo.md"
fi
echo "Revise à mão no AGENTS.md as seções que vêm do modelo: Portão, Regras universais, Definição de Pronto e Proteções automáticas."
