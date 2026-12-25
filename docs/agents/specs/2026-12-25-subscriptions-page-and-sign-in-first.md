# Subscriptions in Settings, and signing in before the first turn fails

- **Date**: 2026-12-25.
- **Status**: In progress, in four pull requests (below).
- **Builds on**: [running an agent on its owner's own subscription](2026-12-05-subscription-sign-in.md) and [keeping the sign-in across chats](2026-12-09-kept-subscription-sign-in.md). Neither one's rules change: only the vendor's own unmodified CLI signs in, inside a sandbox, and no Claude Code or Antigravity sign-in is ever read or kept.

## What is wrong today

1. Settings → Models shows sign-ins only once one is kept, and offers only Forget. Nothing there says which subscriptions exist or lets an owner sign in.
2. A task on a plan with no sign-in fails its first turn, then signs in, then sends the message again as a second turn. The page words the failure as "Waiting for sign-in", but the conversation holds two turns, files have to be attached again by hand, and a reloaded page no longer sends anything.
3. The owner signs in in a bare terminal: they find a link in it, and for Claude Code and Antigravity paste a code into it.

## Decisions

**The turn waits for the sign-in; it does not fail.** The host already knows, before it starts the CLI, that nobody is signed in. The attempt then reports it and waits, holding its lease and its sandbox, and starts the CLI once the sign-in terminal's login has exited 0. Nothing is sent again, so files, goals and a reloaded page need nothing special. After 15 minutes, about as long as a vendor's one-time code lasts, the turn ends as it does today (`subscription_sign_in_required`), and today's card and send-again stay for that case. Stop ends the wait at once.

*Not chosen: the page creates the task, signs in, then sends the message.* A sandbox exists only because a turn was claimed, so this needs a sandbox with no turn, and the message would live only in one browser tab.

*Not chosen: letting a sign-in terminal create the member's home before the first turn.* The waiting turn has already made it.

**A guided sign-in over the same terminal.** The page reads the login's own output and shows its link as a button, its one-time code with Copy, and a box for the code the vendor gives back, which is written to the terminal as if typed there. The terminal itself stays one click away, and opens by itself when the output is not understood. A link becomes a button only when it is `https` on a host of that agent's vendor.

**Settings lists every subscription the deployment offers**, signed in or not. For an agent whose sign-ins are kept, Sign in runs there, with no task: a host starts a disposable sandbox with no repository, runs the CLI's own login in it, hands over the one login file as a chat's Terminal sign-in does, and removes the sandbox. For Claude Code and Antigravity the row says that each task signs in on its own, and starts a task.

**Left out of the proposal this came from:**

- Turn counts per plan: the Usage page has them.
- A cooldown read from rate-limit errors: no vendor's wording has been recorded yet.
- Several accounts per vendor: it changes the key of `agent_subscription_logins`, and nobody has asked for it.
- One picker in place of two modes: the new-task model menu already lists plans beside the other models, with the sign-in's state.

## Contracts

### The waiting turn (PR A)

- The attempt appends `lifecycle` `{"phase": "subscription_sign_in_waiting", "runtime": …, "expires_at": …}` when it starts to wait, and `{"phase": "subscription_signed_in", "runtime": …}` when it goes on.
- The sandbox manager records that a member's sign-in terminal exited 0. The runner waits on that, never by starting the CLI over and over.
- The job stays running. While it waits, its state reads "Waiting for sign-in" wherever a task's state is shown, and the task page opens the sign-in once by itself, as it does for a failed turn today.

### A sign-in with no task (PR C)

- `POST /v1/agent/subscription-logins/{runtime}/sign-in` starts one, or answers the one already running for that agent. Refused for an agent whose sign-ins are not kept.
- `GET /v1/agent/subscription-logins/sign-ins/{id}` answers it, and `DELETE` cancels it.
- All three answer `{id, runtime, state, output, error, expires_at}`. `state` is `queued`, `running`, `succeeded`, `failed` or `cancelled`; `output` is what the login printed so far, at most 16 KiB, and empty once it ended; `error` is a code, or null.
- An owner has at most one at a time. It ends after 15 minutes. The login file is stored under the run's own lease, as a sign-in with no base, and appears in no log, answer or event.
- It takes a host slot, and has a worker of its own on the host: an environment prebuild must not hold it up, nor it a prebuild.

### The guided sign-in (PR B)

- `readSignIn(runtime, output)` in `lib/signIn/` answers `{ url, code, pastesCode }`, from output with its terminal control sequences removed.
- `<GuidedSignIn>` takes `runtime`, `agent`, `account`, `output`, `state`, and `onSubmitCode` for an agent that pastes a code back. It knows neither terminals nor requests, so the Terminal tab and Settings (PR D) both use it.

## What the CLIs print

Recorded on 2026-12-25 with the sandbox image's versions, in empty homes. A login wider than the terminal is not wrapped by the CLI.

- **Claude Code 2.1.337**, `auth login --claudeai`: the link, as an OSC 8 hyperlink whose text is the same link in colour, then `Paste code here if prompted > `.
- **Codex 0.174.0**, `login --device-auth`: `https://auth.openai.com/codex/device`, then a code such as `M14J-DLZ4Y`, each on a line of its own and coloured; "expires in 15 minutes". The same without a terminal.
- **Grok Build 1.0.92**, `login --device-auth`: `https://accounts.x.ai/oauth2/device?user_code=EK73-SH4Q`, then the code on a line of its own. The same without a terminal.
- **Muse Code and Antigravity**: not recorded, since neither may be downloaded here. The terminal opens if their output is not understood.
