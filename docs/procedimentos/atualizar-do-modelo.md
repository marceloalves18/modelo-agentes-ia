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
- **`scripts/verificar-projeto.sh` e `tests/testar_protecoes_projeto.sh`:** são do projeto; o modelo não os traz. Testes, lint e checagens próprias ficam neles, para o `verificar.sh` e o `testar_protecoes.sh` serem copiados sem mesclar. Projeto até a v2.6: veja [Da v2.6 para a v2.7](#da-v26-para-a-v27) **antes** de copiar.
- **CI própria:** se o projeto já tem um workflow que roda o `scripts/verificar.sh` (com `fetch-depth: 0` e gitleaks), não copie o `.github/workflows/verificar.yml`; o `comparar-modelo.sh` vai acusar `falta no projeto` para ele, e isso é esperado. Quando os testes rodam em outros jobs, defina `VERIFICAR_SEM_TESTES_DO_PROJETO: "1"` nesse passo.
- **`.gitattributes`:** reaplique as regras que forem do projeto. O modelo fixa LF em `*.sh`, `*.py` e `*.yml`; confira com `git ls-files --eol | grep '^i/crlf'` e, para pasta com arquivo desses versionado em CRLF, acrescente `<pasta>/** -text`.
- **Lint e formatador do projeto:** exclua do formatador o `protecoes/` e o `tests/testar_guarda.py`, que vêm prontos do modelo (no `ruff`, na seção `[tool.ruff.format]` do `pyproject.toml`: `exclude = ["protecoes/**", "tests/testar_guarda.py"]`).
- **`AGENTS.md` e `README.md`:** **não** copie inteiros. Compare só as seções que vêm do modelo (Portão, Regras universais, Definição de Pronto, Proteções automáticas) e traga as mudanças trecho a trecho. As seções do projeto ficam como estão.
- **`.caminhos-protegidos`:** é do projeto. Do modelo, traga só linhas de exemplo novas que fizerem sentido.

## 3. Conferir e registrar

1. `scripts/verificar.sh` — os testes das proteções têm que passar.
2. Atualize a linha `> **Modelo:**` do `AGENTS.md` para a versão trazida.
3. Um commit por assunto (`[R-COMMIT]`), por exemplo `chore(modelo): atualiza proteções para o modelo v2.7`.
4. Se vieram mudanças nos hooks, em cada máquina: no Codex, aprove-os de novo em `/hooks`; no opencode, `opencode service restart`.

## Da v2.8 para a v2.9

O `.excecoes-guarda` ganhou a linha `comando <destino> <comando exato>`, para liberar um comando destrutivo (reiniciar um serviço, por exemplo). E **as exceções passaram a valer só para `ssh <destino> '<comando>'` e `scp <arquivos> <destino>:<caminho>`**, sem nada em volta: na v2.8 dava para liberar mais do que o declarado. Atualize, copiando os arquivos como no passo 2; as linhas do `.excecoes-guarda` do projeto continuam valendo.

## Da v2.7 para a v2.8

Na v2.8 o que vai por `ssh` deixou de ser julgado como gravação nesta máquina, e **toda escrita em servidor passa a pedir confirmação** (no Claude Code) ou a ser bloqueada (nos outros), inclusive `scp` e `rsync`, que antes passavam. Copie os arquivos como no passo 2. Quem administra servidores declara os destinos e caminhos num `.excecoes-guarda` próprio: ele é do projeto, o `comparar-modelo.sh` não o acompanha; use o do modelo como exemplo (formato em [`protecoes-automaticas.md`](./protecoes-automaticas.md)).

## Da v2.6 para a v2.7

Na v2.7 o `verificar.sh` deixou de ter seção `PREENCHER`. Antes de copiar os arquivos novos:

1. Mova os testes e checagens próprios do `scripts/verificar.sh` para o `scripts/verificar-projeto.sh`. Ele recebe o modo em `$1` (`completo` ou `staged`), roda na raiz do repositório e sai com erro quando algo falha. Há um exemplo em comentário no `verificar.sh` do modelo. Comece com `set -o pipefail`: o script não herda o do `verificar.sh`, e `pytest | tee` passaria mesmo falhando.
2. O que rodava só na verificação completa continua sob `[[ "$1" == completo ]]`; o que valia também no commit fica fora dessa condição. Deixe sob `VERIFICAR_SEM_TESTES_DO_PROJETO` só o que a CI já roda em outro job.
3. O `falha "..."` do `verificar.sh` não existe no script do projeto: use `|| falhou=1` e termine com `exit "$falhou"`.
4. Só um job de CI que testa o projeto em outros jobs define `VERIFICAR_SEM_TESTES_DO_PROJETO=1`, que também dispensa o `venv/`.
5. Mova os casos próprios do `tests/testar_protecoes.sh` para o `tests/testar_protecoes_projeto.sh` e chame-o do `verificar-projeto.sh`, **antes** de qualquer saída por `VERIFICAR_SEM_TESTES_DO_PROJETO`, para rodar também no job de CI que a define. Ele precisa criar a própria cópia descartável. O `verificar-projeto.sh` roda mesmo com `DENTRO_DO_TESTE` definido: não chame testes quando ele existir (`[[ -n "${DENTRO_DO_TESTE:-}" ]]`), e exporte-o antes de rodar o `verificar.sh` na cópia, senão os testes se chamam sem fim.
6. Mudança de comportamento dentro do `verificar.sh` (um limite de tamanho diferente, por exemplo) não tem ponto de extensão: reaplique por cima e registre no `AGENTS.md`.

Vindo da v1.x, faça estes passos junto com o passo 2 da seção abaixo.

## Da v1.x para a v2.0

Na v2.0 os hooks saíram de `.claude/hooks/` para `protecoes/` e passaram a valer para cinco agentes. Vale para qualquer v1.x (testado a partir da v1.0 e da v1.1). Rode no Git Bash (Windows) ou no terminal (Linux, macOS), na raiz do projeto, sem nada pendente no `git status`.

1. **Tamanho:** `wc -c AGENTS.md` tem que dar até 24.000 (na v1.0 o limite era maior, e o arquivo dela, sem mudança nenhuma, já tem 24.222). Se passar, reduza e commite antes: o `verificar.sh` novo recusa acima disso.
2. **Diferenças próprias do projeto:** se alguém mudou `scripts/verificar.sh`, `.claude/settings.json`, `.codex/hooks.json`, `.gitattributes` ou o workflow de propósito, anote; o passo 3 os substitui. O comum são os testes no `verificar.sh` e no `tests/testar_protecoes.sh`: mova-os como em [Da v2.6 para a v2.7](#da-v26-para-a-v27). Com CI própria, tire o `.github/workflows/verificar.yml` da lista do passo 3.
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
