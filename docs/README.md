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
own status line gives. Most are written in Chinese.

### Codebase

- [Restructuring the code: a plan](agents/specs/2026-11-28-code-restructure-plan.md): proposed; nothing has moved yet.

### Sandbox and security

- [Sandbox security model](agents/specs/2026-09-01-agent-sandbox-security-model.zh.md): current security contract; known gaps in §17.
- [Public egress and the accepted owner-key exposure](agents/specs/2026-09-23-agent-public-egress-design.zh-CN.md): implemented; Kata acceptance on the target environment still gates release.

### Chats and agents

- [Native sessions, Fork, and shared workspaces](agents/specs/2026-08-31-native-session-fork-shared-workspace-design.md): implemented.
- [Sandbox group lifecycle state](agents/specs/2026-11-05-group-lifecycle-state.zh-CN.md): implemented.
- [Agent-opened pull requests and the GitHub relay](agents/specs/2026-11-04-agent-native-pull-requests.zh-CN.md): implemented.
- [Computer use in the sandbox](agents/specs/2026-11-02-computer-use-base-capability.md): browser and in-sandbox MCP servers implemented; live view and takeover not built.
- [Agent memory](agents/specs/2026-10-13-memory-redesign.zh-CN.md): core implemented; in-chat controls and instruction-file delivery not built.
- [One-click agent CLI updates](agents/specs/2026-10-15-agent-cli-updates-design.zh-CN.md): implemented.

### Environments, teams and SSH

- [Reusable cloud environments](agents/specs/2026-10-12-repository-environment-design.zh-CN.md): implemented.
- [Teams and team environments](agents/specs/2026-10-15-team-shared-workspace-design.zh-CN.md): implemented; admin recovery when a team's owner loses admission not built.
- [Owner SSH servers](agents/specs/2026-10-15-user-ssh-servers-design.zh-CN.md): implemented.

### Models

- [Owner model connections (bring your own key)](agents/specs/2026-10-27-user-model-connections.zh-CN.md): implemented.
- [Model protocol compatibility](agents/specs/2026-10-28-model-protocol-compatibility.zh-CN.md): implemented; no end-to-end acceptance on real providers or Kata hosts.
- [Provided models and the model relay](agents/specs/2026-11-12-platform-model-relay.zh-CN.md): implemented.
- [Signing in at a model provider for a key](agents/specs/2026-11-28-model-provider-sign-in.md): implemented.
- [A secret for the sign-in provider, kept out of the sandbox](agents/specs/2026-11-29-sign-in-provider-secret.md): implemented.

### Accounts

- [Independent accounts only (Gateway mode removed)](agents/specs/2026-10-30-independent-accounts-only.md): implemented.
- [Account feature parity with HybridInference](agents/specs/2026-10-29-account-feature-parity.zh-CN.md): implemented.

### Compute and hosts

- [Compute resource lifecycle](agents/specs/2026-10-04-compute-resource-lifecycle-design.zh-CN.md): implemented.
- [CloudLab node rotation](agents/specs/2026-10-10-cloudlab-node-rotation-design.zh-CN.md): implemented; staging and two-week unattended acceptance pending.

### Measurement and incidents

- [Platform operation measurement](agents/specs/2026-09-14-platform-operation-measurement-inventory.zh-CN.md): implemented on the server; browser timing not built.
- [Sandbox startup measurement](agents/specs/2026-09-14-sandbox-startup-measurement-design.zh-CN.md): implemented; browser timing and production baselines not done.
- [Sandbox incidents](agents/specs/2026-11-04-sandbox-incidents.md): implemented.
