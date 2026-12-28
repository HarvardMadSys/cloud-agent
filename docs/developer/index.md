# HybridInference Cloud Agent

Cloud Agent runs coding agents against a user's repository inside retained
sandbox containers. Users work from a web interface, while enrolled hosts run
Claude Code, Codex, pi, OpenCode, Kilo, Grok Build, Muse Code, or Antigravity.
The control plane coordinates jobs and sessions, and relays the agents' own
pushes and pull requests to GitHub. Accounts are its own: people sign up,
apply through a waiting list and are approved by an administrator. A task runs
on a model connection, one its owner adds with their own provider key or one
the deployment provides through its control-plane model relay, or, where the
deployment allows it, on its owner's own subscription with the agent's vendor.

This site documents the software: running it locally, operating a
deployment, how it works, and contributing. The source is at
[github.com/HarvardMadSys/cloud-agent](https://github.com/HarvardMadSys/cloud-agent),
under the MIT license; bugs and questions go to its
[issue tracker](https://github.com/HarvardMadSys/cloud-agent/issues).

## The web interface

A task starts on the new-task page: a prompt, the repository and branch it
works on, and the agent and model that run it.

![The new-task page: the task list on the left, and in the middle a prompt box with the project, branch, agent and model under it and a Run button](../../.github/readme/new-task-light.png)

A task's page shows the conversation beside its workspace, here the Git
diff of the agent's change.

![A task's page: the prompt, the agent's tool calls and its summary on the left, and the workspace on the right showing the Git diff of its change](../../.github/readme/chat-workspace-light.png)

## Where to start

| If you want to | Start here |
|---|---|
| Run the browser, API, hosts, and sandboxes on one machine | [Local Docker stack](local-stack.md) |
| Set up a checkout, find the code that owns a change, and run checks | [Developer guide](development.md) |
| Find the module that owns a responsibility and follow its dependencies | [Code structure](code-structure.md) |
| Find the table that holds a piece of state, and see what the database enforces by itself | [Database schema](database-schema.md) |
| See the API this service serves, as its committed contract | [Changing an API](development.md#changing-an-api) |
| Send a change | [Contributing](contributing.md) |
| See how a change is reviewed and merged, and what is reviewed every week and month | [Development process](development-process.md) |
| Translate a page, or update a translation after an English edit | [Translating the docs](translations.md) |
| Change the owner web app, and see the rules and APIs behind each feature | [The owner web app](web-app.md) |
| Set up sign-up and the waiting list, and see how a request is admitted | [Accounts and the waiting list](local-accounts.md) |
| See how sandbox groups and Fork work, what each context status means, and why an answer can seem to forget earlier turns | [Native conversation recall](context-recall.md) |
| Report a vulnerability, or see what a deployment must not assume | [Security](security.md) |
| Configure credentials, enroll hosts, qualify Kata, deploy, and migrate | [Operations runbook](operations.md) |
| Add SSH or CloudLab servers, manage their leases, and choose where new sandboxes run | [Compute resources](operations-compute.md) |
| Look up a configuration name, default, or owning component | [Configuration reference](configuration.md) |
| Build release artifacts and deploy them in the required order | [Releases](releases.md) |
| Upgrade an existing deployment | [Upgrade notes](upgrade-notes.md) |
| Roll out without interrupting work, and catch a failed deployment or a stuck queue | [Deployment reliability](deployment-reliability.md) |
| Check a staging deployment end to end, from sign-up to a pull request | [Staging smoke test](smoke.md) |
| Diagnose a runner lease failure, and decide whether the chat can continue | [Runner lease failures](runner-lease-troubleshooting.md) |
| Back up a deployment, restore it, or recover a previous release | [Backup and recovery](disaster-recovery.md) |

## Scope of this site

These pages document the software, not any one installation of it. How end
users work with a particular deployment, which agents and models it offers,
and how to get an account there are the operator's to publish. Design records
in the repository are linked from these pages where they explain the current
design.

```{toctree}
:caption: Getting started
:maxdepth: 2

local-stack
development
code-structure
database-schema
contributing
development-process
translations
```

```{toctree}
:caption: Concepts
:maxdepth: 2

web-app
local-accounts
context-recall
security
```

```{toctree}
:caption: Operations
:maxdepth: 2

operations
operations-compute
configuration
releases
upgrade-notes
deployment-reliability
smoke
```

```{toctree}
:caption: Troubleshooting and recovery
:maxdepth: 2

runner-lease-troubleshooting
disaster-recovery
```
