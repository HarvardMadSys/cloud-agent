# HybridInference Cloud Agent

[![CI](https://github.com/HarvardMadSys/cloud-agent/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/HarvardMadSys/cloud-agent/actions/workflows/ci.yml?query=branch%3Adev)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12 | 3.13](https://img.shields.io/badge/python-3.12%20%7C%203.13-blue.svg)

[Documentation](https://doc.agent.hybridinference.org/) | [中文文档](https://doc.agent.hybridinference.org/zh_CN/) | [Join Slack](https://join.slack.com/t/hybridinference/shared_invite/zt-4a6csrbu8-JgrTHo_CgcK6G0FnejGwfw)

Self-hosted coding agents that work on your repositories in isolated, retained
sandboxes.

Users give tasks from a web interface. Enrolled hosts run Claude Code, Codex,
pi, OpenCode, or Kilo against the repository, each in its own native session
inside a sandbox that survives between turns. The control plane schedules the
work and streams it to the browser. When asked, the agent opens a pull request
as its owner.

Accounts are Cloud Agent's own, admitted through a waiting list. Every task
runs on a model connection: one its owner adds with their own provider key, or
one the deployment provides.

<!-- TODO: add a screenshot of a chat with its workspace pane. -->

## Features

- **Five agent CLIs, run natively.** Claude Code, Codex, pi, OpenCode, and Kilo
  run as their own CLIs at pinned versions, with their own sessions, tools, and
  plugins.
- **Retained sandboxes.** A chat keeps its container, workspace, and native CLI
  session between turns, so a follow-up continues the same session instead of
  replaying a transcript.
- **Fork.** Branch a chat into a second chat that shares the workspace and runs
  in parallel with its own process and credentials.
- **Pull requests.** Ask in the chat and the agent commits, pushes a branch and
  opens the pull request itself, as you. Its git and `gh` reach GitHub through
  a relay that keeps your GitHub token in the control plane and lets the agent
  act only on the conversation's repository.
  **Review** starts an independent reviewer; **Watch PR and merge** follows
  checks and reviews until the pull request merges.
- **Reusable environments.** Configure a repository's variables, secrets, setup
  scripts, and actions once, test them, and reuse them in new workspaces.
- **Per-user MCP tools.** Each user connects their own MCP servers; sandboxes
  reach them through a scoped relay, with approvals for held tool calls.
- **Automatic memory management.** Agents save lasting rules as you work, and
  every later task follows them. Cloud Agent deduplicates, scopes, and retires
  them itself. See [Memory and prompts](#memory-and-prompts).
- **Automatic prompt optimization.** Each task's prompt is completed with the
  memories that apply to it before the agent starts, and the homepage points
  out what your recent requests left unsaid.
- **Workspace tools.** Browse and open files, run a terminal, and receive
  desktop notifications.
- **Administration.** Manage settings, integrations, sandboxes, hosts, and
  optional server provisioning from an admin dashboard.
- **Isolation.** Each sandbox group runs under Kata Containers with its own
  guest kernel, non-root members, and a network limited to public HTTP(S), one
  DNS resolver, and its relays.

## Status

Cloud Agent is under active development. Releases are immutable artifacts built
from a commit; there are no versioned releases yet, and configuration and APIs
can change between commits. [ENVIRONMENT.md](ENVIRONMENT.md) marks new and
removed settings. [FreeInference](https://freeinference.org) runs a hosted
deployment at [agents.freeinference.org](https://agents.freeinference.org).

## Quick start

Run the complete stack on one machine with Docker 28+, Docker Compose,
`openssl`, `curl`, and Python 3:

```bash
./deploy/local/dev.sh up
./deploy/local/dev.sh smoke
```

Open <http://127.0.0.1:13002>. The stack includes the web app, the account
system, control plane, database, an enrolled host, and all five pinned agent
CLIs. Create the first administrator at `/setup/administrator` with the code the
control plane logs (`./deploy/local/dev.sh smoke` does it for you).
`./deploy/local/dev.sh stop` stops it and keeps its database and sandboxes for
the next start.

The local stack ships no model provider: a task runs once its owner adds a
model connection to a provider the sandbox can reach over public HTTPS. It
verifies integration and the account and session lifecycle, not model quality
or production isolation. To deploy for real, follow
[Running self-hosted](docs/developer/operations.md#running-self-hosted) and
[Before a job can run for real](docs/developer/operations.md#before-a-job-can-run-for-real).
The [local guide](deploy/local/README.md) covers configuration, logs, and
parallel stacks.

To work on the code, install Python 3.12 and [uv](https://github.com/astral-sh/uv):

```bash
make setup-dev
make check   # format, lint, type-check, and test the backend
```

The frontend uses Node.js 22; the
[developer guide](docs/developer/development.md#run-the-relevant-checks) lists
the checks for each area.

## How it works

```mermaid
flowchart TD
    Browser[Browser] --> Web[Next.js web app and BFF]
    Web --> Control[Control plane: API, scheduling, relays]
    Control --> Database[(Agent-owned PostgreSQL)]
    Host[Enrolled host: runner and sandbox manager] <-->|Claims, heartbeats, workspace| Control
    Host -->|Container lifecycle| Sandbox[Retained sandbox group: shared workspace, native CLI sessions]
    Sandbox -->|The owner's provider key, over public HTTPS| Provider[The owner's model provider]
    Sandbox -->|A placeholder, for a model the deployment provides| ModelRelay[Control plane model relay]
    ModelRelay -->|The deployment's provider key| Provided[The deployment's model provider]
    Sandbox -->|Scoped tool credential via relay| MCP[Control plane MCP-only listener]
    Sandbox -->|git and gh with a placeholder credential| GitHubRelay[Control plane GitHub relay]
    GitHubRelay -->|The owner's GitHub token| GitHub[GitHub]
    Sandbox -->|TCP 80 and 443 under host rules| Public[Public IPv4 destinations]
```

The web app, control plane, and hosts are deployed separately. A host enrolls
once, then claims work and reports its capacity through heartbeats. A **job**
records a user task; an **attempt** is one execution of it on one host, under a
lease that fences out stale writes.

A new chat creates a retained container with one member. Its writable layer
holds the workspace and the CLI's native state, so follow-ups reach the live CLI
process, or resume its native session in a replacement process. Fork adds a
member to the same group. See
[native conversation recall](docs/developer/context-recall.md) for the context
states and their limits.

Cloud Agent keeps its own accounts and admission. The owner's provider keeps
the API key's quota and bill, and there is no per-task dollar budget. A
deployment may also provide models of its own: an administrator saves a
provider's endpoint and key once, and every admitted owner runs on the models
that key lists, with no setup, within the key's own budget at the provider.
That key stays in the control plane. The Usage pages show the tokens agents
reported, not a provider bill.

A member sandbox holds the owner's provider key for the turn it runs (on a
provided model, a placeholder only the model relay accepts), a scoped MCP
token, and, when the GitHub relay is configured, a placeholder only the GitHub
relay accepts. It never holds a platform credential or a GitHub token. Read
[SECURITY.md](SECURITY.md) and the
[sandbox network runbook](docs/developer/operations.md#the-sandbox-network)
before deploying for untrusted users.

## Memory and prompts

You should not have to repeat yourself to an agent, or maintain a rules file by
hand. Cloud Agent manages memory and completes each prompt on its own; you can
inspect and override all of it under **Settings > Memory**.

### Automatic memory management

A memory is one lasting rule, such as "Reply in Chinese" or "Run `make check`
before every commit".

- **Saved as you work.** When you ask an agent to remember something, correct
  how it works, or state a stable preference, it saves a memory through the
  platform's `memory_save`, `memory_update`, and `memory_delete` tools. All
  five CLIs get these tools on every task, with no setup.
- **Scoped.** Project memory applies to one repository and takes precedence;
  user memory applies to every project. An agent saves to the task's
  repository unless you say the rule applies everywhere.
- **Kept current.** An agent updates a saved memory instead of adding a
  near-duplicate, and replaces or deletes one that proves wrong. Instructions
  for the current task only, credentials, and facts the code already shows are
  not saved.
- **Bounded.** A scope holds 30 memories of at most 240 characters. When it is
  full, the least recently used memory that an agent saved is archived.
  Memories you wrote or edited are never archived for you.
- **Reversible.** Replaced, deleted, and retired memories stay in an archive
  for 90 days, and you can restore them. You can also add, edit, or delete any
  memory, clear a scope, or turn a scope off.

### Automatic prompt optimization

You write a short request; the agent receives a complete one.

- **Memories are added for you.** When a task starts, the control plane puts
  the repository's and your active memories ahead of your request, repository
  memories and the most recently edited first, up to 12,000 characters. Your
  request always takes precedence over a memory.
- **The homepage suggests what to add.** It reads your latest 50 requests and
  shows up to three suggestions: change requests without a success check,
  failure reports without reproduction steps, and reviews without a stated
  scope. This uses keyword rules, not a model call, and nothing is stored.

Cloud Agent does not rewrite the text of your request: the agent receives it
as you wrote it, after your memories.
[The owner web app](docs/developer/web-app.md#memory-avatars-and-home-suggestions)
documents the limits and the memory API.

## Documentation

| If you want to | Read |
|---|---|
| Set up a checkout and run checks | [Developer guide](docs/developer/development.md) |
| Find the module that owns a change | [Code structure](docs/developer/code-structure.md) |
| Deploy and operate a self-hosted instance | [Operations runbook](docs/developer/operations.md) |
| Look up a configuration value | [ENVIRONMENT.md](ENVIRONMENT.md) |
| Build and deploy a release | [Release guide](deploy/release/README.md) |
| Learn the rules and APIs behind a web app feature | [The owner web app](docs/developer/web-app.md) |
| Browse every guide and the design records | [Documentation index](docs/README.md) |

Read the [developer documentation online](https://doc.agent.hybridinference.org/), also in
[Simplified Chinese](https://doc.agent.hybridinference.org/zh_CN/).
The [sources](docs/developer/index.md) live in this repository; `make docs` builds
the site locally.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) and the
[repository rules](AGENTS.md) before opening a pull request. Report bugs and
ask questions in [GitHub issues](https://github.com/HarvardMadSys/cloud-agent/issues);
report vulnerabilities privately, as [SECURITY.md](SECURITY.md) describes.

## License

[MIT](LICENSE). Cloud Agent was split out of HybridInference in August 2026
and keeps that project's copyright and license. Changing the license needs the
copyright holder's agreement.
