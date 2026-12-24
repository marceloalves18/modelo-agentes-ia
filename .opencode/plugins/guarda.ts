// Hook do opencode: pergunta ao protecoes/guarda.py antes de cada ação e a impede se ele negar.
// Só repassa os dados: as regras ficam todas no guarda.py, iguais para os cinco agentes.
import { Plugin } from "@opencode/plugin"
import { spawnSync } from "node:child_process"
import { fileURLToPath } from "node:url"

// O opencode roda o plugin num servidor em segundo plano: process.cwd() não é a pasta do projeto.
const RAIZ = fileURLToPath(new URL("../..", import.meta.url))

export default Plugin.define({
  id: "guarda",
  async setup(ctx) {
    await ctx.tool.hook("execute.before", (event) => {
      const guarda = spawnSync("git", ["-c", "alias.guarda=!sh protecoes/iniciar.sh", "guarda", "opencode"], {
        cwd: RAIZ,
        // A pasta em que os caminhos relativos da ação são resolvidos.
        input: JSON.stringify({ tool: event.tool, input: event.input, cwd: ctx.location?.directory ?? RAIZ }),
        encoding: "utf8",
      })
      // Sem git, status é null: também impede.
      if (guarda.status !== 0) throw new Error(guarda.stderr || "Bloqueado: o hook do projeto não rodou.")
    })
  },
})
