"""The control plane's own database: job, thread, attempt and host state.

Owned outright by this service, which is why the attempt fence lives here.

**Lock order.** A transaction that locks more than one of these rows takes
them in this order, skipping the ones it does not need. Two writers that take
the same two rows in opposite orders deadlock, and Postgres aborts one of them:

1. the runner policy lock (``lock_runner_policy``: shared to act on the
   policy, exclusive with the row to change it), then the compute topology
   fence;
2. a Fork operation;
3. the attempt;
4. the conversation (``agent_threads``), several in id order;
5. its jobs, several in id order;
6. the conversation's sandbox membership, several in thread id order;
7. the sandbox group, several in id order;
8. the runner host row, then the enrollment tokens issued for it.

While queued turns per user are limited, a transaction that inserts a queued
turn takes one more lock, last: an advisory lock for the turn's owner
(``require_queue_room``), immediately before the insert and after its
conversation, jobs, membership and group. It is waited for, so that two
submissions never count the same free place, and held to the end of the
transaction. Nothing that waits for it can block its holder: after it, the
holder writes only its own conversation's rows and the uploads its turn names,
and an upload is claimed or pinned by no transaction that goes on to wait for
this lock. With no limit nobody takes it.

A claim of a turn whose owner has a cap on running turns, the deployment's or
the account's own, takes one more lock after its turn, conversation and group
and before the host row: an advisory lock for the
turn's owner, held to the end of the transaction, so that two claims never
count the same free place. Nothing else takes it, and there it is only tried
(``pg_try_advisory_xact_lock``), never waited for, so it has no place in the
order above. A claim that cannot have it, or that then counts the owner at the
cap, rolls back to its savepoint, which lets the lock go with the turn, and
passes over that owner. A claim that then has nothing to take ends its
transaction and starts another, whose first lock is that of an owner it could
not have, before the policy lock. Only there is the lock waited for, by a
transaction that holds no other, so no cycle passes through the waiter; and a
claim that holds it and waits for the policy lock is waited for by none that
holds the policy lock, since those only try it. One claim per owner waits so in
each process, ``CLAIM_OWNER_LOCK_WAIT_MS`` (500 ms) at most, and the others wait
for that one without a connection. An owner without a limit takes no lock and is
never waited for. An account's own cap is read without a lock on the account: a
change applies to the next claim.

Saving a model connection takes one more lock, last: an advisory lock for its
owner (``_refuse_taken_models``), after the account and the connection's row and
held to the end of the transaction, so that two saves never both list one model.
It is waited for. After it the holder only reads, and without row locks, so
nothing that waits for it can block its holder. Nothing else takes it. Saving a
connection that the deployment provides does the same with a lock for them all.

A foreign key counts: inserting a row that references a conversation or a job,
or pointing a row's reference at another one, share-locks it. So a transcript
message is written after its conversation is locked, and a chat's first
reservation takes its conversation before its turn. Rows that only ever change
under their conversation's lock, such as its waiting messages, are ordered by
that lock. A lock taken with ``SKIP LOCKED`` or
``NOWAIT`` never waits, so it may come out of order; the locks after it may not.

Writing a row again in the transaction that already wrote it checks every
foreign key of the row again, changed or not, and key-share-locks what it
names. A claim restoring a cold group, a heartbeat and a Fork each write a
membership or a group twice. That locks, after the membership or the group and
so against the order, its conversation, the one it was forked from, their turns
it names and its Fork operation. So every lock on a conversation, a turn or a
Fork operation is taken ``FOR NO KEY UPDATE``: two such locks exclude each
other, and a foreign-key check waits for neither. ``FOR UPDATE``, which a check
does wait for, is for the erasure of an account, which deletes the rows, and
for a claim's queued turn, which no membership names yet. An attempt may be
locked ``FOR UPDATE``. Only the holder of an attempt writes the membership that
names it twice. A heartbeat does write the group of a running turn twice, but
that group names no attempt: ``restore_attempt_id`` is NULL once a restore has
ended, and a heartbeat leaves a group that is being restored alone.

A trigger counts too. The admin inventory marks a changed group or host in
``agent_admin_sandbox_changes`` right after that row: a membership write's
trigger locks its group before marking it. Renaming a conversation marks its
group without the group, as the last thing the rename does. Renaming a project
marks the groups of its conversations so too, in id order. A turn's activity
is its conversation's: inserting or deleting a turn, or changing its
``updated_at``, locks its conversation ``FOR NO KEY UPDATE`` and writes the
conversation's ``last_activity_at`` (``agent_jobs_track_activity``). So a
writer of a turn takes the turn's conversation first, as the order asks. A
claim takes its turn ``SKIP LOCKED`` and then the conversation, out of order,
so it waits for the conversation only briefly: at most
``CLAIM_CONVERSATION_WAIT_MS`` (200 ms) at a time, under a ``lock_timeout``
set in a savepoint, and never later than ``CLAIM_CONVERSATION_BUDGET_SHARE``
(0.8) of the server's ``deadlock_timeout`` after it selected the turn; once
that is spent it asks without waiting. An owner who holds the conversation
and asks for the claimed turn can start waiting for it only after the
selection, so it looks for a deadlock ``deadlock_timeout`` after the
selection at the earliest, when the claim has given up and the turn is the
owner's. A claim whose turn's conversation stays busy keeps a turn with a
group only until it holds the group and asks once more within what is left
of the budget; it then rolls the turn and the group back to a savepoint and
selects the next eligible turn of another conversation, with a budget of
its own, ``CLAIM_CANDIDATES`` (three) turns at most. The passes that fail
queued turns or cancel stale automatic rounds take the conversations ``SKIP
LOCKED`` and leave a busy one to their next pass.

An owner's environments, their installation snapshots and the environment runs
that build them have an order of their own: the owner's environment lock, then
their snapshot lock, then the snapshots, then the runs. A write that locks more
than one snapshot, or a snapshot and its run, takes the snapshot lock first
(``lock_environment_snapshots``): a statement over several snapshots locks them
in whatever order its plan scans them. Publishing a configuration holds the
environment lock when it retires the snapshots of installations it changed.
A team environment's snapshots belong to whichever members built them: a write
over several of them takes every one of those owners' snapshot locks, ordered
by account (``lock_team_environment_snapshots``), before any of the rows.
Maintenance retires snapshots an owner at a time under that owner's snapshot
lock alone, which every publish takes before it commits. A runner's report of
what a new workspace did with its snapshot share-locks the reporting attempt,
then writes that one snapshot.

Known exceptions, each safe for the reason given. The idle-only submit locks
its newest job after the group, and only once the group shows no live turn,
active member or operation, so no writer that takes jobs first can be holding
that job. Turns still queued
behind another are failed late, after the group or the host slot: ending,
releasing, reaping or abandoning a turn fails the ones queued behind it, and
completing an admin deletion fails the ones in its group. Nothing holds those
turns then -- the turn ahead of them is still running, or their group is being
deleted -- and a claim, the one writer that holds a queued turn while it
waits for a group and a host, takes neither kind.
Failing those turns writes their conversation too, which each late failure
already holds, for the reason that follows. Deleting a conversation does hold
its queued turns on the way to their membership, so each late failure first
takes the turns' conversation, where deletion starts. Two writers fail the
queued turns of a group a claim may still take: deleting a ``cold`` group,
which requests and completes in one transaction, and giving up a group whose
machine its provider reclaimed. The claim holds one of those turns while it
waits for the group, so both take the queued turns ``NOWAIT`` after the group,
and give way to the claim when they cannot have them
(``try_lock_queued_turns``).

Three writes of several groups do not take them in id order yet, because one
statement locks them in whatever order its plan scans them: handing on the
stopped groups of a machine that its provider ended
(``release_terminated_groups``), handing on those of hosts that were already
revoked (``release_late_covered_sandboxes``), and the erasure of an account.

A cycle is fixed by fixing the order. An event append, whose loss its runner
takes for a lost turn, is also run again when Postgres aborts it as a
deadlock's victim; see :mod:`cloud_agent.storage.deadlocks`.
"""
