# A turn waits for its owner's sign-in

- **Date**: 2026-12-25.
- **Status**: Implemented.
- **Builds on**: [running an agent on its owner's own subscription](2026-12-05-subscription-sign-in.md) and [keeping the sign-in across chats](2026-12-09-kept-subscription-sign-in.md). The rules of neither change: only the vendor's own unmodified CLI signs in, inside a sandbox, and no Claude Code or Antigravity sign-in is ever read or kept.
- **Not covered here**: signing in from Settings, before a task, and a guided form of the sign-in itself. Those are pull request 2573's.

## What was wrong

A task on a plan with no sign-in failed its first turn, then signed in, then sent the message again as a second turn. The page worded the failure as "Waiting for sign-in", but the conversation held two turns, files had to be attached again by hand, a goal round was left to its goal, and a reloaded page no longer sent anything.

## Decision

**The turn waits for the sign-in; it does not fail.** The host already knows, before it starts the CLI, that nobody is signed in. The attempt reports it and waits, holding its lease and its sandbox, and starts the CLI once the login in the chat's sign-in terminal has exited 0. Nothing is sent again, so files, goals and a reloaded page need nothing special. After 15 minutes, about as long as a vendor's one-time code lasts, the turn ends as it did before (`subscription_sign_in_required`), and the failed turn's card and its send-again stay for that case. Stop ends the wait at once.

*Not chosen: the page creates the task, signs in, then sends the message.* A sandbox exists only because a turn was claimed, so this needs a sandbox with no turn, and the message would live only in one browser tab.

*Not chosen: starting the CLI again every few seconds until it is signed in.* Each start replaces every process of the member, the login the owner is in the middle of included.

## How it works

- **The refusal is typed.** The sandbox manager answers a start that finds nobody signed in with the header `X-Sandbox-Sign-In-Required`, whose value is how many sign-ins the chat's member had finished when that start began. The runner never reads the message's text.
- **The manager counts sign-ins.** A sign-in terminal that exits 0 adds one to its member's count. The runner asks for the count once a second at `POST /shared-sandboxes/{chat}/sign-in-wait`, under its session lease, and starts the CLI once each time the count passes the one it last saw. A sign-in that finished between the refused start and the first question is therefore not missed, and one from an earlier turn is not taken for a new one.
- **Still signed out.** When the login exited 0 and the CLI still refuses, the turn waits again, within the same 15 minutes. It cannot loop: each start needs another finished sign-in.
- **The lease.** The heartbeats go on during the wait, so the sandbox is not stopped as idle. A lost lease ends the wait. The agent's own timeout starts after it.
- **Stop.** The manager remembers a Stop that arrives while no CLI runs and says so in its next answer. The runner confirms it with a heartbeat and ends the turn as stopped.
- **A manager that restarts** answers nothing for a while, and the runner asks again. One that has lost the chat's session refuses the question, and the turn goes back to the queue: its next attempt finds the login or waits afresh.
- **Kept sign-ins.** The page hands the new sign-in over at the moment the turn goes on. The start after a wait carries no kept sign-in, since the one in the claim is older than the login just made and could replace it. The start and the page's copy of the login take turns on one lock per member, since a start ends every process of the member, the copy's included.
- **Mixed releases.** The claim says `waits_for_sign_in` when the control plane shows the wait. Without it, from a control plane of an earlier release, the host fails the turn at once, as before: nobody would be told to sign in.
- **A login that ends as the wait does.** The host may have stopped waiting while the page still shows the wait. When the turn then ends signed out within 30 seconds of the login, the page sends the message again, once, as after a sign-in from the failed turn's card. It does not when the turn had gone on.
- **Messages sent into the waiting turn** are held for up to 45 minutes, not 15, so none is dropped before the CLI starts.

## What the owner sees

- The attempt records `lifecycle` `{"phase": "subscription_sign_in_waiting", "runtime": …, "expires_at": …}` when it starts to wait, and `{"phase": "subscription_signed_in", "runtime": …}` when it goes on.
- The job stays `running`. Storing either event sets or clears `agent_attempts.waiting_for_sign_in` and raises the job's revision, and every read of a job, the owner's change stream included, answers `waiting_for_sign_in`. A column, not the newest event, holds it: other events can land during the wait.
- The status pill, the sidebar and the lists read **Waiting for sign-in**. The task page shows the sign-in card and, when it watched the turn start, opens the sign-in once by itself. A page opened during the wait shows the card only, since a login may already be running in another tab.

## Limits

- The turn waits for a sign-in made in its own chat's terminal. One made in another chat, or kept by one, does not wake it.
- The login made during the wait is not masked in that turn's output, as a kept sign-in the claim carries is. The next turn's claim carries it.
- The turn's wall time includes the wait.
- A drain of the host, and the stop of its runner in a deployment, wait for a turn that only waits for a sign-in, for up to 15 minutes. Its owner can stop it.
