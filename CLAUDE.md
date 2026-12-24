@AGENTS.md

## Só para o Claude Code

- As instruções do projeto estão no `AGENTS.md`, importado acima. Não acrescente regras do projeto aqui — elas valem para todos os agentes e vão no `AGENTS.md` (`[R-NEUTRO]`).
- A memória automática está desligada em `.claude/settings.json` (`autoMemoryEnabled: false`). Não salve nada em `~/.claude/` sobre este projeto, nem quando o usuário pedir para "lembrar" algo: grave no `AGENTS.md`, em `docs/` ou no `CONTEXT.md` (`[R-MEMORIA]`).
- A revisão de código do `[R-REVISAO]`, depois de autorizada, é a skill `code-review` em esforço `high`.
- Os hooks (`protecoes/`, ligados em `.claude/settings.json`) bloqueiam o que as regras proíbem. A ferramenta PowerShell é bloqueada inteira: use a Bash.
- Planos do modo de planejamento vão para `docs/planejamentos/`, nunca para `~/.claude/plans/` (`[R-PASSAGEM]`, `[R-FORA-DO-REPO]`).
