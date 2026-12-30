# Cloud Agent

<p>
  <a href="https://seas.harvard.edu/"><img src=".github/readme/supporters/seas.svg" height="52" alt="Harvard John A. Paulson School of Engineering and Applied Sciences (SEAS)"></a><a href="https://madsys.seas.harvard.edu/"><img src=".github/readme/madsys.svg" height="52" alt="MaDSys: Measurement and Design of Computer Systems"></a>
</p>

[![CI](https://github.com/HarvardMadSys/cloud-agent/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/HarvardMadSys/cloud-agent/actions/workflows/ci.yml?query=branch%3Adev)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12 | 3.13](https://img.shields.io/badge/python-3.12%20%7C%203.13-blue.svg)

[Documentation](https://doc.agent.hybridinference.org/) | [中文文档](https://doc.agent.hybridinference.org/zh_CN/) | [Join Slack](https://join.slack.com/t/hybridinference/shared_invite/zt-4a6csrbu8-JgrTHo_CgcK6G0FnejGwfw)

**Self-hosted coding agents that learn how you work, and teach you to direct
them better.**

Start a task in the web app and pick an agent: Claude Code, Codex, pi,
OpenCode, Kilo, Grok Build, Muse Code, or Antigravity. Each task runs on your
own hosts, in a sandbox that survives between turns. Ask, and the agent opens
a pull request as you.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/readme/new-task-dark.png">
  <img src=".github/readme/new-task-light.png" alt="The New task page: a prompt in the task box, with its project, branch and agent, suggestions under it, and Nimbo, a small cloud in a crimson scarf, on the edge of the box">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/readme/chat-workspace-dark.png">
  <img src=".github/readme/chat-workspace-light.png" alt="A chat in Cloud Agent: the prompt, the agent's tool calls and summary on the left, and the workspace pane on the right showing the Git diff of its change">
</picture>

## Why Cloud Agent

![Six tiles: improves your agentability, completes your prompts, manages its own memory, bring your own subscription, start from anywhere in a persisted sandbox, isolates every task](.github/readme/overview.svg)

- **It makes you better at directing agents.** Your homepage portrait shows
  where you work. Feedback on your recent requests says what they left out.
  See [Agentability](#agentability).
- **It completes your prompts.** Your memories travel with every request. One
  click turns a draft into a full prompt. See
  [Improve prompt](#automatic-prompt-optimization).
- **It manages its own memory.** Tell an agent a rule once, and every later
  task follows it. Cloud Agent scopes, deduplicates, and retires memories for
  you. See [Automatic memory management](#automatic-memory-management).
- **Bring your own subscription.** Run Claude Code, Codex, Grok Build, Muse
  Code, or Antigravity on your own plan. Sign in from the chat's **Terminal**
  tab. The deployment never pays for your turns. See
  [Bring your own subscription](docs/developer/operations.md#bring-your-own-subscription).
- **Pick up from anywhere.** A chat keeps its sandbox and agent session. Close
  the tab and continue from any browser. Checkpoints let a chat resume on
  another host. See
  [Restorable checkpoints](docs/developer/operations.md#restorable-checkpoints).
- **Every task is isolated.** In production, sandboxes run under Kata
  Containers with their own kernel. No sandbox holds your GitHub token. Use
  the local Docker stack for trusted repositories only.

## Agentability

Agents do their best work on complete requests. Cloud Agent shows you what
yours leave out. Each time you open the homepage, it reads your latest 50
requests across projects.

![Your portrait, a companion avatar with badges for your work areas, beside vibe-coding feedback cards for your next request](.github/readme/portrait-feedback.svg)

- **Your portrait.** With no profile photo, your avatar is a generated
  companion that you choose. Its habitat takes the color of the area
  you ask about most. Badges show your leading areas: backend, frontend,
  testing, debugging, security, data, or deployment. They describe topics, not
  skill.
- **Vibe-coding feedback.** Up to three tips say what your recent requests
  left unsaid. A change request may lack a success check or a verification
  step. A failure report may lack steps to reproduce. A review may lack a
  scope. Each tip says how many of your requests it noticed.

Both come from English keyword rules over your own words. No model is called.
Nothing is stored, and memory settings do not affect them.

## Automatic prompt optimization

You write a short request. The agent receives a complete one.

![Improve prompt turns a short draft into a full prompt that you review and run, and the agent receives your memories ahead of it](.github/readme/prompts.svg)

- **Your memories are added for you.** When a task starts on Claude Code,
  Codex, pi, OpenCode, or Kilo, the control plane puts the repository's
  memories and yours ahead of your request. Repository memories and the most
  recently edited go first, up to 12,000 characters. Your request always wins
  over a memory. See
  [Automatic memory management](#automatic-memory-management).
- **Improve prompt turns a draft into a full prompt.** It sends the draft
  to your selected model. The result states the objective,
  requirements, deliverable, and success criteria. It invents no facts. Turn
  on **Ask clarification questions first**, and the model asks two to four
  questions and uses your answers. The result appears beside your draft, and
  you choose to use it or keep your draft; Revert brings your draft back.
  Nothing reaches an agent until you press Run or Send.

Improve prompt makes one call on your selected model connection. Your
provider bills it, or it counts toward your use of a model the deployment
provides. The draft is not stored or logged. Each account may start 30 prompt
improvements an hour, counted per control-plane process, and runs one at a
time. A task on your own subscription has no model connection, so it does not
offer Improve prompt.

## Automatic memory management

Say a rule once. You should not have to repeat yourself, or keep a rules file
by hand. A memory is one lasting rule, such as "Reply in Chinese" or "Run
`make check` before every commit".

![A memory is saved, scoped, kept current, bounded at 30 per scope, and restorable for 90 days](.github/readme/memory.svg)

| What happens | How |
|---|---|
| **Saved as you work** | Ask an agent to remember something, correct how it works, or state a lasting preference. It saves a memory. Claude Code, Codex, pi, OpenCode, and Kilo get the `memory_save`, `memory_update`, and `memory_delete` tools on every task, with no setup. Grok Build, Muse Code, and Antigravity have no MCP relay yet, so they neither save nor receive memories. |
| **Learned from the agent's own notes** | Claude Code also keeps notes of its own in a chat's sandbox. At the end of each turn Cloud Agent offers them for that repository's memory, marked as imported. No task receives one until you approve it. Anything that runs in the sandbox can write a note, so turn off **Import Claude Code notes** for a repository you do not trust. A memory you edit or delete stays that way. |
| **Scoped** | Project memory covers one repository and takes precedence. User memory covers every project. An agent saves to the task's repository unless you say the rule applies everywhere. |
| **Kept current** | An agent updates a memory instead of adding a near-duplicate. It replaces or deletes one that proves wrong. It refuses credentials and instructions meant only for the current task. |
| **Bounded** | A scope holds 30 memories of at most 240 characters. When it is full, an imported memory is archived first, then the least recently used one an agent saved. Memories you wrote or edited are never archived for you. |
| **Reversible** | Replaced, deleted, and retired memories stay archived for 90 days. You can restore them. |

You stay in control under **Settings > Memory**. Add, edit, or delete any
memory, clear a scope, or turn a scope off.

## More features

- **Fork.** Branch a chat into a second chat from any reply. It gets its own
  copy of the files and runs in parallel in a sandbox of its own, so neither
  chat changes the other's work. **New chat in this workspace** starts a second
  chat on the same files instead. Chats on your own
  subscription cannot be forked yet, because a fork would need its own
  sign-in. Grok Build, Muse Code, and Antigravity speak ACP, which has no
  fork.

  ![A fork gets its own container with a copy of /workspace, its own CLI process, native session and credentials](.github/readme/fork.svg)

- **Pull requests.** Ask in the chat. The agent commits, pushes a branch, and
  opens the pull request as you. Its git and `gh` reach GitHub through a
  relay. The relay keeps your GitHub token in the control plane and lets the
  agent act only on the chat's repository. **Review** starts an independent
  reviewer. **Watch PR and merge** follows checks and reviews until the pull
  request merges.

  ![git and gh hold a placeholder; the GitHub relay swaps in your token for the chat's repository, and the pull request opens as you](.github/readme/pull-requests.svg)

- **Reusable environments.** Set up a repository's variables, secrets, setup
  scripts, and actions once. Test them, then reuse them in new workspaces.
- **Per-user MCP tools.** Each user connects their own MCP servers. Sandboxes
  reach them through a scoped relay, and agents call their tools without
  asking. Grok Build, Muse Code, and Antigravity have no MCP relay yet.
- **Workspace tools.** Browse and open files, run a terminal, and get desktop
  notifications.
- **Your models or the deployment's.** Off your own subscription, a task runs
  on a model connection. Its owner adds one with their own provider key, or
  the deployment provides one.
- **Administration.** An admin dashboard manages accounts and the waiting
  list, settings, integrations, sandboxes, hosts, and optional server
  provisioning.

## Status

Cloud Agent is under active development. Each release is an immutable build
of one commit. There are no versioned releases yet, so configuration and APIs
can change between commits. The [upgrade notes](docs/developer/upgrade-notes.md)
say what an existing deployment must do to upgrade.
[FreeInference](https://freeinference.org) runs a hosted deployment at
[agent.freeinference.org](https://agent.freeinference.org).

## Quick start

You need Docker 28+, Docker Compose, `openssl`, `curl`, and Python 3. Then run
the complete stack on one machine:

```bash
./deploy/local/dev.sh up
./deploy/local/dev.sh smoke
```

Open <http://127.0.0.1:13002>. The stack includes the web app, the account
system, control plane, database, an enrolled host, and the six agent CLIs the
sandbox image pins. No image carries Muse Code or Antigravity. An
administrator installs them under **Admin → Agents**
([Installing Muse Code and Antigravity](docs/developer/operations.md#installing-muse-code-and-antigravity)).
Like Grok Build, they take no model connection. Each runs only on its owner's
own sign-in, once an administrator turns it on
([Bring your own subscription](docs/developer/operations.md#bring-your-own-subscription)).

Create the first administrator at `/setup/administrator` with the code the
control plane logs. `./deploy/local/dev.sh smoke` does it for you.
`./deploy/local/dev.sh stop` stops the stack and keeps its database and
sandboxes for the next start.

The local stack ships no model provider. A task runs once its owner adds a
model connection to a provider the sandbox can reach over public HTTPS.
Sandboxes run as plain Docker containers, not under Kata. The stack verifies
integration and the account and session lifecycle. It does not verify model
quality or production isolation.

To deploy for real, follow
[Running self-hosted](docs/developer/operations.md#running-self-hosted) and
[Before a job can run for real](docs/developer/operations.md#before-a-job-can-run-for-real).
Before you open it to untrusted users, read [SECURITY.md](SECURITY.md) and the
[sandbox network runbook](docs/developer/operations.md#the-sandbox-network).
The [local guide](deploy/local/README.md) covers configuration, logs, and
parallel stacks.

## Architecture

The control plane decides what runs and keeps the records. Each host runs the
agents, in sandboxes that its Sandbox Manager owns. An agent reaches GitHub,
MCP servers, and models the deployment provides through relays, which hold the
real credentials.

![The browser reaches the web app and the control plane's API. The runner on each host claims turns and calls the Sandbox Manager, which runs the agent CLIs in a sandbox. The CLIs reach GitHub, MCP servers and provided models through the control plane's relays](.github/readme/architecture.svg)

The code is three stacks of layers.
[Code structure](docs/developer/code-structure.md) describes the control plane and
the host, and [the web app](docs/developer/web-app.md) describes the web app.

![Three stacks of layers. Web app: app, screens, parts, task, UI, platform, design. Control plane: programs, routes, application, adapters, capabilities, ports, schemas, settings, domain, foundation. Host: programs, supervisor, sessions, sandbox, network, engine, foundation](.github/readme/layers.svg)

## For developers

The [developer README](docs/README.md) explains how Cloud Agent works, how to
set up a checkout and run its checks, and where every guide and design record
lives. Read it, [CONTRIBUTING.md](CONTRIBUTING.md), and the
[repository rules](AGENTS.md) before you open a pull request.

## Questions and bug reports

Report bugs and ask questions in
[GitHub issues](https://github.com/HarvardMadSys/cloud-agent/issues). Every
issue created by an agent must have the `agent` label. Report vulnerabilities
privately, as [SECURITY.md](SECURITY.md) describes.

## Acknowledgements

We thank these organizations for their support of this project:

<p align="center">
  <a href="https://seas.harvard.edu"><img src=".github/readme/supporters/seas.svg" height="44" alt="Harvard John A. Paulson School of Engineering and Applied Sciences (SEAS)"></a>
  &emsp;&emsp;
  <a href="https://www.nvidia.com"><img src=".github/readme/supporters/nvidia.svg" height="44" alt="NVIDIA"></a>
  &emsp;&emsp;
  <a href="https://about.google"><img src=".github/readme/supporters/google.svg" height="44" alt="Google"></a>
  &emsp;&emsp;
  <a href="https://lambda.ai"><img src=".github/readme/supporters/lambda.svg" height="44" alt="Lambda"></a>
</p>

## License

[MIT](LICENSE). Cloud Agent was split out of HybridInference in August 2026.
It keeps that project's copyright and license. Changing the license needs the
copyright holder's agreement.
