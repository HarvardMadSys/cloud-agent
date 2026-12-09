# HybridInference Cloud Agent

[![CI](https://github.com/HarvardMadSys/cloud-agent/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/HarvardMadSys/cloud-agent/actions/workflows/ci.yml?query=branch%3Adev)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12 | 3.13](https://img.shields.io/badge/python-3.12%20%7C%203.13-blue.svg)

[Documentation](https://doc.agent.hybridinference.org/) | [中文文档](https://doc.agent.hybridinference.org/zh_CN/) | [Join Slack](https://join.slack.com/t/hybridinference/shared_invite/zt-4a6csrbu8-JgrTHo_CgcK6G0FnejGwfw)

Self-hosted coding agents that work on your repositories in isolated, retained
sandboxes, and get better at working for you with every task.

You give a task from a web interface. An enrolled host runs Claude Code, Codex,
pi, OpenCode, Kilo, Grok Build, Muse Code, or Antigravity against the
repository, in a sandbox that survives between turns. The agent opens a pull
request as you when asked; all but Grok Build, Muse Code, and Antigravity also
remember the rules you gave them earlier.

<!-- TODO: add a screenshot of a chat with its workspace pane. -->

## Why Cloud Agent

![Six tiles: manages its own memory, completes your prompts, reflects how you work, runs the real CLIs, keeps the sandbox, isolates every task](.github/readme/overview.svg)

- **It manages its own memory.** Claude Code, Codex, pi, OpenCode, and Kilo
  save lasting rules as you work, and every later task on any of the five
  follows those rules. Cloud Agent scopes, deduplicates, and retires those
  memories itself. See [Automatic memory management](#automatic-memory-management).
- **It completes your prompts.** A short request reaches the agent with the
  memories that apply to it, and one click rewrites a draft into a full
  prompt. See [Automatic prompt optimization](#automatic-prompt-optimization).
- **It reflects how you work.** Your homepage portrait shows the areas you
  work in, and vibe-coding feedback points out what your recent requests left
  unsaid. See
  [User portrait and vibe-coding feedback](#user-portrait-and-vibe-coding-feedback).
- **It runs the real CLIs.** Claude Code, Codex, pi, OpenCode, and Kilo run
  natively at pinned versions, with their own sessions, tools, and plugins.
  Grok Build, Muse Code, and Antigravity run natively at pinned versions too,
  but only on your own subscription with their vendor, and without memory, MCP
  tools, or Fork yet.
- **It keeps the sandbox.** A chat keeps its container, workspace, and native
  CLI session, so a follow-up continues the session instead of replaying a
  transcript.
- **It isolates every task.** In the production configuration, each sandbox
  group runs under Kata Containers with its own guest kernel, and only a host
  that attests Kata can claim its work. Plain Docker containers, which the
  local stack uses, are for trusted repositories only. No sandbox holds your
  GitHub token or a platform credential.

## Automatic memory management

You should not have to repeat yourself to an agent, or maintain a rules file by
hand. A memory is one lasting rule, such as "Reply in Chinese" or "Run
`make check` before every commit".

![A memory is saved, scoped, kept current, bounded at 30 per scope, and restorable for 90 days](.github/readme/memory.svg)

| What happens | How |
|---|---|
| **Saved as you work** | When you ask an agent to remember something, correct how it works, or state a stable preference, it saves a memory. Claude Code, Codex, pi, OpenCode, and Kilo get the `memory_save`, `memory_update`, and `memory_delete` tools on every task, with no setup. Grok Build, Muse Code, and Antigravity have no MCP relay yet, so they neither save memories nor receive them. |
| **Scoped** | Project memory applies to one repository and takes precedence. User memory applies to every project. An agent saves to the task's repository unless you say the rule applies everywhere. |
| **Kept current** | An agent updates a saved memory instead of adding a near-duplicate, and replaces or deletes one that proves wrong. Credentials and instructions for the current task only are refused. |
| **Bounded** | A scope holds 30 memories of at most 240 characters. When it is full, the least recently used memory that an agent saved is archived. Memories you wrote or edited are never archived for you. |
| **Reversible** | Replaced, deleted, and retired memories stay in an archive for 90 days, and you can restore them. |

You stay in control under **Settings > Memory**: add, edit, or delete any
memory, clear a scope, or turn a scope off.

## Automatic prompt optimization

You write a short request; the agent receives a complete one.

![A short draft is rewritten into a full prompt that you review and run, and the agent receives your memories ahead of it](.github/readme/prompts.svg)

- **Your memories are added for you.** When a task starts on Claude Code,
  Codex, pi, OpenCode, or Kilo, the control plane puts the repository's and
  your active memories ahead of your request, repository memories and the most
  recently edited first, up to 12,000 characters. Your request always takes
  precedence over a memory.
- **Rewrite prompt turns a draft into a full prompt.** It sends the draft to
  the model you have selected and replaces it with a prompt that states the
  objective, requirements, deliverable, and success criteria, without
  inventing facts. With **Ask clarification questions first**, the model asks
  two to four questions and uses your answers. You review the result before
  sending: nothing reaches an agent until you press Run or Send.

A rewrite is one call on your selected model connection: your provider bills
it, or it counts toward your use of a model the deployment provides. The draft
is not stored or logged. Each account may start 30 rewrites an hour, counted
per control-plane process, and run one at a time.
[The owner web app](docs/developer/web-app.md#prompt-rewrite) documents the
rewrite API, and
[Memory](docs/developer/web-app.md#memory-avatars-and-home-suggestions) the
memory limits and API.

## User portrait and vibe-coding feedback

Each time you open the homepage, it reads your latest 50 requests across
projects and reflects back how you work.

![Your portrait, a companion avatar with badges for your work areas, beside vibe-coding feedback cards for your next request](.github/readme/portrait-feedback.svg)

- **Your portrait.** Without a profile photo, your avatar is a generated
  companion, fixed for your account. Its habitat takes the color of the work
  area you ask about most, and badges show your leading areas: backend,
  frontend, testing, debugging, security, data, or deployment. They describe
  topics, not skill.
- **Vibe-coding feedback.** Up to three suggestions say what your recent
  requests left unsaid and what to add next time: a success check or a
  verification step for change requests, reproduction steps for failure
  reports, and a scope for reviews. Each says how many of your recent
  requests it noticed.

Both come from English keyword rules over your own words, not a model call.
Nothing is stored, and memory settings do not affect them.
[The owner web app](docs/developer/web-app.md#avatars-and-home-suggestions)
documents the API.

## More features

- **Fork.** Branch a chat into a second chat that shares the workspace and runs
  in parallel with its own process and credentials. Chats on Grok Build, Muse
  Code, and Antigravity cannot be forked: their protocol (ACP) has no fork.

  ![A fork shares the chat's container and /workspace, with its own CLI process, native session and credentials](.github/readme/fork.svg)

- **Pull requests.** Ask in the chat and the agent commits, pushes a branch,
  and opens the pull request itself, as you. Its git and `gh` reach GitHub
  through a relay that keeps your GitHub token in the control plane and lets
  the agent act only on the conversation's repository. **Review** starts an
  independent reviewer; **Watch PR and merge** follows checks and reviews
  until the pull request merges.

  ![git and gh hold a placeholder; the GitHub relay swaps in your token for the chat's repository, and the pull request opens as you](.github/readme/pull-requests.svg)

- **Reusable environments.** Configure a repository's variables, secrets, setup
  scripts, and actions once, test them, and reuse them in new workspaces.
- **Per-user MCP tools.** Each user connects their own MCP servers. Sandboxes
  reach them through a scoped relay, with approvals for held tool calls.
- **Workspace tools.** Browse and open files, run a terminal, and receive
  desktop notifications.
- **Your models, the deployment's, or your own subscription.** A task runs on
  a model connection: one its owner adds with their own provider key, or one
  the deployment provides. An administrator can also let owners run Claude
  Code, Codex, Grok Build, Muse Code, or Antigravity on their own subscription
  with that agent's vendor; each is off by default, because the vendor's terms
  decide whether a deployment may offer it. Grok Build, Muse Code, and
  Antigravity run on nothing else. See
  [Bring your own subscription](docs/developer/operations.md#bring-your-own-subscription).
- **Administration.** Manage accounts and the waiting list, settings,
  integrations, sandboxes, hosts, and optional server provisioning from an
  admin dashboard.

## Status

Cloud Agent is under active development. Releases are immutable artifacts built
from a commit; there are no versioned releases yet, and configuration and APIs
can change between commits. The [upgrade notes](docs/developer/upgrade-notes.md)
say what an existing deployment must do when it upgrades. [FreeInference](https://freeinference.org) runs a hosted
deployment at [agents.freeinference.org](https://agents.freeinference.org).

## Quick start

Run the complete stack on one machine with Docker 28+, Docker Compose,
`openssl`, `curl`, and Python 3:

```bash
./deploy/local/dev.sh up
./deploy/local/dev.sh smoke
```

Open <http://127.0.0.1:13002>. The stack includes the web app, the account
system, control plane, database, an enrolled host, and the six agent CLIs the
sandbox image pins; no image carries Muse Code or Antigravity, which an
administrator installs under **Admin → Settings → Agent versions**
([Installing Muse Code and Antigravity](docs/developer/operations.md#installing-muse-code-and-antigravity)).
Create the first administrator at `/setup/administrator` with the code the
control plane logs (`./deploy/local/dev.sh smoke` does it for you).
`./deploy/local/dev.sh stop` stops it and keeps its database and sandboxes for
the next start.

The local stack ships no model provider: a task runs once its owner adds a
model connection to a provider the sandbox can reach over public HTTPS. It
runs sandboxes as plain Docker containers, not under Kata, and verifies
integration and the account and session lifecycle, not model quality or
production isolation. To deploy for real, follow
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
  [native conversation recall](docs/developer/context-recall.md) for the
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

Read [SECURITY.md](SECURITY.md) and the
[sandbox network runbook](docs/developer/operations.md#the-sandbox-network)
before deploying for untrusted users.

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
