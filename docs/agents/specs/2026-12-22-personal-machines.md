# Personal machines: ownership and claim isolation (pilot slice)

Issue #476 lets an account run its chats on a machine it owns while the hosted
control plane keeps sign-in, scheduling, model and MCP authority, transcripts
and publishing. This record covers the first slice only: who owns a machine,
which chats may run on it, and the claim rules that keep each owner's work on
its own side. It is off by default, behind the administrator setting
**Personal machines (pilot)** (`hosts.personal_machines`).

## Ownership

- `agent_runner_hosts.owner_user_id` names the account whose machine a host
  is. Empty is a host of the managed pool, which every existing host is.
- The owner comes from the enrollment token
  (`agent_host_enroll_tokens.owner_user_id`). It never changes: enrolling a
  name again under another owner's token, the managed pool's, or none is
  refused (`HOST_IDENTITY_CONFLICT`, 409 at `/register`) before the existing
  credential or any lease is touched. Registrations of one name are
  serialized, also before its row exists, and the upsert checks the owner
  again.
- `agent_threads.personal_host` names the owner's machine a chat runs on.
  Empty is the managed pool. `create_job` writes it once, only for an enrolled
  machine of the chat's owner that is not disabled; a Fork or side chat copies
  its source's, since it joins the source's group.

## Claim rules

Inside the claim transaction, for every kind of turn (a new chat, a retained
group, a `cold` group's restore, a silent Host's stopped group):

- a managed host claims only chats that name no machine, whatever the
  setting, so a chat that names one waits and never falls back to the pool;
- a personal machine claims only while the setting is on, and then only turns
  whose chat names it and whose chat and turn belong to its owner;
- a group a personal machine holds moves to no other host, whatever its chat
  names. Its checkpoint does not count as covering it, so revoking or removing
  the machine leaves it `stopped` and bound to the name (a removal needs
  "leave unmoved"), and the owner's machine, enrolled again, continues it;
- the operator's pin for new groups (`active_host`) applies to the managed
  pool only;
- a personal machine takes no environment test or prebuild, and is no
  destination when a managed host moves its groups out.

Revoking a machine (`disabled`) already stops its claims and authentication.

## Not in this slice

Owner-facing machine APIs and pairing, separate Host and broker credentials
per machine, the outbound transport, installer and readiness checks, the
**Run on** choice and machine pages in the web app, admission checks against
the setting, keeping queued personal turns out of managed autoscaling and
fleet readiness, revoking an account's machines when the account is ended, and
the acceptance runs on real hardware. Each follows in its own pull request.
