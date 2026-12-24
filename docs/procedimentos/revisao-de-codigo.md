# Revisão de código

Vale para qualquer agente e para pessoas. A regra é a `[R-REVISAO]` do [`AGENTS.md`](../../AGENTS.md).

## Quando

Ao terminar uma mudança em código em que um erro passaria despercebido, antes do commit. Texto, documentação e ajuste trivial não precisam. Quem julga é o agente; quem autoriza, antes de **cada** rodada, é o usuário.

## Como

1. Diga o que quer revisar e por quê, e pergunte.
2. Revise em esforço alto. Se der, sem o contexto de quem escreveu (outro agente ou sessão nova).
3. Procure: erro de lógica, casos de borda, quem chama o que mudou, regras do `AGENTS.md`, documentação que ficou errada e teste que passaria mesmo sem a correção.
4. Confirme cada achado com a entrada e o resultado errado. O que não se confirma é dito como suspeita.
5. Mostre os achados; o usuário decide o que corrigir.
6. Achou que vale outra rodada? Explique e pergunte. Senão, diga que para ali.

A revisão não autoriza commit nem push.
