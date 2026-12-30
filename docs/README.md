# Cloud Agent for developers

How Cloud Agent works, how to work on its code, and where every guide and
design record lives. The [project README](../README.md) describes what Cloud
Agent does for the people who use it, and how to run it on one machine.

## How it works

```mermaid
flowchart TD
    Browser[Browser] --> Web[Next.js web app and BFF]
    Web --> Control[Control plane: API, scheduling, relays]
    Control --> Database[(Agent-owned PostgreSQL)]
    Host[Enrolled host: runner and sandbox manager] <-->|Claims, heartbeats, workspace| Control
    Host -->|Container lifecycle| Sandbox[Retained sandbox group: shared workspace, native CLI sessions]
    Sandbox -->|The owner's provider key, over public HTTPS| Provider[The owner's model provider]
    Sandbox -->|The owner's own subscription sign-in, over public HTTPS| Vendor[The agent's vendor]
    Sandbox -->|A placeholder, for a model the deployment provides| ModelRelay[Control plane model relay]
    ModelRelay -->|The deployment's provider key| Provided[The deployment's model provider]
    Sandbox -->|Scoped tool credential via relay| MCP[Control plane MCP-only listener]
    Sandbox -->|git and gh with a placeholder credential| GitHubRelay[Control plane GitHub relay]
    GitHubRelay -->|The owner's GitHub token| GitHub[GitHub]
    Sandbox -->|TCP 80 and 443 under host rules| Public[Public IPv4 destinations]
```

The web app, control plane, and hosts are deployed separately.

- **Scheduling.** A host enrolls once, then claims work and reports its
  capacity through heartbeats. A **job** is one turn of a chat: a user message
  and the agent's work on it. An **attempt** is one execution of a job on one
  host, under a lease that fences out stale writes.
- **Sandboxes.** A new chat creates a retained container with one member. Its
  writable layer holds the workspace and the CLI's native state, so follow-ups
  reach the live CLI process, or resume its native session in a replacement
  process. Fork adds a member to the same group. See
  [native conversation recall](developer/context-recall.md) for the
  context states and their limits.
- **Accounts.** Cloud Agent keeps its own accounts, admitted through a waiting
  list.
- **Models and cost.** The owner's provider keeps the API key's quota and
  bill, and there is no per-task dollar budget. For models the deployment
  provides, an administrator saves a provider's endpoint and key once, and
  every admitted owner runs on the models that key lists, within the key's
  own budget at the provider. That key stays in the control plane. A turn on
  an owner's own subscription runs within that plan's limits, and the
  deployment never pays for it. The Usage pages show the tokens agents
  reported, not a provider bill.
- **Credentials.** A member sandbox holds the owner's provider key for the
  turn it runs (on a provided model, a placeholder only the model relay
  accepts; on the owner's own subscription, the login they signed in with,
  kept on tmpfs rather than the sandbox's disk), a scoped MCP token, and,
  when the GitHub relay is configured, a placeholder only the GitHub relay
  accepts. Its network is limited to public HTTP(S), one DNS resolver, its
  relays, and the SSH servers its owner enabled.

Read [SECURITY.md](../SECURITY.md) and the
[sandbox network runbook](developer/operations.md#the-sandbox-network)
before deploying for untrusted users.

## Work on the code

Install Python 3.12 and [uv](https://github.com/astral-sh/uv), then:

```bash
make setup-dev
make check   # format, lint, type-check, and test the backend
```

The frontend uses Node.js 22; the
[developer guide](developer/development.md#run-the-relevant-checks) lists the
checks for each area. Read [CONTRIBUTING.md](../CONTRIBUTING.md) and the
[repository rules](../AGENTS.md) before opening a pull request.

## Documentation

| If you want to | Read |
|---|---|
| Set up a checkout and run checks | [Developer guide](developer/development.md) |
| Find the module that owns a change | [Code structure](developer/code-structure.md) |
| Deploy and operate a self-hosted instance | [Operations runbook](developer/operations.md) |
| Look up a configuration value | [ENVIRONMENT.md](../ENVIRONMENT.md) |
| Run the complete stack on one machine | [Local-stack guide](../deploy/local/README.md) |
| Build and deploy a release | [Release guide](../deploy/release/README.md) |
| Learn the rules and APIs behind a web app feature, such as memory, prompt rewrite, or home suggestions | [The owner web app](developer/web-app.md) |

Read the [developer documentation online](https://doc.agent.hybridinference.org/), also in
[Simplified Chinese](https://doc.agent.hybridinference.org/zh_CN/). Its
[sources](developer/index.md) live in this repository; `make docs` builds the
site locally.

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

- [Restructuring the code: a plan](agents/specs/2026-11-28-code-restructure-plan.md): proposed; steps 0b, 0c, 4a and 4b have shipped.
- [One owner for each thing: a plan for the web app](agents/specs/2026-12-29-web-app-one-owner.md): accepted; step 0 in progress.
- [Layers and platform](agents/specs/2026-12-29-layers-and-platform.md): accepted; its steps are being built.

### Accounts

- [Signing in with an identity provider](agents/specs/2026-12-06-provider-sign-in.md): implemented. AGENTS.md §5 relies on its conditions for signing in through another service.
- [Separate accounts, linked by their owner](agents/specs/2026-12-29-separate-linked-accounts.md): implemented. AGENTS.md §5 relies on it.

### Models

- [Signing in at a model provider for a key](agents/specs/2026-11-28-model-provider-sign-in.md): implemented. AGENTS.md §5 relies on its conditions for the sign-in exception.
- [Setting up models in one click, where the provider makes the account](agents/specs/2026-12-07-model-provider-accounts.md): implemented. It relaxes condition 1 of the record above: the provider may be sent one random handle per owner.
- [Running an agent on its owner's own subscription](agents/specs/2026-12-05-subscription-sign-in.md): implemented for Claude Code, Codex, Grok Build, Muse Code and Antigravity.
- [Keeping a subscription sign-in across an owner's chats](agents/specs/2026-12-09-kept-subscription-sign-in.md): implemented for Codex, Grok Build and Muse Code; never for Claude Code or Antigravity.

### Records of a turn

- [One trajectory](agents/specs/2026-12-29-trajectory.md): in progress.
- [The stages of a turn's startup](agents/specs/2026-12-29-startup-stages.md): steps 1 to 3, 5 and 6 are built; step 4, the Trajectory view, is not.
- [What the service records, and where](agents/specs/2026-12-29-what-is-recorded.md): proposed.

### Memory

- [Importing the memory an agent keeps in its sandbox](agents/specs/2026-12-12-sandbox-memory-import.md): implemented for Claude Code.
