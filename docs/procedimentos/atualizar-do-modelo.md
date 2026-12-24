# Atualizar um projeto a partir do modelo

O botão *Use this template* do GitHub copia o modelo **uma vez** e não mantém ligação. Quando o `modelo-agentes-ia` ganhar uma melhoria, cada projeto derivado precisa trazê-la à mão. Este procedimento vale para pessoas e agentes; o agente segue `[R-PLANO]` (mostra o que vai trazer e espera aprovação).

## 1. Ver o que mudou

```bash
git pull --rebase
git config --global modelo.url <url>   # uma vez por máquina: endereço do repositório do modelo
scripts/comparar-modelo.sh             # versão e lista de arquivos diferentes
scripts/comparar-modelo.sh --detalhes  # diff de cada um ('-' = modelo, '+' = projeto)
```

O script só lê. Se o repositório do modelo for privado, a máquina precisa de acesso a ele (`gh auth setup-git`).

Projeto na **v1.x**: siga antes a seção [Da v1.x para a v2.0](#da-v1x-para-a-v20).

## 2. Trazer cada arquivo

- **Antes de copiar, vindo da v1.0:** o limite do `AGENTS.md` caiu para 24.000 bytes. Confira com `wc -c AGENTS.md` e, se passar, reduza primeiro: com o `verificar.sh` novo, nenhum commit entra enquanto estiver acima.
- **Arquivo igual em todo projeto** (`protecoes/`, `.githooks/`, `scripts/`, `.claude/settings.json`, `.codex/hooks.json`, `.agents/hooks.json`, `.github/hooks/`, `.opencode/plugins/guarda.ts`, `tests/testar_protecoes.sh`, `tests/testar_guarda.py`, `.gitattributes`, `.github/workflows/` e, em `docs/procedimentos/`, **só** `aplicar-em-projeto-existente.md`, `atualizar-do-modelo.md`, `caderno-de-pendencias.md`, `protecoes-automaticas.md` e `revisao-de-codigo.md`; os outros guias dessa pasta são do projeto): copie a versão do modelo. Se o projeto mudou algo de propósito nele, reaplique a mudança por cima e registre o motivo no `AGENTS.md`.
  ```bash
  D="$(mktemp -d)"
  git clone -q --depth 1 "$(git config --get modelo.url)" "$D/modelo"
  cp "$D/modelo/scripts/verificar.sh" scripts/verificar.sh    # um arquivo por vez
  rm -rf "$D"
  ```
  Não use `git fetch --depth 1` do modelo dentro do projeto: isso deixa o repositório do projeto raso (shallow) e esconde o histórico local.
- **Windows, vindo da v1.0:** o `.gitattributes` passou a fixar `AGENTS.md` e `CONTEXT.md` em LF. Depois de commitar, e sem mudança pendente no arquivo, apague o `AGENTS.md` do disco e traga-o de volta com `git checkout -- AGENTS.md`. Se o projeto versiona o `CONTEXT.md`, repita para ele, **num comando separado** (juntos, a falta de um impede restaurar o outro).
- **`scripts/verificar.sh`:** a seção de testes do projeto (a que era `PREENCHER`) é do projeto — preserve-a ao copiar.
- **`AGENTS.md` e `README.md`:** **não** copie inteiros. Compare só as seções que vêm do modelo (Portão, Regras universais, Definição de Pronto, Proteções automáticas) e traga as mudanças trecho a trecho. As seções do projeto ficam como estão.
- **`.caminhos-protegidos`:** é do projeto. Do modelo, traga só linhas de exemplo novas que fizerem sentido.

## 3. Conferir e registrar

1. `scripts/verificar.sh` — os testes das proteções têm que passar.
2. Atualize a linha `> **Modelo:**` do `AGENTS.md` para a versão trazida.
3. Um commit por assunto (`[R-COMMIT]`), por exemplo `chore(modelo): atualiza proteções para o modelo v2.6`.
4. Se vieram mudanças nos hooks, em cada máquina: no Codex, aprove-os de novo em `/hooks`; no opencode, `opencode service restart`.

## Da v1.x para a v2.0

Na v2.0 os hooks saíram de `.claude/hooks/` para `protecoes/` e passaram a valer para cinco agentes. Vale para qualquer v1.x (testado a partir da v1.0 e da v1.1). Rode no Git Bash (Windows) ou no terminal (Linux, macOS), na raiz do projeto, sem nada pendente no `git status`.

1. **Tamanho:** `wc -c AGENTS.md` tem que dar até 24.000 (na v1.0 o limite era maior, e o arquivo dela, sem mudança nenhuma, já tem 24.222). Se passar, reduza e commite antes: o `verificar.sh` novo recusa acima disso.
2. **Diferenças próprias do projeto:** se alguém mudou `scripts/verificar.sh`, `.claude/settings.json`, `.codex/hooks.json`, `.gitattributes` ou o workflow de propósito, anote; o passo 3 os substitui. O comum é a seção de testes do `verificar.sh`.
3. **Copie os arquivos novos e só depois apague os antigos** (na ordem inversa, o hook sumiria com a sessão aberta e todo comando seria barrado):
   ```bash
   (
   set -e   # qualquer falha para aqui, antes de apagar os hooks antigos
   D="$(mktemp -d)"
   git clone -q "$(git config --get modelo.url)" "$D/modelo"
   for item in protecoes scripts/preparar.sh scripts/verificar.sh scripts/comparar-modelo.sh \
       tests/testar_protecoes.sh tests/testar_guarda.py .githooks/pre-commit .gitattributes \
       .agents/hooks.json .github/hooks/guarda.json .github/workflows/verificar.yml .opencode/plugins/guarda.ts \
       .codex/hooks.json .claude/settings.json CLAUDE.md GEMINI.md \
       docs/procedimentos/aplicar-em-projeto-existente.md docs/procedimentos/atualizar-do-modelo.md \
       docs/procedimentos/caderno-de-pendencias.md docs/procedimentos/protecoes-automaticas.md \
       docs/procedimentos/revisao-de-codigo.md; do
       mkdir -p "$(dirname "$item")" && cp -R "$D/modelo/$item" "$(dirname "$item")/"
   done
   git rm -r -q .claude/hooks
   rm -rf "$D"
   )
   ```
4. **Reaplique** o que anotou no passo 2 (`git diff` mostra o que mudou).
5. **`AGENTS.md`, à mão:** a linha `> **Modelo:**` (a versão atual do modelo), `[R-SETUP]`, `[R-VERIFICAR]`, Proteções automáticas, Estrutura, Comandos e Setup. Vindo da v1.0, traga também `[R-REVISAO]` e `[R-TAMANHO]`. No `README.md`, a seção "Antes de começar".
6. **Confira:** `scripts/preparar.sh`, depois `scripts/verificar.sh` e `scripts/comparar-modelo.sh` (só deve sobrar o que você reaplicou). No commit, os scripts novos precisam da permissão de execução, que o Windows não grava sozinho: `git add --chmod=+x scripts/preparar.sh tests/testar_guarda.py protecoes/iniciar.sh protecoes/sessao.sh protecoes/guarda.py`.
7. **Em cada máquina, depois do `git pull`:** `scripts/preparar.sh`, uma sessão nova do agente e, no Codex, aprovar os hooks de novo em `/hooks`.
