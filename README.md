# HybridInference Cloud Agent

<p>
  <a href="https://seas.harvard.edu/"><img src=".github/readme/supporters/seas.svg" height="52" alt="Harvard John A. Paulson School of Engineering and Applied Sciences (SEAS)"></a><a href="https://madsys.seas.harvard.edu/"><img src=".github/readme/madsys.svg" height="52" alt="MaDSys: Measurement and Design of Computer Systems"></a>
</p>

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

![Six tiles: manages its own memory, completes your prompts, reflects how you work, bring your own subscription, start from anywhere in a persisted sandbox, isolates every task](.github/readme/overview.svg)

- **It manages its own memory.** Claude Code, Codex, pi, OpenCode, and Kilo
  save lasting rules as you work, and every later task on any of the five
  follows those rules. Cloud Agent scopes, deduplicates, and retires those
  memories itself. See [Automatic memory management](#automatic-memory-management).
- **It completes your prompts.** A short request reaches the agent with the
  memories that apply to it, and one click rewrites a draft into a full
  prompt. See [Automatic prompt optimization](#automatic-prompt-optimization).
- **It reflects how you work.** Your homepage portrait shows the areas you
  work in, and automatic feedback on your recent requests helps you improve
  your prompting skill. See
  [User portrait and vibe-coding feedback](#user-portrait-and-vibe-coding-feedback).
- **Bring your own subscription.** Run Claude Code on your Claude plan, Codex
  on your ChatGPT plan, Grok Build on your Grok plan, Muse Code on your Meta
  account, or Antigravity on your Google account; the last three run on
  nothing else. You sign in from the chat's **Terminal** tab with the agent's
  own login. That login lives on the running sandbox's tmpfs, never on its
  disk, and doesn't reach the control plane, so you'll sign in again after the
  sandbox stops (after 30 idle minutes by default). The exception is Codex,
  Grok Build, and Muse Code when an administrator turns on kept sign-ins (off
  by default): Cloud Agent then stores your login encrypted and reuses it in
  your later chats. The deployment never pays
  for your turns. An administrator turns each agent on; each is off by
  default, because the vendor's terms decide whether a deployment may offer
  it. See
  [Bring your own subscription](docs/developer/operations.md#bring-your-own-subscription).
- **A persisted sandbox you can start from anywhere.** A chat keeps its
  container, workspace, and the agent's native session, and no timeout
  deletes them: an idle sandbox stops after 30 minutes by default, and the
  next turn starts it again. Start a task, close the tab, and continue it
  later from any browser; a follow-up resumes the same session instead of
  replaying a transcript. With sandbox archives on, each clean stop also
  saves a restorable checkpoint to S3 unless an administrator turns
  checkpoints off, so when a host leaves, the next turn of each stopped chat
  it held restores that sandbox on another host. See
  [Restorable checkpoints](docs/developer/operations.md#restorable-checkpoints).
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
per control-plane process, and run one at a time. A task on your own
subscription has no model connection, so it offers no rewrite.

## User portrait and vibe-coding feedback

Each time you open the homepage, it reads your latest 50 requests across
projects and reflects back how you work.

![Your portrait, a companion avatar with badges for your work areas, beside vibe-coding feedback cards for your next request](.github/readme/portrait-feedback.svg)

- **Your portrait.** Without a profile photo, your avatar is a generated
  companion, fixed for your account. Its habitat takes the color of the work
  area you ask about most, and badges show your leading areas: backend,
  frontend, testing, debugging, security, data, or deployment. They describe
  topics, not skill.
- **Vibe-coding feedback.** Automatic feedback helps you improve your
  prompting skill. Up to three suggestions say what your recent requests left
  unsaid and what to add next time: a success check or a verification step for
  change requests, reproduction steps for failure reports, and a scope for
  reviews. Each says how many of your recent requests it noticed.

Both come from English keyword rules over your own words, not a model call.
Nothing is stored, and memory settings do not affect them.

## More features

- **Fork.** Branch a chat into a second chat that shares the workspace and runs
  in parallel with its own process and credentials. Chats on your own
  subscription cannot be forked yet, since a fork would need a sign-in of its
  own, and the protocol Grok Build, Muse Code, and Antigravity speak (ACP) has
  no fork.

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
  Grok Build, Muse Code, and Antigravity have no MCP relay yet.
- **Workspace tools.** Browse and open files, run a terminal, and receive
  desktop notifications.
- **Your models or the deployment's.** Off your own subscription, a task runs
  on a model connection: one its owner adds with their own provider key, or
  one the deployment provides.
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
Like Grok Build, they take no model connection: each runs only on its owner's
own sign-in, once an administrator turns it on
([Bring your own subscription](docs/developer/operations.md#bring-your-own-subscription)).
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
[Before a job can run for real](docs/developer/operations.md#before-a-job-can-run-for-real),
and read [SECURITY.md](SECURITY.md) and the
[sandbox network runbook](docs/developer/operations.md#the-sandbox-network)
before deploying for untrusted users. The [local guide](deploy/local/README.md)
covers configuration, logs, and parallel stacks.

## For developers

The [developer README](docs/README.md) explains how Cloud Agent works, how to
set up a checkout and run its checks, and where every guide and design record
lives. Read it, [CONTRIBUTING.md](CONTRIBUTING.md), and the
[repository rules](AGENTS.md) before opening a pull request.

## Questions and bug reports

Report bugs and ask questions in
[GitHub issues](https://github.com/HarvardMadSys/cloud-agent/issues); report
vulnerabilities privately, as [SECURITY.md](SECURITY.md) describes.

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

[MIT](LICENSE). Cloud Agent was split out of HybridInference in August 2026
and keeps that project's copyright and license. Changing the license needs the
copyright holder's agreement.
