# Running an agent on its owner's own subscription

- **Date**: 2026-12-05.
- **Status**: Claude Code and Codex implemented, in the same pull request. Grok Build implemented after them, as a new runtime. Muse Code implemented next, as a vendor release each server downloads. Antigravity is a follow-up (below).
- **Builds on**: model connections, which stay the only other source a turn runs on ([operations](../../developer/operations.md#owner-model-connections)).

## Decision

Owners asked to run Claude Code on their own Claude plan, and Codex on their own ChatGPT plan, instead of on an API key. Each vendor's own CLI already signs a person in to their plan. Cloud Agent runs those CLIs, unmodified, inside each chat's sandbox.

So the owner signs in **inside the sandbox, with the vendor's own CLI and its own login command**, as the chat's member, in a terminal the platform only relays. Cloud Agent never holds the login. A turn on a subscription starts the CLI with no key, Base URL, relay, meter or translator, and the CLI reaches its vendor with the login it holds.

A deployment offers it per agent, off by default. The vendor's terms decide whether a hosted deployment may turn it on, so the setting's description and the [operations section](../../developer/operations.md#subscription-sign-in) quote them.

**Not chosen: pasting a token into a form.** For example, the owner would run `claude setup-token` on their own machine and paste the result into Cloud Agent. That is the platform collecting and storing a Claude.ai credential, which Anthropic's [Claude Code legal page](https://code.claude.com/docs/en/legal-and-compliance) forbids. Anthropic allows an end user signing in to the unmodified binary, including where a platform hosts it.

**Not chosen: keeping the login in the member's provider home and filtering what leaves the sandbox.** That home is on the sandbox's disk. A checkpoint commits the container's whole writable layer to object storage with no path filter (`docker commit`), and so does a deletion backup (`docker container export`). A lifecycle archive copies `/agent-state`, where Codex homes are. Filtering would mean rewriting an OCI layer inside the checkpoint pipeline. The platform already keeps every other credential on tmpfs for this reason (a deletion backup records `credentials_tmpfs_excluded`).

**Deferred: a login that survives a stop.** For example, a per-sandbox Docker volume, which no commit, export or archive includes. It would add a mount to container creation, which today refuses every extra mount. Until owners find signing in again after a stop too costly, tmpfs is enough.

**Not chosen: one login for every chat in a group.** All of a group's chats belong to one owner, but each runs as its own UID so that one cannot plant anything in another's private home. A shared login would need a shared readable place.

## The contract, per agent

Each agent is described once, in `cloud_agent_shared/subscriptions.py`:

| | Claude Code 2.1.220 | Codex 0.145.0 | Grok Build 1.0.92 | Muse Code 1.4.25 |
|---|---|---|---|---|
| Account | Claude | ChatGPT | Grok | Meta |
| Login | `claude auth login --claudeai` (paste the code claude.ai shows) | `codex login --device-auth` (enter a one-time code) | `grok login --device-auth` (enter a one-time code) | `muse login` (approve a one-time code) |
| Status | `claude auth status`, exit 0 when signed in | `codex login status`, exit 0 when signed in | none: `session/new` answers `-32000 Authentication required` | none: `session/new` answers `-32000 log in to Muse before opening a session` |
| Where the login is kept | the directory `CLAUDE_SECURESTORAGE_CONFIG_DIR` names | `$CODEX_HOME/auth.json`, a link into the member's tmpfs | the file `GROK_AUTH_PATH` names, in the member's tmpfs | its whole configuration dir: `XDG_CONFIG_HOME` names the member's tmpfs |
| Launch | no `ANTHROPIC_*`, `CLAUDE_CODE_OAUTH_TOKEN` or cloud-provider variable | `-c model_provider="openai" -c forced_login_method="chatgpt"`, no `OPENAI_*` or `CODEX_API_KEY` | `grok agent --no-leader --always-approve --model <id> stdio`, `GROK_DISABLE_API_KEY_AUTH=1`, no `XAI_API_KEY`, `GROK_AUTH`, proxy or OIDC variable | `muse acp --provider meta --model <id> --disable-sandbox --disable-request-user-input`, no `META_API_KEY`, `MUSE_*` routing variable or other provider's key |

The placement was checked against the pinned binaries, with no network:

- **Claude Code** writes its login to `<dir>/.credentials.json.tmp.<random>`, then renames it over `.credentials.json`. A link would therefore be replaced by a file on the disk. It reads `CLAUDE_SECURESTORAGE_CONFIG_DIR` before `CLAUDE_CONFIG_DIR` to choose `<dir>`. With the variable set, `auth status` read a login from that directory only, and `auth logout` removed it there.
- **Codex** opens `auth.json` in place (`OpenOptions` with `truncate`, `write` and `create`, in `codex-rs/login/src/auth/storage.rs`). An API-key login written through the link landed on the stand-in tmpfs, and the home kept only the link. `login status` succeeded, and reported "Not logged in" once the tmpfs was emptied.
- **Grok Build** reads and writes its login at the path `GROK_AUTH_PATH` names, writing a temporary file beside it and renaming it over the login, so both stay on the tmpfs (`xai-grok-login`'s `storage.rs`, read at 1.0.92). With an empty home, the pinned binary answered `initialize` and then `session/new` with `Authentication required`. The sandbox image cannot run a release it has not checked: xAI's installer checks no digest, so the image pins each architecture's binary by its SHA-256.
- **Muse Code** keeps all of its configuration, its login included, under `$XDG_CONFIG_HOME/muse`, and has no variable for the login file alone (1.4.25). So `XDG_CONFIG_HOME` names the member's tmpfs login directory itself, and its sessions go to `XDG_DATA_HOME`, the chat's home on the disk. The tools Cloud Agent sets up for the agent (`gh`, `git`) take their settings from the environment, not from that directory. With an empty home and no network, the release answered `initialize` and then `session/new` with `-32000 log in to Muse before opening a session`.

**Grok Build is a new runtime**, not only a new sign-in: its own ACP session in the host (`runtimes/acp`), a per-chat home under the member's home, and no fork, since ACP has none. Its chats offer no Fork, fork from a turn or side chat, and the control plane refuses a Fork with `fork_unsupported`. It takes no MCP servers, plugins or effort yet, and it is never trusted with the workspace folder, whose `.grok` settings could otherwise redirect its requests and the login with them.

**Muse Code runs on the same ACP session**, with two differences. It reads no instructions from `session/new`, so the session puts the platform's ahead of the first prompt of a new session, and of no other. And no image may carry it: Meta's terms forbid making the downloaded software available to a third party. So it is a *vendor release*: `runtime_catalog` pins each release by the SHA-256 and size of each architecture's file, and an admin installs one from Agent versions, the page that already downloads npm releases to every host. A host fetches it with `curl`, over HTTPS only, and keeps it only if the digest matches. It runs nothing of it but `--version`, with no network, and the check that follows, which cannot reach a model, passes only if the release refuses to open a session with nobody signed in. Until an admin installs a version, a turn on Muse Code fails at preflight with a message that names that page. Each chat copies the binary into its own sandbox, as with any downloaded version, rather than mounting a host directory the sandbox does not allow.

## What Cloud Agent does

- **Settings.** Two per agent in the `Subscription sign-in` category, on the Models tab: a switch, off by default, and up to sixteen model ids.
- **Source.** A turn names a subscription in `model_connection_id` as `sub_<runtime>`. It is no connection: no row, no key, revision 1, Auto effort only. Admission, follow-ups, waiting messages, goal rounds, claims and residencies all ask `require_subscription`, which refuses when the agent is wrong, the offer is off, the model is not listed, or an effort is set. `/v1/agent/config` lists the offers as `subscription_sources`.
- **Claim and residency.** The access carries `subscription: true`, the vendor's origin and no secret. A claim needs a host that advertises `subscription-sign-in-v1`. A residency binds nothing and hands the host an empty credential.
- **Host.** A launch with `inference_subscription` refuses any key, relay or translation. Before the CLI starts, it runs one step as the member. That step creates the chat's login directory, `/run/agent-members/<slot>/logins/<sha256(chat)>`, removes the slot's earlier chats' logins, and links or removes the login file in the home. Every launch's reap, on any source, removes those earlier logins too, before any plugin installer or CLI runs as the member: a slot freed by a deleted chat may next run another, under the same UID. Then it runs the CLI's status command; a non-zero exit ends the turn with `subscription_sign_in_required`. A runner's probe for the chat's live process may only borrow it (`borrow_only`). A launch holding a new residency grant replaces it, a launch on a sign-in included, which carries no key.
- **Fork.** A turn on a subscription is no Fork anchor yet: the control plane refuses it (`fork_unsupported`), and its job view says `native_fork_available: false`, which hides Fork and side chats. A Fork child is a new chat that needs its own sign-in before its CLI can start, and the fork saga starts the child's CLI at once.
- **Sign-in terminal.** `POST /v1/agent/jobs/{id}/terminals` with `sign_in: true` is refused unless the chat runs on an offered subscription and its member has a slot. The sandbox manager then runs the same step followed by the CLI's login command, as the member UID. The terminal has the member's home and pinned PATH, and nothing else: no shell, no environment and no credential.
- **Web app.** The composer lists *model · your Claude plan*. A chat on a subscription shows **Sign in to *account*** in its Terminal tab, with the vendor's steps. Prompt rewriting is not offered, since nothing outside the sandbox can call the model.

## Risks accepted

- **The member can read the login.** The CLI holds it, so anything that runs as the member during a turn can send it out, as with an owner's own key.
- **Signing in again.** A login lasts while the sandbox runs. A stop (30 idle minutes by default), a move to another host, and each new chat mean another sign-in.
- **A sign-in can be cut short.** A sign-in terminal and the chat's turns share the member UID. A new CLI start ends a sign-in still in progress, and a sign-in opened during a turn ends with that turn.
- **The vendor's terms change.** The switch is per agent and off by default. Before turning one on, an administrator reads the terms the operations section links.
- **Each chat carries a vendor release.** Muse Code is in each chat's sandbox disk, so every checkpoint and deletion backup of the chat stores a copy (about 470 MB on amd64) in the deployment's object storage. Lifecycle archives, which copy only `/workspace`, `/agent-state` and the platform's own state, do not.

## Follow-ups

- **Antigravity** (`agy`, Google). `agy acp --login`, and headless `agy -p` with `stream-json`. Google's terms permit wrapping it, forbid using its OAuth tokens outside the runtime or pooling entitlements, and forbid redistributing the binary. So each host installs a pinned release itself, as for Muse Code, from a tar.gz rather than a single binary.
- **Signed-in state before sending.** A status route, so the composer can offer sign-in before a turn fails.
- **Fork of a subscription turn.** Materialize the child's session without starting its CLI: a receipt with no child process and a membership left stopped, so the child's first turn asks its owner to sign in. A side chat needs a way to reach that sign-in.
