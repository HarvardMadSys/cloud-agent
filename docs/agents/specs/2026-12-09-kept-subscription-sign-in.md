# Keeping an owner's subscription sign-in across their chats

- **Date**: 2026-12-09.
- **Status**: Implemented for Codex, Grok Build and Muse Code. Since 2026-12-19 always on wherever the agent is offered on owners' subscriptions (no switch), and a Terminal sign-in is kept the moment it succeeds. Never for Claude Code or Antigravity.
- **Builds on**: [running an agent on its owner's own subscription](2026-12-05-subscription-sign-in.md), where each chat signs in for itself and the login lasts while the chat's sandbox runs.

## Decision

Owners asked for one sign-in per account instead of one per sandbox. A sign-in lasted while the chat's sandbox ran, so every new chat, every stop after 30 idle minutes and every move to another host asked for another.

So, for every agent whose vendor does not forbid it, Cloud Agent keeps each owner's sign-in to it, encrypted, and writes it into the owner's other chats before their CLI starts. The login stays the CLI's own: the CLI's own login command makes it, in a chat's sandbox. Only the one file holding it travels: Codex's and Grok Build's `auth.json`, and Muse Code's `muse/auth.json`.

**Never for Claude Code or Antigravity.** Anthropic forbids a third party to collect, store or intermediate Claude.ai credentials or session tokens. Google forbids using Antigravity's credentials (such as its OAuth tokens) in software outside the Antigravity runtime ([operations](../../developer/operations.md#bring-your-own-subscription)). Neither agent's sign-in is ever kept. For the others, OpenAI asks a hosted service to be approved before it offers ChatGPT sign-ins, xAI says nothing either way, and Meta's terms call for its written permission before Muse Code serves anyone else. An administrator reads those terms before offering the agent at all.

**No switch (2026-12-19).** Owners asked for keeping without an option, and for a sign-in to reach their other chats at once. Keeping was first behind a switch per agent, off by default, and a sign-in reached the other chats only at the end of the chat's next turn. Now an agent offered on owners' subscriptions keeps their sign-ins, and the Terminal sign-in is kept as soon as its login command succeeds.

**Only a sign-in made to be kept.** Before the owner signs in, a chat's Terminal tab says whether the sign-in is kept for their other chats or stays in the chat's sandbox. A sign-in made where nothing was kept, or before keeping existed, was made under "this service never receives it", so the service never does receive it. The host never reads it for keeping, and a kept sign-in never replaces it.

**Not chosen: a login that survives a stop, per chat** (the first design's deferred option). It would keep a chat signed in after a stop, but each new chat would still ask for a sign-in, and that is what owners asked to end.

**Not chosen: keeping the CLI's whole state.** Only the login file is kept. A CLI's settings, sessions and account details stay in the chat, so nothing that a repository or a turn writes there reaches another chat, except the login itself.

**Not chosen: a 409 for a refused copy.** The host reads a 409 from the control plane as a lost lease and stops the turn. So a refresh that another chat replaced first is answered 200 with `kept: false`.

## The protocol

Beside the login, in the member's login directory on its tmpfs, the chat's *marker* (`.kept-login`) says where the login comes from:

| Marker | The chat's login |
|---|---|
| a kept file's SHA-256 | descends from that kept file: the one the chat last took from the control plane or gave it |
| `new` | a sign-in the owner made in the chat's Terminal while the deployment kept the agent's sign-ins, not kept yet |
| none | the chat's own, made where nothing was kept: never read for keeping, never replaced |

A Terminal sign-in sets the marker once the CLI's login command succeeds. The marker is `new` where the control plane says the deployment keeps the agent's sign-ins (`keep` on the terminal's sign-in), and there is none where it does not. A login command that fails leaves the marker as it was. Where the deployment keeps nothing for the agent, a claim carries no `kept_login`, and the host neither reads nor writes a login.

**Out, at once.** When a sign-in terminal's login exits 0, the web app asks the control plane to keep it (`POST /v1/agent/jobs/{job_id}/kept-sign-in`, the chat's owner only). The control plane asks the chat's sandbox manager for the member's login (`POST /shared-sandboxes/{thread}/new-sign-in`), with no lease, as the sign-in terminal itself needs none: the host reads it as the member only while the marker is `new`, never a refresh of a kept file and never the chat's own. As it hands the login over, the host marks the chat with its SHA-256, only while the chat still holds that same sign-in marked `new` (a regular file of at most 64 KiB whose SHA-256 is the one read): a sign-in made again or refreshed meanwhile, or one a turn's end gave first, is left as it is and not handed over. Marking before the store is what a turn's end does with a new sign-in: a refresh of it is then always sent with that copy as its base, so it never lands over a Forget made meanwhile. The control plane stores it with no base, fenced by the job's owner rather than a lease. Where it certainly stored nothing (not the owner's job, the agent's subscription paused, not a whole login), it gives the copy back (`give_back`), and the host marks the chat `new` again, only while its marker is still that SHA-256, for the next turn's end. A store that failed otherwise keeps the mark, and the chat's next start restores the kept sign-in, renews it or drops it. The web app sends a failed message again only once this answered, so the resent turn starts with the sign-in kept. A turn that [waits for the sign-in](2026-12-25-turn-waits-for-sign-in.md) starts its CLI at the same moment: that start carries no kept sign-in, and it and the copy take turns, since a start ends every process of the member.

**Out, at the end of a turn.** Refreshes, and a new sign-in the step above did not reach (the page closed, or the host did not answer), go here. While the turn still holds its lease and its member, the host reads the login as the member. It reads only the one file, as a regular file of at most 64 KiB, and sends it only whole: a JSON object, as every CLI's login file is. A file cut short because its CLI was rewriting it as it was read is left for the next turn's end.

- A new sign-in is sent with no base. The host marks the chat with its SHA-256 *before* it sends it, so a later refresh of it is always sent with that copy as its base, even when the mark after the answer would have failed or the answer was lost: a refresh sent with no base would be stored over a Forget made meanwhile and reach the owner's other chats. A new sign-in the control plane certainly did not store is marked `new` again, and the next turn's end gives it again: one it does not take (`kept: false`), one whose upload never reached it (no connection was made), and one it refused with a 4xx status, a lost lease's 409 included. One whose answer may have been lost (a read timeout, a connection dropped mid-answer, or a 5xx, which a proxy or a failure after the copy was stored may send) keeps its mark, and the chat's next start restores the kept sign-in, renews it, or drops it, as the table below says.
- A login that descends from a kept file is sent once it differs from that file (the CLI refreshed it), with that file's SHA-256 as its base.

The control plane stores the copy encrypted, under the user credential key in a domain of its own (`cloud-agent/subscription-login/v1`), one row per owner and agent. It decides by compare-and-swap. It takes a copy with no base, or one whose base is the stored copy's SHA-256, and answers `kept: true`; the host then marks the chat with the copy's SHA-256 (a new sign-in's is marked already). It refuses any other copy (`kept: false`), because another chat's refresh or sign-in came first, and the marker stays as it was.

The row remembers the SHA-256s of the last 32 copies it held. One of them given again changes nothing and is answered `kept: true`. That happens when a chat's marker was not written after the control plane took its copy, or the answer was lost. The chat marks the copy, and its next start restores the kept one or drops it. Sent again with no base and stored, the stale copy would undo a Forget or a newer refresh. The kept copy itself, given again, is stored again, which re-encrypts it after a key change.

**In, before the CLI starts.** This happens once per process, after the slot's reap and before the CLI's status check. The claim carries what the control plane holds (`kept_login`: `kept` with the file, `forgotten`, `none`, or `off`), and the host applies `kept_login_action`:

| Held | The chat's login | What the host does |
|---|---|---|
| kept | none, or one that descends from an older kept file | writes the kept file and marks it (`restore`) |
| kept | the kept file itself | marks it (`mark`) |
| kept | a refresh of the kept file, a new sign-in, or the chat's own | nothing |
| forgotten | one that descends from a kept file, refreshed or not | removes it and its marker (`forget`) |
| forgotten | a new sign-in, or the chat's own | nothing: a new sign-in is kept at the end of the turn |
| none | one that descends from a kept file | marks it `new` (`renew`), so it is kept again; a marker with no login left goes (`forget`) |
| off | one that descends from a kept file, refreshed or not | removes it and its marker (`forget`) |
| off | a new sign-in, or the chat's own | nothing; and the end of the turn gives nothing |

`none` means the owner has no row, or the row no longer decrypts (after a key change). `off` means that the deployment does not keep the agent's sign-ins now: the agent's subscription is paused.

**Forget.** Settings → Models lists each agent whose sign-in is kept for the owner, with **Forget**. Forget clears the row's copy and leaves the row as a tombstone. Pausing the agent's subscription forgets nothing. While keeping is off, claims say so (`off`): a chat that holds a copy drops it at its CLI's next start, and no turn's end gives anything. A refresh that a chat sends after a Forget names a base that the tombstone refuses.

## What Cloud Agent does

- **Settings.** None of its own: an agent offered on owners' subscriptions (`subscription.<agent>.enabled`) keeps their sign-ins where its vendor allows it. The switch that came first (`subscription.<agent>.keep_sign_in`) is gone; a stored value of it is ignored.
- **Storage.** `agent_subscription_logins` (migration 0145) holds the owner, the agent, the encrypted file and its SHA-256 (both, or neither for a tombstone), the SHA-256s of the last 32 copies it held, and when the row changed. A turn's upload is fenced by the attempt's live lease, as every host write is, and a Terminal sign-in by the job's owner; either is taken only for a job on that agent's subscription.
- **Claim.** A claim of a turn on a kept agent's subscription carries `kept_login`, which no repr shows. The host's redactor masks the file whole, line by line, and each of its long string values.
- **Routes.**
  - For the host: `POST /v1/agent/worker/jobs/{id}/subscription-login`.
  - For the owner: `GET /v1/agent/subscription-logins` (the agent, the account and when, never the file), `DELETE /v1/agent/subscription-logins/{runtime}`, and `POST /v1/agent/jobs/{job_id}/kept-sign-in`, which keeps the chat's new Terminal sign-in and answers only `kept`.
  - `/v1/agent/config` lists the kept agents as `kept_sign_in_runtimes`.
- **Host.**
  - The sandbox manager's `POST /shared-sandboxes/{thread}/kept-login` reads or marks a member's login, under the turn's lease and never while a turn runs. Its `POST /shared-sandboxes/{thread}/new-sign-in` takes only a new sign-in, marking it as it is taken, or gives one back, with no lease, at the member's slot as the control plane names it.
  - Every step runs as the member, from `/`, with the file on stdin or stdout, never in an argument or the environment.
  - A link where the file or its directory should be is replaced, never followed.
  - A claim's `kept_login` that the host cannot read (a newer control plane's) is dropped with a warning that names no value. The turn runs on its chat's own sign-in.
- **Web app.** The chat's Terminal tab says that the sign-in is kept for the owner's other chats, and where to forget it. Settings → Models lists the kept sign-ins, with Forget.

## Risks accepted

- **One chat can change every chat's sign-in.** Anything that runs as the member of one of the owner's chats can rewrite the login file, and the end of the turn keeps the rewritten file for the owner's other chats. As before, it can also send the login out.
- **Concurrent refreshes.** Two chats that refresh the same kept file each get a new login from the vendor. The first to end its turn is kept, and the other chat takes it at its next start. A vendor that rotates refresh tokens may sign that other chat out until then.
- **The latest sign-in wins.** A sign-in in any chat replaces the kept one, whatever the other chats hold.
- **Forget takes effect at each chat's next CLI start**, not at once. A running chat keeps using the copy it holds until then.
- **Muse Code's login file alone** has not been checked with a signed-in Meta account. If Muse Code needs more of its configuration directory to stay signed in, a chat that takes the kept file still asks for a sign-in.
- **The vendors' terms.** Keeping a sign-in means that this service stores the owner's vendor credential and writes it into other sandboxes, which a vendor's terms may not allow for a hosted service. There is no switch to keep an agent offered without it: the agent's own switch, off by default, says so.
