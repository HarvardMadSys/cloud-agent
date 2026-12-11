# HybridInference Cloud Agent

[![CI](https://github.com/HarvardMadSys/cloud-agent/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/HarvardMadSys/cloud-agent/actions/workflows/ci.yml?query=branch%3Adev)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12 | 3.13](https://img.shields.io/badge/python-3.12%20%7C%203.13-blue.svg)

[Documentation](https://doc.agent.hybridinference.org/) | [中文文档](https://doc.agent.hybridinference.org/zh_CN/) | [Join Slack](https://join.slack.com/t/hybridinference/shared_invite/zt-4a6csrbu8-JgrTHo_CgcK6G0FnejGwfw)

Self-hosted coding agents that work on your repositories in isolated sandboxes
that stick around, and that get better at working with you on every task.

You hand out tasks from a web app. An enrolled host runs Claude Code, Codex,
pi, OpenCode, Kilo, Grok Build, Muse Code, or Antigravity on your repository,
in a sandbox that's still there between turns. Ask, and the agent opens a pull
request as you. Every agent except Grok Build, Muse Code, and Antigravity also
remembers the rules you've given it before.

<!-- TODO: add a screenshot of a chat with its workspace pane. -->

## Why Cloud Agent

![Six tiles: manages its own memory, completes your prompts, reflects how you work, bring your own subscription, start from anywhere in a persisted sandbox, isolates every task](.github/readme/overview.svg)

- **It manages its own memory.** Claude Code, Codex, pi, OpenCode, and Kilo
  save the rules worth keeping as you work, and every later task follows them,
  whichever of the five runs it. Cloud Agent scopes, deduplicates, and retires
  those memories for you. See [Automatic memory management](#automatic-memory-management).
- **It fills in your prompts.** A short request reaches the agent along with
  the memories that apply to it, and one click turns a rough draft into a full
  prompt. See [Automatic prompt optimization](#automatic-prompt-optimization).
- **It reflects how you work.** The portrait on your homepage shows the kinds
  of work you do most, and automatic feedback on your recent requests helps
  you write better prompts. See
  [User portrait and vibe-coding feedback](#user-portrait-and-vibe-coding-feedback).
- **Bring your own subscription.** Run Claude Code on your Claude plan, Codex
  on your ChatGPT plan, Grok Build on your Grok plan, Muse Code on your Meta
  account, or Antigravity on your Google account. Those last three only run
  this way. You sign in from the chat's **Terminal** tab using the agent's own
  login. That login lives on the running sandbox's tmpfs, never on its disk,
  and never reaches the control plane, so you'll sign in again after the
  sandbox stops (after 30 idle minutes by default). The deployment never pays
  for your turns. Each agent is off until an administrator turns it on,
  because the vendor's terms decide whether a deployment may offer it. See
  [Bring your own subscription](docs/developer/operations.md#bring-your-own-subscription).
- **A persisted sandbox you can start from anywhere.** A chat keeps its
  container, its workspace, and the agent's native session, and no timeout
  deletes them. An idle sandbox stops after 30 minutes by default, and your
  next turn starts it back up. Start a task, close the tab, and pick it up
  later from any browser: a follow-up resumes the same session rather than
  replaying a transcript. With sandbox archives on, every clean stop also
  saves a restorable checkpoint to S3 (unless an administrator turns
  checkpoints off). If a host goes away, the next turn in each stopped chat it
  held restores that sandbox on another host. See
  [Restorable checkpoints](docs/developer/operations.md#restorable-checkpoints).
- **It isolates every task.** In production, each sandbox group runs under
  Kata Containers with its own guest kernel, and only a host that attests Kata
  can pick up its work. The local stack uses plain Docker containers, which
  are only safe for repositories you trust. No sandbox ever holds your GitHub
  token or a platform credential.

## Automatic memory management

You shouldn't have to repeat yourself to an agent or keep a rules file up to
date by hand. A memory is a single lasting rule, like "Reply in Chinese" or
"Run `make check` before every commit".

![A memory is saved, scoped, kept current, bounded at 30 per scope, and restorable for 90 days](.github/readme/memory.svg)

| What happens | How |
|---|---|
| **Saved as you work** | Ask an agent to remember something, correct how it works, or mention a preference that won't change, and it saves a memory. Claude Code, Codex, pi, OpenCode, and Kilo get the `memory_save`, `memory_update`, and `memory_delete` tools on every task, with nothing to set up. Grok Build, Muse Code, and Antigravity don't have an MCP relay yet, so they can't save memories or receive them. |
| **Scoped** | Project memory covers one repository and wins over user memory, which covers all your projects. An agent saves to the task's repository unless you say the rule applies everywhere. |
| **Kept current** | An agent updates a saved memory rather than adding a near-duplicate, and replaces or deletes one that turns out to be wrong. It won't save credentials, or instructions that only matter for the current task. |
| **Bounded** | Each scope holds up to 30 memories of up to 240 characters each. When a scope is full, the agent-saved memory used least recently gets archived. Memories you wrote or edited yourself are never archived for you. |
| **Reversible** | Replaced, deleted, and retired memories stay in an archive for 90 days, and you can bring any of them back. |

You're always in control under **Settings > Memory**: add, edit, or delete any
memory, clear a scope, or switch a scope off.

## Automatic prompt optimization

You write a short request, and the agent gets a complete one.

![A short draft is rewritten into a full prompt that you review and run, and the agent receives your memories ahead of it](.github/readme/prompts.svg)

- **Your memories come along automatically.** When a task starts on Claude
  Code, Codex, pi, OpenCode, or Kilo, the control plane places the
  repository's active memories and yours ahead of your request, up to 12,000
  characters, with repository memories first and the most recently edited
  first within each.
  If your request disagrees with a memory, your request wins.
- **Rewrite prompt turns a draft into a full prompt.** It sends your draft to
  the model you've selected and swaps it for a prompt that spells out the
  objective, requirements, deliverable, and success criteria, without making
  anything up. Turn on **Ask clarification questions first** and the model
  asks you two to four questions first and works your answers in. You review
  the result, and nothing reaches an agent until you press Run or Send.

Each rewrite is one call on your selected model connection, so either your
provider bills it or it counts toward your use of a model the deployment
provides. Drafts aren't stored or logged. Each account can start 30 rewrites
an hour (counted per control-plane process), one at a time. Tasks that run on
your own subscription have no model connection, so they don't offer rewrites.

## User portrait and vibe-coding feedback

Every time you open the homepage, it looks at your 50 most recent requests
across all your projects and reflects back how you work.

![Your portrait, a companion avatar with badges for your work areas, beside vibe-coding feedback cards for your next request](.github/readme/portrait-feedback.svg)

- **Your portrait.** If you haven't set a profile photo, your avatar is a
  generated companion that stays the same for your account. Its habitat takes
  on the color of the work area you ask about most, and badges show your top
  areas: backend, frontend, testing, debugging, security, data, or deployment.
  They describe what you work on, not how good you are at it.
- **Vibe-coding feedback.** Automatic feedback helps you write better prompts.
  Up to three suggestions point out what your recent requests left unsaid and
  what to add next time: a success check or a verification step for change
  requests, steps to reproduce for failure reports, and a scope for reviews.
  Each one says how many of your recent requests it's based on.

Both are worked out from English keyword rules applied to your own words, not
from a model call. Nothing is stored, and your memory settings don't affect
them.

## More features

- **Fork.** Branch a chat into a second one that shares the workspace and runs
  alongside it, with its own process and credentials. You can't fork a chat
  that runs on your own subscription yet, because the fork would need its own
  sign-in. Grok Build, Muse Code, and Antigravity can't fork either: the
  protocol they speak (ACP) doesn't support it.

  ![A fork shares the chat's container and /workspace, with its own CLI process, native session and credentials](.github/readme/fork.svg)

- **Pull requests.** Ask in the chat and the agent commits, pushes a branch,
  and opens the pull request itself, as you. Its git and `gh` talk to GitHub
  through a relay that keeps your GitHub token in the control plane and only
  lets the agent touch the conversation's repository. **Review** starts an
  independent reviewer, and **Watch PR and merge** keeps an eye on checks and
  reviews until the pull request merges.

  ![git and gh hold a placeholder; the GitHub relay swaps in your token for the chat's repository, and the pull request opens as you](.github/readme/pull-requests.svg)

- **Reusable environments.** Set up a repository's variables, secrets, setup
  scripts, and actions once, test them, and reuse them in every new workspace.
- **Per-user MCP tools.** Everyone connects their own MCP servers. Sandboxes
  reach them through a scoped relay, and you approve tool calls that are held
  for review. Grok Build, Muse Code, and Antigravity don't have an MCP relay
  yet.
- **Workspace tools.** Browse and open files, use a terminal, and get desktop
  notifications.
- **Your models or the deployment's.** When a task isn't running on your own
  subscription, it uses a model connection: either one you add with your own
  provider key, or one the deployment provides.
- **Administration.** An admin dashboard covers accounts and the waiting list,
  settings, integrations, sandboxes, hosts, and optional server provisioning.

## Status

Cloud Agent is under active development. Each release is an immutable artifact
built from a commit. There are no versioned releases yet, so configuration and
APIs can change from one commit to the next. The
[upgrade notes](docs/developer/upgrade-notes.md) explain what an existing
deployment needs to do when it upgrades. [FreeInference](https://freeinference.org) runs a hosted
deployment at [agents.freeinference.org](https://agents.freeinference.org).

## Quick start

You can run the whole stack on one machine. You'll need Docker 28+, Docker
Compose, `openssl`, `curl`, and Python 3:

```bash
./deploy/local/dev.sh up
./deploy/local/dev.sh smoke
```

Then open <http://127.0.0.1:13002>. The stack includes the web app, the
account system, the control plane, a database, an enrolled host, and the six
agent CLIs pinned in the sandbox image. Muse Code and Antigravity aren't in
any image; an administrator installs them under
**Admin → Settings → Agent versions**
([Installing Muse Code and Antigravity](docs/developer/operations.md#installing-muse-code-and-antigravity)).
Like Grok Build, they don't use a model connection: each one runs only on its
owner's own sign-in, after an administrator turns it on
([Bring your own subscription](docs/developer/operations.md#bring-your-own-subscription)).
Create the first administrator at `/setup/administrator` using the code the
control plane prints to its log (`./deploy/local/dev.sh smoke` does this for
you). `./deploy/local/dev.sh stop` shuts the stack down and keeps its database
and sandboxes for next time.

The local stack doesn't come with a model provider. A task runs once its
owner adds a model connection to a provider the sandbox can reach over public
HTTPS. Sandboxes run as plain Docker containers rather than under Kata, so the
local stack is good for checking integration and the account and session
lifecycle, not model quality or production isolation. For a real deployment,
follow
[Running self-hosted](docs/developer/operations.md#running-self-hosted) and
[Before a job can run for real](docs/developer/operations.md#before-a-job-can-run-for-real),
and read [SECURITY.md](SECURITY.md) and the
[sandbox network runbook](docs/developer/operations.md#the-sandbox-network)
before you open it to users you don't trust. The
[local guide](deploy/local/README.md) covers configuration, logs, and running
stacks in parallel.

## For developers

The [developer README](docs/README.md) explains how Cloud Agent works, how to
set up a checkout and run its checks, and where to find every guide and design
record. Please read it, [CONTRIBUTING.md](CONTRIBUTING.md), and the
[repository rules](AGENTS.md) before you open a pull request.

## Questions and bug reports

Report bugs and ask questions in
[GitHub issues](https://github.com/HarvardMadSys/cloud-agent/issues). For
security vulnerabilities, please report privately as described in
[SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE). Cloud Agent was split out of HybridInference in August 2026
and keeps that project's copyright and license. The license can only change
with the copyright holder's agreement.
