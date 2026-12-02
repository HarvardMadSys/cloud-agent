# Documentation

Start with the [project README](../README.md) for an overview and the local
quick start.

| Folder | What it holds |
|---|---|
| [developer/](developer/) | The maintained guides, published as the developer site; its [home page](developer/index.md) lists every guide. Start with the [developer guide](developer/development.md), the [code structure](developer/code-structure.md) and the [operations runbook](developer/operations.md). They describe current behavior and change with the code. |
| [agents/specs/](agents/specs/) | Design records: accepted designs that a maintained guide cites, and plans still being carried out. A record describes its design as of its date; the guides and the code describe what runs. |

A record is deleted once its work ships or is superseded and nothing maintained
cites it; git history keeps it. When you add or delete a record, add or remove
its line in the [index below](#design-records). Verification and review
evidence belongs in pull requests. [AGENTS.md](../AGENTS.md#4-workflow) has the
rules. Repository-wide references stay at the root: [AGENTS.md](../AGENTS.md),
[CONTRIBUTING.md](../CONTRIBUTING.md), [ENVIRONMENT.md](../ENVIRONMENT.md) and
[SECURITY.md](../SECURITY.md).

## Design records

Every record in [agents/specs/](agents/specs/), by area, with the status its
own status line gives.

### Codebase

- [Restructuring the code: a plan](agents/specs/2026-11-28-code-restructure-plan.md): proposed; only step 0b, a dead-module deletion, has shipped.

### Teams

- [Teams and team environments](agents/specs/2026-10-15-team-shared-workspace-design.zh-CN.md), in Chinese: implemented; admin recovery when a team's owner loses admission not built.

### Models

- [Signing in at a model provider for a key](agents/specs/2026-11-28-model-provider-sign-in.md): implemented. AGENTS.md §5 relies on its conditions for the sign-in exception.
