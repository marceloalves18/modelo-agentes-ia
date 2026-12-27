# modelo-agentes-ia

<!-- PREENCHER: projeto criado deste modelo apaga este bloco inteiro, até a linha horizontal. -->

Modelo de projeto para trabalhar com **agentes de IA** (Claude Code, Codex, Antigravity, Copilot CLI e opencode) em mais de uma máquina e por mais de uma pessoa.

**O que vem pronto:**

- **Uma instrução só para todos os agentes** ([`AGENTS.md`](./AGENTS.md)): regras de plano antes de código, testes, commits, documentação e passagem de trabalho de um agente para outro.
- **Proteções antes da ação:** hooks que barram ler segredo, `git add -A`, `--no-verify` e gravar fora do repositório, e que param em comando destrutivo. A mesma lógica nos cinco agentes.
- **Proteções que não dependem do agente:** pre-commit do Git e verificação no GitHub Actions, em Linux e Windows.

Os hooks dos agentes são **reforço, não barreira completa**. O que eles não pegam, e o que foi testado em cada agente (Windows 11 e Ubuntu 24.04; no macOS nada foi testado), está em [`protecoes-automaticas.md`](./docs/procedimentos/protecoes-automaticas.md).

**Como começar um projeto:**

1. No GitHub, **Use this template** e clone o repositório criado.
2. Rode `scripts/preparar.sh` (detalhes abaixo).
3. Preencha as marcas `PREENCHER` do `AGENTS.md` e deste arquivo, e apague este bloco.
4. Apague o `LICENSE` ou troque pela licença do seu projeto.

**Projeto que já existe:** [`aplicar-em-projeto-existente.md`](./docs/procedimentos/aplicar-em-projeto-existente.md). **Receber melhorias do modelo depois:** [`atualizar-do-modelo.md`](./docs/procedimentos/atualizar-do-modelo.md).

Licença [MIT](./LICENSE).

---

# <!-- PREENCHER: nome do projeto -->

<!-- PREENCHER: uma ou duas linhas sobre o que o projeto faz. -->

## Antes de começar (obrigatório em cada máquina)

```bash
git clone <url-do-repositório>
cd <pasta>
scripts/preparar.sh                    # liga o pre-commit e confere os requisitos (Windows: no Git Bash)
cp .env.exemplo .env                   # e preencha os valores (o .env nunca vai para o git)
```

O `preparar.sh` não instala nada: mostra o comando do que faltar; instale e rode de novo até dizer "Tudo pronto". Precisa de Git, **Python 3.8 ou mais novo** (sem ele, os hooks negam toda ação dos agentes) e gitleaks.

**gitleaks** (obrigatório em cada máquina, `[R-SETUP]` no AGENTS.md): o pre-commit usa para achar segredo dentro dos arquivos; sem ele, só barra pelos nomes de `.caminhos-protegidos`. Precisa da versão **8.19 ou mais nova** — a do `apt` do Ubuntu 24.04 (8.16) não serve. Release oficial, com checksum, sem sudo.

*Linux e macOS* (detecta sistema e arquitetura):

```bash
V=8.30.1
case "$(uname -s)" in Linux) SO=linux ;; Darwin) SO=darwin ;; esac
case "$(uname -m)" in x86_64|amd64) ARQ=x64 ;; arm64|aarch64) ARQ=arm64 ;; esac
ARQUIVO="gitleaks_${V}_${SO}_${ARQ}.tar.gz"
D="$(mktemp -d)" && cd "$D"
curl -fsSLO "https://github.com/gitleaks/gitleaks/releases/download/v$V/$ARQUIVO"
curl -fsSLO "https://github.com/gitleaks/gitleaks/releases/download/v$V/gitleaks_${V}_checksums.txt"
grep " $ARQUIVO\$" "gitleaks_${V}_checksums.txt" > conferir.txt
if command -v sha256sum > /dev/null; then sha256sum -c conferir.txt; else shasum -a 256 -c conferir.txt; fi   # tem que dizer OK/SUCESSO
tar -xzf "$ARQUIVO" gitleaks
mkdir -p ~/.local/bin && install -m 0755 gitleaks ~/.local/bin/gitleaks
cd - && rm -rf "$D"
gitleaks version   # se der "command not found", ponha ~/.local/bin no PATH (no macOS não vem por padrão)
```

*Windows:* `winget install Gitleaks.Gitleaks` e, se faltar o Python, `winget install 9NQ7512CXL7T` (*Python install manager*). Abra um terminal novo e rode o `scripts/preparar.sh` de novo no **Git Bash**.

<!-- PREENCHER: venv (projeto Python: `python3 -m venv venv && venv/bin/pip install -r requirements.txt`; sem ele o `scripts/verificar.sh` falha), dependências, variáveis de ambiente (ver AGENTS.md § Setup em Novo Ambiente). -->

**Seu agente de IA:** todos leem o `AGENTS.md` e passam pelos mesmos hooks (`protecoes/`). O que cada um pede na primeira vez:

| Agente | O que você faz |
|---|---|
| Claude Code | aceitar que a pasta é confiável |
| Codex | confiar na pasta e, em `/hooks`, conferir, aprovar e ativar os hooks — **de novo sempre que `.codex/hooks.json` mudar**; sem isso ele roda sem as proteções. No Linux e no WSL, instale antes o `bubblewrap` (`sudo apt install bubblewrap`), que o *sandbox* dele usa |
| Copilot CLI | confiar na pasta; antes disso ele ignora os hooks do projeto (e avisa) |
| Antigravity (`agy`), opencode | nada: os hooks carregam sozinhos |

O que já foi testado em cada sistema e o que os hooks não pegam: [`docs/procedimentos/protecoes-automaticas.md`](./docs/procedimentos/protecoes-automaticas.md).

## Como se trabalha aqui

O projeto é usado em mais de uma máquina, por mais de uma pessoa e com mais de um agente de IA (Claude Code, Codex, Antigravity, Copilot CLI, opencode…). Para isso funcionar:

- **Regras de trabalho:** estão no [`AGENTS.md`](./AGENTS.md) — valem para pessoas e agentes.
- **Sempre `git pull --rebase`** antes de começar e antes de cada push.
- **Pendências entre sessões** ficam no `CONTEXT.md`; **planos em andamento** em `docs/planejamentos/`. Nada fica só na memória de um agente ou numa conversa.
- **Escrita em servidor** por `ssh` pede confirmação ou é bloqueada; as liberadas do projeto ficam no [`.excecoes-guarda`](./.excecoes-guarda).
- **Segredos e dados reais** estão listados em [`.caminhos-protegidos`](./.caminhos-protegidos); o pre-commit não deixa commitá-los.
- **Verificação:** `scripts/verificar.sh` — o mesmo comando para todo mundo.

## Trocar de agente no meio de uma tarefa

1. Confira se o plano em `docs/planejamentos/` está com a seção **Andamento** atualizada.
2. Se for trocar também de **máquina**: commit `wip(...)` e `git push`.
3. No agente novo: peça para ler o `AGENTS.md`, o `CONTEXT.md` e o plano, e continuar do **Andamento**.
