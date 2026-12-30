# Operations runbook

This runbook is organized by task, so you can read only the section you need.
It covers provisioning hosts, deploying Cloud Agent, protecting retained
workspaces, and diagnosing job and network failures.

The control plane owns the job API, the database, accounts and admission, the
MCP, GitHub and model relays, and the admin settings. A turn runs on a
model connection, either one its owner added with their own provider key or one
the deployment provides through the model relay, or, where an administrator
allows it, on its owner's own subscription.

Start with the task you need:

| Task | Go to |
| --- | --- |
| Prepare a host and its credentials | [Prerequisites](#before-a-job-can-run-for-real), [credentials](#2-credentials) |
| Start or inspect the host service | [Running self-hosted](#running-self-hosted) |
| Enable isolation for untrusted repositories | [Provisioning Kata](#provisioning-kata-on-a-runner-host) |
| See what is waiting for an administrator | [The admin Overview](#the-admin-overview) |
| Change application behavior, integrations, or appearance | [Admin Settings](#admin-settings) |
| Open PostgreSQL administration | [pgAdmin](#pgadmin) |
| Browse and filter database rows | [Database browser](#database-browser) |
| Download a database backup | [Database backup download](#database-backup-download) |
| Change concurrency, sandbox settings, or placement | [How many runners](#how-many-runners), [which machine runs the jobs](#which-machine-runs-the-jobs) |
| Add a host on another machine | [Tunnels and sandbox manager routing](#running-runners-on-another-machine) |
| Upgrade an existing deployment | [Upgrade notes](upgrade-notes.md) |
| Deploy or roll back a release | [Rolling deployment order](#rolling-deployment-order), [deployment reliability](deployment-reliability.md) |
| Apply a maintenance migration | [Maintenance migrations](#applying-migrations-that-are-not-backwards-compatible) |
| Protect workspaces and monitor disk use | [Sandbox archives](#sandbox-archives), [retained Docker storage](#retained-docker-storage-on-a-host), [storage measurement](#how-full-is-the-sandbox-storage) |
| Diagnose connectivity | [The sandbox network](#the-sandbox-network), [refusal messages](#when-something-is-refused) |
| Configure or troubleshoot tools and repository access | [MCP servers](#mcp-servers), [repository entitlements](#who-may-run-a-job-against-which-repository) |
| Answer a waiting agent question | [Native agent questions](#native-agent-questions) |
| Investigate a task | [Recorded events and audit](#reading-a-tasks-recorded-events) |
| See or turn off what the mascot's weather sends | [Local weather](#local-weather) |
| See how long turns take to start, and measure terminals and files | [Operation measurements](#operation-measurements) |
| Choose the tests for a runtime or MCP change | [Runtime verification](#runtime-verification) |
| Let owners reach their own servers | [SSH servers](#ssh-servers) |
| Let owners run tasks on their own inference endpoint | [Owner model connections](#owner-model-connections) |
| Provide shared models through the control-plane model relay | [Provided models](#provided-models) |
| Operate environments and team environments | [Reusable cloud environments](#reusable-cloud-environments) |

[ENVIRONMENT.md](../../ENVIRONMENT.md) documents configuration, and the
[compute-resource runbook](operations-compute.md) covers administrator-managed
SSH and CloudLab hosts. For pre-drain checks, migration regression, failed peers,
and queue alerts, use [deployment reliability](deployment-reliability.md).
Replace every `<...>` placeholder before running a command.

## The admin Overview

**Admin** opens on the **Overview** (`/admin`), the first admin section.

**Needs attention** has one line for each thing to act on, with a button that
leads to where it is dealt with. When there is nothing, it says so on one line.
The lines come in this order: the queue alarm, people who wait for approval,
what has failed, then warnings.

| Line | When | Leads to |
|---|---|---|
| The queue alarm | Turns are not starting, or servers keep failing to restore sandboxes that a message waits for | Servers, Settings or Sandboxes, by the cause |
| People waiting | At least one sign-up application waits; up to three are named, with how long the first has waited | Users, filtered to them |
| A server | It is offline, takes no new sandboxes, needs attention, has no compatible agent or did not start | The server |
| Failed turns | Turns created in the last 24 hours ended failed; the server that had the most is named | Activity, filtered to them |
| A lease | Its renewal was refused, or it ends within three days and is not renewed on its own. Red under 24 hours | The server |
| A server operation | It stopped, may not have finished, or has not moved for six hours | The server |
| Auto-scaling | It is stopped until an administrator acts: servers failed in a row, an operation on one of its servers needs a decision, or one server is chosen for new sandboxes. This line stands for the lines of the operations that stopped it. A line of its own, in red, says when it is not working: it is on, and nothing has looked at its servers for ten minutes | Auto-scaling on Servers |
| Not set up | A group of settings that the deployment needs is not complete | Settings |
| A security check | It failed. A missing alert webhook is named too | The setting that fixes it |
| A sandbox deletion | It was requested over six hours ago and has not finished, or its automatic retries stopped | The sandbox |
| Audit log writes | Some were lost in the last 7 days | Audit log |

More than three servers become one line with their count, and so do more than
three leases. Of the sandbox deletions the three oldest have a line each, and
one line below them counts the rest. When one of the three finishes, the next
takes its place.

Below it are six figures, each linked to its page: turns running, sandboxes,
servers online, and the turns, tokens and estimated cost of the last 7 days. A
turn that is still running is counted as failed once it fails. The turns a Fork
copied from its source are not counted, because they ran in the source.
Activity's **Turns** leaves them out too; the Fork's session page lists them,
each linked to the original. **Tasks** lists a Fork by its own turns. It
lists a Fork without any as well, unless a turn result is selected.

Then come four parts: turns per day, the most active users, the five leases that
end first, and the six latest changes to who may use the service, to the settings and
to what is rented, with the old and the new value where the record has them.

`GET /admin/agent/overview` returns the people waiting, the turns running and
waiting, the failed turns, the unfinished sandbox deletions and the latest changes
that people made (`sensitive_events`). `cloud_agent/domain/audit.py` lists which
actions count, in `SENSITIVE_ACTIONS`, and in `ROUTINE_ACTIONS` those that only the
Audit log has. A new action goes into one of the two.
Everything else comes from the read of the page it belongs to: Servers, Sandboxes,
Settings, and Usage for the last 7 days. The sums of a week take longest, so nothing
waits for them. When a read fails, the rest of the page still shows, with a notice
and **Try again** under the title.

A page that was open before an update still asks for
`GET /admin/agent/overview/top-users`. It stays for now and will be removed.

### Security checks

**Admin → Security** shows these checks, and under them every administrator and
the [named admin tokens](local-accounts.md#named-tokens). An administrator whose
proven email is in `accounts.admin_emails` is marked **Always an administrator**;
any other shows when it was made one, from the Audit log. An account at an address
of that setting becomes an administrator when it signs in; until then the page
lists it with what is missing, and counts the addresses no account has.

**Sign-in records**, at the end of the page, deletes the records of every
account that are older than a number of days. The question names how many there
are and the day they are older than, and the deletion goes by that day. The
Audit log keeps the day and how many were deleted.

`GET /admin/agent/overview/security-checks` returns each check's id, status and
the facts it is worded from. The checks and when each fails are listed once, in
`cloud_agent/api/admin_security_checks.py`:

| Check | Fails or warns when | Link |
|---|---|---|
| **Public sign-up** | Failed while sign-up is on and new accounts can use agents without an administrator: the `domains` approval policy with an empty domain list, or a sign-in provider set to approve the accounts it creates. A warning while sign-up is on and new accounts wait, or only listed domains are approved. | The sign-up, approval or provider setting; both of the last two when both apply |
| **Captcha** | Failed while sign-up is on and no Turnstile secret key is saved. | The Turnstile secret key, or the site key when only that is empty |
| **Alert webhook** | A warning while no alert webhook is set: queue and server alerts reach only the logs. | **Settings → Alerts and logs** |
| **Status page** | A warning while no status page URL is set. | **Settings → General → Links** |
| **Shared admin token** | A warning when `ADMIN_TOKEN` wrote an audit entry in the last 7 days. Those entries name no person. | The Audit log filtered to `admin-token` |
| **Credential length** | Failed when the control plane reports a credential shorter than 32 bytes at startup (`agent_weak_credential`); today that is `ADMIN_TOKEN` only. | The environment's [own secrets](../../ENVIRONMENT.md#own-secrets) |

The response never holds a secret. For a secret setting it says only whether
it is set; for a short credential, only its name. Required setup that is
missing, such as the server signing key, is not repeated here: the
setup notice at the foot of every admin page names it.

## Admin Settings

**Admin → Settings** holds the application and integration configuration, web
appearance, operational intervals, upload and skill limits, task titles, sandbox
and workspace limits, and sandbox archives, stored in the Agent database. It is
operator access: grant `agent.admin` only to people you trust to operate the
deployment, because it edits the host signing key, the account settings
(sign-up, approval, mail transport, administrator addresses) and the GitHub API
address that GitHub credentials are sent to. Saved credentials stay write-only.

### Editing settings

**All settings** says in a line what each page is set to and how many of its
settings differ from their defaults. **Changed** lists those, and **To set up**
the settings that a part of the service waits for. **Recently changed** has the
newest saves with who made them; **Audit log** has all of them.

Change a setting where it stands. A bar at the foot of the page
counts what is not saved, across all the pages of Settings. **Discard** takes all
of it back and offers **Undo**. **Review** (Ctrl+S, or ⌘S on a Mac) lists each
change with the saved and the new value; the cross beside a change leaves it
out. **Save** saves all of them or none, and the message after it offers
**Undo**, unless a saved credential was replaced or removed: nobody can read its
old value. Leaving Settings with unsaved changes asks first.

A credential field shows only whether a value is set: **Replace** (or **Add**)
enters a new one, and an empty replacement keeps the saved value. The (i) beside
a setting's name has **Use default**, or **Remove** for a credential. Both wait
for the review like any other change. The **Administrator setup required**
notice opens the list of required or partly configured fields.

The (i) also says when the setting was changed last and by whom. **History** there
lists every value it has had, with who saved it, when and with which note. **Use
again** puts an earlier value into the setting, where it waits for the review.
Of a credential the history says only when it was set, replaced or removed, and of
a text over 4,096 characters it has the start; neither can be used again. A
server's **Settings** and **Lease** tabs have the same for the values of that
server alone.

When the server refuses a change, the review stays open and says why at that
change. When somebody else has saved the same setting since you opened it, the
review shows their value and asks which one to keep. Changes to other settings
do not hold up a save.

A saved value that cannot be used, such as a credential that no longer decrypts,
says why beside the setting. Until you enter it again its default is used, or, for
a credential, none. A missing key under **Security** can be made there with
**Create**. **Send a test** beside **Email** and beside **Alerts** sends one with
the saved values.

While auto-scaling is off, each of its settings without a value of its own shows
the one under **Servers** that it follows. Turning it on, or saving any change
while it is on, stores these values, so the review lists them under the change.
If one of them was changed meanwhile, the review asks again. What auto-scaling still
needs before it can be on, such as an account or a server setup, stands under its
switch, each with the way to it.

**Admin → Agents** holds each
agent's version for new tasks: a choice in its menu, **Update**, **Install**,
**Retry** and **Go back** each ask first, and say in that dialog why the server
refused. Cloud accounts, SSH keys, **Server setup**, provided models and the
GitHub App are saved when you add or change them, without a review.

The control plane builds sign-in callbacks and emailed links from **Web
address**, never from the address a request came to. When it names another origin
than the one the console is open at, the field and the review say so. Saving is
still allowed, because the console may be open at another address of the same
app.

The (i) beside a field's label opens a summary of the setting and **Learn
more**, a link that opens, in a new tab, the section of these guides that
explains the setting. The setting's definition names that section as its `guide`
(`page.md#section` under `docs/developer`), and a test checks that the section
exists, so renaming a heading means updating the settings that link to it.

**Find a setting**, which `/` also opens, finds a setting on any page by its name,
its description, its key or its environment variable. A renamed setting is still
found by the name it had before. Results can be edited where they are listed; the
line under a name leads to the setting on its page. A setting's declaration holds
these words (`former_label`, `search_words`).

**Search** in the sidebar of Admin finds pages, settings, servers and users from
any page of the console. The keys that the account has set for Search open it as
well: Ctrl+K, or Command+K on a Mac, unless they were changed under **My settings
→ Keyboard shortcuts**. It finds a setting by the same words as **Find a setting**
and opens its page at that setting. In place of a setting that does not apply with
the saved values, it names the one to change first. Users are found by name,
email, login name, phone or ID.

A saved credential is sent only where it was entered for. The SMTP password
goes with the SMTP host, port and security, the GitHub App's **Private key** and
**OAuth client secret** with the **GitHub API address**, and the provider
sign-in **Application secret** with the **Base URL**: while one is saved, a
change to where it goes must replace it, or remove it, in the same save. The
editor asks for it at the credential's field before the review, and the API
refuses such an update with `422 settings_refused` naming the credential.
Entering the same value again is enough. A private key that the deployment
mounts as a file is used while none is saved, and belongs to the address the
deployment gives: `AGENT_GITHUB_API`, or the default. To change the address,
enter a key in the same save. That key can be removed once the address is the
deployment's again. A deployment that already uses its mounted key at another
address goes on until the address is changed.

The API is `GET` and `PUT` `/admin/agent/configuration`. Most settings are in its
document `application`. A save names the settings that it changes and the
`revision` of the document that you read, such as
`{"documents": [{"document": "application", "reviewed_revision": 12, "changes":
{"max_attempts": 3}}]}`. `null` returns a setting to its default and removes the
saved value. Writes appear in the Audit log. `GET` and `PUT /admin/agent/settings`,
which have only the settings of `application`, still answer. They go in a later
release, so a script should use the configuration.

`PUT /admin/agent/configuration` saves changes to several documents together, or
none of them: `application`, `servers` (the settings of every server and the
server for new sandboxes), `sandbox-archive`, `compute` (the SSH key, the
defaults of new CloudLab and Chameleon servers and the values of Server setup),
`autoscaling`, `server` (one server's own settings and its turns at once, with
its `host`) and `lease` (how one lease is renewed, with its `allocation_id`).
Saving the values of Server setup starts nothing: they are what its next run
starts from. Each names in `reviewed_revision` the revision its changes were
reviewed against, and in `reviewed` that of each setting that was reviewed at
another one, such as `{"slots": 9}`. `note` is recorded as the reason:

```json
{"note": "Builds ran out of memory",
 "documents": [
   {"document": "servers", "reviewed_revision": 7, "changes": {"sandbox_memory_mib": 8192}}]}
```

Two administrators who changed different settings both succeed. A setting that
somebody else changed since the review is answered with
`409 configuration_changed`, its value, who changed it and when. A secret is
answered the same way when somebody changed where it is sent, with those
settings under `destinations`. A save that leaves auto-scaling on is compared
with all settings of auto-scaling, also with those that it does not change: the
setting of the save that was reviewed longest ago has the changed ones under
`also_changed`, whether auto-scaling is on first. A save that leaves it off, or
turns it off, is compared only by the settings that it changes, and turning it
off is never a conflict itself. The audit
records of the revisions in between say so; where one is missing, every setting
that was reviewed before it is a conflict. `422 settings_refused` names every
setting that cannot be saved. Nothing is saved in either case. A save that
succeeds answers the settings it changed, each with its `previous` value, which
is `null` for one that had not been saved.
`503 settings_saved_not_loaded` means that the changes are saved, and that the
process that answered cannot decrypt a saved secret.

What auto-scaling asks its provider for is named by the provider, such as
`cloudlab.duration`, and only the provider in use can have a value. The default
is what a new server starts from, which `compute` has under the same name; a save
that changes both takes the new one. Auto-scaling that is turned on stores these
defaults and keeps them when `compute` changes later. While it is off, its
account is checked only when that or what it is asked for changes, and a server
setup only when it is newly chosen.

A save that stores such a default turns auto-scaling on, changes its provider or
returns one of these settings to its default with `null`. It names in
`defaults_revision` the revision of `compute` that was reviewed. A default that
was changed since is a conflict, and `also_changed` names it with `compute` as
its `document`. To take the new ones, send the `defaults_revision` of the
conflict. Without a `defaults_revision` such a save is a conflict.

`GET /admin/agent/configuration` returns the Settings pages and, for every
document but `server` and `lease`, its revision and the value of each setting,
saved or default. Of a secret it says only whether it is set, and `read_only`
says why a setting cannot be changed. `problem` says why a saved value cannot be
used, such as a secret that no longer decrypts; the other settings can still be
read. An application setting is then saved only together with that secret,
entered again or cleared. `servers` counts the connected servers that use a
value and names those that do not yet, and those with a value of their own,
which it answers too. The values of one server are in
`GET /admin/agent/runner-hosts`, and those of its lease in
`GET /admin/agent/servers`, with `policy_revision`.

`setup` in the same answer names the features that still need settings, and the
settings they need, never a value. A stored secret that cannot be decrypted
counts as missing there. `bootstrap_missing` names environment variables of the
control plane, which no page can set.

`GET /admin/agent/configuration/history` lists the changes with who made them,
when and why, newest first, from the audit log: of all documents, of one
(`document`, with `host` for a server and `allocation_id` for a lease), or of
one setting (`key`). Without `key` it leaves out what the control plane did by
itself, such as auto-scaling; `actors=all` adds it. `limit` counts saves, 50 by
default, and `next_before` leads to older ones. To undo a change, save its
`previous` value; to use an earlier value again, save its `value`. For a
default, save `null`: the setting then follows the default of a later release.
`final` and `value_final` say where that is not possible: a secret is not
recorded, and of a text over 4,096 characters only the start is.

In the history of one setting, `in_use` marks the present value. A value without
a record has no `by` and no `at`: `origin` is `earlier` for one from before the
first record, such as one from the environment, and `unrecorded` for a present
value that differs from the last record. An empty list means that nobody changed
the default. The history of a server begins when the server was added.

Listeners pick up saved changes every five seconds; a setting's summary says so
when a change waits for more than that. The web server reads the public
appearance on every request, within 400 ms; when that fails, it uses the last
appearance it read, or neutral defaults before its first successful read.

### Settings during an upgrade

Apply migrations first ([upgrade notes](upgrade-notes.md)), then start the main
control-plane listener. On a database without saved settings it imports the
registered environment settings once; the MCP-only listener waits for that
import. After that, `.env` values no longer matter: an upgrade imports nothing,
a setting a new release adds starts at its default, and resetting a field never
brings an environment value back.

The import refuses an `AGENT_CONTROL_TOKEN_SECRET` or
`AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` shorter than 32 bytes, an
`AGENT_GITHUB_APP_INSTALL_URL` that is not an `https://github.com` URL, an
`AGENT_GITHUB_API` that is not an `https://` address without a user name,
password, query or fragment, and an `AGENT_GITLAB_OAUTH_REDIRECT_URI` that is
not HTTPS (HTTP on localhost is allowed). The listener stops with an error naming the variable before anything is
written, so rolling back is safe. Replacing the control key means setting the
hosts up again, and a new encryption key orphans saved user connections.

When a release narrows what a setting accepts, a saved value it refuses does not
stop the listeners. Each logs `saved setting not applied as stored: …` once per
settings revision, naming the key but never the value, and uses the built-in
default. A signing key, encryption key or service token below a new minimum
length stays in use until you replace it. A GitHub API address that is not HTTPS,
or carries a user name, password, query or fragment, is kept instead of the
default, which would send GitHub credentials somewhere you never chose: GitHub
stays unavailable until you replace it. Save another
valid value to clear the warning, or save `null` for the setting with
`PUT /admin/agent/configuration` to store the default. Stored credentials that cannot be
decrypted, or are not encrypted, still stop the listener.

### A new installation

A new installation needs no `.env`. Start the web application before you enroll
hosts or run the deployment readiness gate. From the deployment checkout:

```bash
AGENT_DEPLOYMENT_SHA=$(git rev-parse HEAD) docker compose -p cloudagent \
  -f deploy/control-plane/docker-compose.yml --profile edge \
  up -d --build control-plane mcp-relay web edge
```

The browser reaches the web app and the API on one origin, with the API at
`/api`. The `edge` profile is the nginx that splits that origin, on
`127.0.0.1:3003` (`AGENT_EDGE_BIND`, `AGENT_EDGE_PORT`); point the TLS proxy or
tunnel in front of the hostname at it. Leave the profile out only when that proxy
already routes `/api/*` to the control plane with the prefix stripped, and
everything else to the web app.

On the bundled database, the `keys` service generates the database password,
`AGENT_DATABASE_URL`, `AGENT_LOCAL_SESSION_SECRET` and
`AGENT_SETTINGS_ENCRYPTION_KEY` into the `agent-keys` volume before anything else
starts ([how the keys are kept](../../ENVIRONMENT.md#settings-and-bootstrap-configuration));
an artifact deployment's first `prepare` does the same
([release artifacts](../../deploy/release/README.md)). For another database, set
those three yourself in the environment or a `.env` beside it, because the
`keys` service cannot prove such a database is new. It stores what it is given,
so you can delete the lines after one start. Back the keys up apart from the
database ([Disaster recovery](disaster-recovery.md)): the settings root key
decrypts every saved secret.

On its first start, the control plane generates its host signing key and
credential encryption keys, and logs a one-time setup code
(`agent_local_setup_pending`). Then:

1. Open `/setup/administrator`, enter the code and create the first
   administrator.
2. Confirm the site address the page offers; account emails link to it.
3. In **Admin → Settings → Servers**, create the SSH key new servers sign in
   with under **SSH keys**, prepare servers under **Server setup**, and add the
   cloud account the first cloud server uses under **Cloud accounts**. Then, on
   **Admin → Servers**, add the server with **Add server**, which writes the
   host's configuration ([Compute resources](operations-compute.md)).
4. Run the usual deployment command.

### Recovery access and the settings root key

`/setup` is the recovery door for when no administrator can sign in. It works
only when the deployment sets `ADMIN_TOKEN`, goes through the ordinary
administrator API and audit trail, and keeps the token only in page memory.

`ADMIN_TOKEN` belongs to no person, so the Audit log can only say that the
shared recovery token acted. Give automation a named admin token instead
(**Admin → Security**), which has an owner, a scope and an
expiry ([Admin tokens](local-accounts.md#admin-tokens)). Every use of
`ADMIN_TOKEN` is recorded, once per client per hour, and sent to the
alert webhook when one is set. A client is its address, and behind a proxy or
a tunnel its address and `User-Agent`
([The shared recovery token](local-accounts.md#the-shared-recovery-token)).

`AGENT_SETTINGS_ENCRYPTION_KEY` is the settings root key on both listeners; back
it up apart from the database. Changing the root key needs the stored settings
re-encrypted and a coordinated listener rollout; replacing the environment value
alone makes existing ciphertext unreadable. The API refuses to replace or reset
an existing credential encryption key without a separate re-encryption
procedure.

Database access, the settings encryption root, recovery authentication, host
provisioning, networking and listeners, host isolation, build routing, mounted
files and trusted compute deployment profiles stay deployment configuration
([environment inventory](../../ENVIRONMENT.md#settings-and-bootstrap-configuration)).

## The edge and request logs

The `edge` profile's nginx (`deploy/control-plane/edge.nginx.conf`) keeps its
connections to the control plane and the web app open between requests. It
closes an idle one after 4 seconds, before uvicorn and the web app's Node
server would at 5. It gzips JSON answers of 1 KiB or more, except pgAdmin's
pages, and buffers API answers in memory. The event streams (`/api/v1/agent/changes`,
`/api/v1/agent/jobs/<job>/trajectory/stream`,
`/api/v1/agent/jobs/<job>/terminals/open`,
`/api/v1/agent/jobs/<job>/terminals/<terminal>/stream` and
`/api/v1/agent/subscription-logins/<runtime>/sign-in/<session>/stream`), the
workspace archive and the database backup
(`/api/admin/agent/database-backup`) pass through unbuffered and uncompressed, because buffering and
compression can hold a stream's events back. A proxy that takes the edge's place
must treat those paths the same way. Every event stream also sends
`X-Accel-Buffering: no`, which nginx obeys on any path.

Every open page holds an event stream, which takes two of the 8,192 connections
each nginx worker has, one worker per processor. The image's own limit is 1,024.

A page of a task's trajectory carries a weak `ETag`. A browser that opens the task
again asks with `If-None-Match`, and an unchanged page is answered with an empty
`304`. nginx passes both headers on, and leaves a weak tag as it is when it
compresses. A proxy that takes the edge's place should do the same; if it drops
either header, only this saving is lost.

Four routes take a larger body than the others:

| Path under `/api` | Request | Limit |
|---|---|---|
| `/v1/agent/uploads` | A user attaches a file of up to 5 MiB | 8 MiB |
| `/v1/agent/profile` | A user saves a profile picture of up to 2 MiB | 3 MiB |
| `/v1/agent/jobs/<job>/files` | An API client saves a file of up to 2 MiB of text | 13 MiB |
| `/admin/agent/compute-deployment-profiles` | An administrator enters a server setup by hand, release bundle included | 16 MiB |

The limit is on the request as JSON, where a character of text can take six bytes
and a file or picture is base64, a third larger.

The sign-in is checked before the body is read. The edge asks the API with
`auth_request`, a request that carries the caller's session or token and no body,
and answers `401`, `403` or `409` when the API refuses. If the API cannot be
asked, the answer is `503`. The API checks again, and holds the body to the same
limit. One address may have four file saves and server setups in progress, and
more are answered with `429`; a refused request does not count. Attachments and
pictures have no such count.

Each control-plane process reads and holds two bodies over 1 MiB at a time of
each kind, from any address: two file saves, two server setups, and two
attachments or pictures. Another waits for one of the two to end, a file save or
a server setup up to 5 seconds and an attachment or a picture up to 30, and is
then answered with `503` and `Retry-After`. The web app sends attachments two at
a time and repeats one that was answered so. A body that takes more than 30
seconds to arrive, or two minutes for an attachment or a picture, is answered
with `408`.

A proxy that takes the edge's place should raise its own limit for these four
paths only, and only behind the same check. Like the edge, it should read a body
whole before it passes it on, so that a slow sender does not hold one of the two
places. It must answer `404` to requests from outside for the two addresses the
check uses, as the edge does: `/v1/session/file-save-access`, which also covers
attachments and pictures, and `/admin/agent/compute-deployment-profiles/access`
under `/api`.

The web app's server refuses a request with more than 256 cookies (`431`; Chrome
and Firefox keep at most 180 for one site) or more than 512 query parameters
(`414`). A WebSocket gets `404`, since the web app uses none.

There are two request logs:

- **Each listener's uvicorn access log**, in its container's log, for example
  `docker compose logs control-plane`. It has every request, whatever
  `AGENT_LOG_LEVEL` says: those the hosts send over their tunnels and those the
  web app's server sends, which never pass the edge, as well as the browsers'.
  Its lines are in the format of the service's other lines, text or JSON, as
  `AGENT_LOG_FORMAT` says.
- **The edge's access log**, in `docker compose logs edge`. It has only the
  requests browsers send through the edge, in nginx's `main` format: the
  client's `X-Forwarded-For` as the front reported it, the status nginx
  answered, the bytes sent and the user agent.

Each request is recorded, and counted in the per-address abuse limits, under
its client's own address:

- **The edge** takes the address from `X-Forwarded-For` only when a hop on
  loopback or a private network sent it, as a tunnel on this host does: the
  nearest address in it, read from the right, that is not such a hop. From any
  other peer it takes the peer itself. A load balancer with a public address in front of it has to
  be named in its configuration (`set_real_ip_from`). Where Docker forwards
  the edge's published port with docker-proxy rather than NAT (an IPv6 address
  without ip6tables NAT, rootless Docker, Docker Desktop), every client
  arrives from the bridge's gateway, a private address, and could choose the
  address recorded for it. Keep `AGENT_EDGE_BIND` on loopback behind a proxy
  or tunnel of this host, as by default, or replace the private ranges in the
  edge's configuration with the hops really in front.
- **The control plane** believes `X-Forwarded-For` only from the edge, which it
  knows by its service name, `edge`. A host's tunnel, the web app's server and
  anything else that reaches port 8000 is recorded as the peer it is.
  `AGENT_TRUST_PROXY_HEADERS` makes it believe every peer instead, for a proxy
  of your own that is the only way to it.
- **An address on loopback, a private network or a link-local one** is a
  proxy's, not one client's, and keys no per-address window: all clients
  behind a proxy would share it, and a few junk requests would lock them all
  out. Sign-in attempts, mail and phone-code sends from all such addresses
  share one window per limit instead, at ten times that limit, which caps
  password guessing and messages spread over many accounts, mailboxes or
  numbers ([abuse limits](local-accounts.md)). The per-account and per-number
  windows, device cookies and the captcha still apply, and the control plane
  logs `agent_client_addresses_collapsed` once when it sees such an address.

A listener also logs the requests it sends itself, such as those to GitHub, a
model provider, an MCP server or the alert webhook. Such a line names the method,
the scheme and host, and the status of the answer. The path and the query are
left out, because they can hold a credential.

A line also names the work that caused it, where the control plane knows it:
`job_id`, `attempt_id`, `thread_id` (the conversation) and `sandbox_id`. Search
for one of them to find what a turn or a conversation caused, for example
`docker compose logs control-plane | grep thread_id=athr_0123456789abcdef`. A
request that is refused because its caller may not use an id does not get that
id. One that is refused later, for another reason, has it. An access line
contains the address that the caller wrote, which can hold any id: read the
fields after the status, or in JSON the object's own fields.

The services on the servers name the work too. [From a turn to its
logs](runner-lease-troubleshooting.md#from-a-turn-to-its-logs) finds the lines
of one turn in every service.

Docker keeps each service's log in json-file files of at most 100 MB, five per
service, and deletes the oldest. `docker compose logs` shows only what is still
kept, so ship the logs elsewhere to keep them longer. A service's own `logging`
takes precedence over the Docker daemon's defaults (`log-driver` and `log-opts`
in `/etc/docker/daemon.json`). To keep another driver or other sizes, set them
for each service in the Compose override
(`AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE`): other sizes merge with these
options, and a different driver replaces them.

The services on a host (`deploy/host/docker-compose.sandbox.yml`) keep the same
five files of 100 MB each, whatever the host's Docker daemon has as its default.
The containers of sandboxes are not among them.

## Sandbox archive storage

**Archive and delete** writes to the bucket and region of the
**Sandbox archives** policy ([Sandbox archives](#sandbox-archives)), so it is
available only while that policy is enabled. While it is disabled, an
administrator can only discard a sandbox, and a deleted chat's sandbox is retired
without an archive. Each request writes one object,
`s3://<bucket>/cloud-agent/sandbox/deletion/<sandbox>/<request>/archive.tar`.

The control plane signs and verifies the upload with the policy's saved access
key or, without one, its standard AWS SDK credential chain, preferably an IAM
workload role. That identity needs `s3:PutObject`, `s3:GetObject` and
`s3:AbortMultipartUpload` on
`arn:aws:s3:::<bucket>/cloud-agent/sandbox/deletion/*` (the lifecycle grant on
`cloud-agent/sandbox/*` already includes them), plus `kms:GenerateDataKey` and
`kms:Decrypt` on the key if the bucket applies SSE-KMS by default. It does not
need `s3:DeleteObject`. A policy's expected bucket owner is asserted on the
`HeadObject`.

For environment or shared-profile credentials, create a private Compose override
for the main service; the base Compose forwards no AWS variables. For example:

```yaml
services:
  control-plane:
    environment:
      AWS_ACCESS_KEY_ID: ${AWS_ACCESS_KEY_ID:?Set the archive access key}
      AWS_SECRET_ACCESS_KEY: ${AWS_SECRET_ACCESS_KEY:?Set the archive secret key}
      AWS_SESSION_TOKEN: ${AWS_SESSION_TOKEN:-}
```

Keep the override outside the checkout and set its absolute path as
`AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE` in the deployment root's `.env`; the
deployer applies it after the release's own overlays, in source and artifact
modes. For shared profiles, mount the files read-only and set
`AWS_SHARED_CREDENTIALS_FILE`, `AWS_CONFIG_FILE` and `AWS_PROFILE`. Neither path
gives AWS credentials to sandboxes, the web app or the MCP relay.

The host packs the container on its own disk and hashes the archive once, as a
whole and in parts of 16 MiB. The control plane starts a multipart upload and
gives the host a presigned request for each part, valid for five minutes and
bound to the part's length and SHA-256. It signs again every part that S3 has
not accepted, so an upload can take longer than one signature lasts. Only the
control plane completes the upload, with `If-None-Match: *`, which leaves an
object that is already at the key as it is.

After an error of S3 or the network, the host keeps the packed archive, and the
next attempt sends it in a new upload. If S3 has stored the object by then, no
part is sent again. After the last automatic attempt that the host answers, and
after an error that another attempt cannot solve, such as a different object at
the key, the host deletes the packed archive. A failed attempt aborts its upload, and the next
attempt or the end of the request aborts it again, because S3 may store a part
that arrived during the first abort. The bucket's
`AbortIncompleteMultipartUpload` rule removes the parts that are left when
neither could, for example after a host was lost.

Before deleting, the control plane reads `HeadObject` with
`ChecksumMode=ENABLED`; ETags and supplied metadata do not count. For an object
stored in parts, S3 answers a composite checksum: the SHA-256 of the parts'
SHA-256 digests, with the number of parts. The control plane computes that value
from the digests the host took of the packed archive, and requires the same
checksum and the exact length. For an archive that an earlier release stored
with one PUT, it requires the SHA-256 of the whole object.

An archive may have up to **100 GiB**; the container of a larger one is kept.
Neither the container nor the archive is compressed on the way, so the limit
bounds the disk space and the time one deletion takes on a host. An hour is the
most one export may take. The archive stays on the disk under
`AGENT_SANDBOX_ARCHIVE_STATE_DIR` until it is stored, which can take hours. An
archive over 5 GiB therefore leaves 5% of that disk free, at least 1 GiB and at
most 20 GiB, for the running sandboxes and their own archives. A smaller one
leaves 1 GiB, so that a nearly full host can still remove small sandboxes. The
host refuses to pack a sandbox that does not fit, and stops when the disk fills
up meanwhile. The request then fails: free some disk space and make it again, or
delete the sandbox without an archive. For the sandbox of a deleted chat, the
control plane makes the request again by itself while archives are enabled: an
hour later at first, then after twice the wait each time, up to a day. It never
deletes the sandbox without an archive by itself. If the host did not confirm
that it dropped the archive it had begun, the control plane first asks for that
again. A host from before
[#2231](https://github.com/HarvardMadSys/cloud-agent/pull/2231) does not report a
full disk as such, so this works for requests made after the host was updated. A
request that finds four deletions' archives on its host already is tried again,
like after an error of S3.

The control plane has one archive packed and sent at a time, so an archive waits
until the ones before it are stored. **Delete without archive**, the removal of a
container whose archive is stored already, and the sweep of deleted chats do not
wait for it.

Use a private bucket with public access blocked, encryption, retention and
recovery access. Other principals must keep the objects immutable too: a bucket
policy can require conditional writes, and versioning or Object Lock protect
further. Do not expire an archive that a deletion or recovery may still need.
The receipt records the original S3 URI, SHA-256, length and version, so changing
the bucket does not redirect verification of an existing request.

## Database browser

**Admin → Database** browses the Agent database in the dashboard: select a table,
add filters (combined with AND; Contains matches a literal, case-insensitive
substring), choose a sort column and page size, then select **Run**. It
shows only reviewed metadata columns, never stored credentials, raw user content
or opaque configuration documents. Queries are read-only, parameterized, bounded
and time-limited, each checks current `agent.admin`, and outcomes appear under
**Audit log → Database** without filter values or returned data. The API is
`GET /admin/agent/database/tables` and `POST /admin/agent/database/query`. For
writes and arbitrary SQL, use pgAdmin.

## Database backup download

**Admin → Database → Download backup** saves a full backup of the Agent
database to the administrator's computer. It is off until an administrator turns
on **Backup download** under **Admin → Settings → Security**. The
control plane runs `pg_dump --format=custom` against `AGENT_DATABASE_URL` and
streams the archive to the browser without writing it to its own disk; the
password reaches `pg_dump` in its environment, never on its command line, and
`pg_dump` gets none of the control plane's other secrets. One backup runs at a
time in a control-plane process. A dump that fails before it starts answers 503
and logs `pg_dump`'s error in the control plane; one that fails part way ends the
download with an error, so the browser does not keep a truncated file. The API is
`GET /admin/agent/database-backup` (whether it is allowed, and whether the image
has `pg_dump`) and `POST /admin/agent/database-backup`.

A client-key passphrase in the URL (`sslpassword`) could reach `pg_dump` only on
its command line, so with one the download is refused with 503.

The archive holds every account, conversation and setting; treat it as the
database itself. Saved secrets stay encrypted under
`AGENT_SETTINGS_ENCRYPTION_KEY`, which the download does not contain: keep the
deployment keys apart from it
([what belongs in a recovery set](disaster-recovery.md#what-belongs-in-a-recovery-set)).
Each download is recorded under **Audit log → Data access** as
`agent.database.backup.download`, with its size and whether `pg_dump` finished.

The image's `pg_dump` is PostgreSQL 17's, so the archive needs `pg_restore` 17
or newer; the bundled `postgres` service's 16 refuses it as an unsupported
version. Convert it to SQL with the control plane's, then load the SQL with any
`psql`, into an isolated database first:

```bash
docker compose -p "${COMPOSE_PROJECT:?}" $([ -f .env ] && echo --env-file .env) \
  -f "${COMPOSE_FILE:?}" exec -T control-plane pg_restore --no-owner --file=- < backup.dump > backup.sql
```

On a PostgreSQL 16 server, `psql` reports `unrecognized configuration parameter
"transaction_timeout"` once, for a setting 17 added, and restores the rest.

## pgAdmin

**Admin → Database → Open pgAdmin** opens pgAdmin through the same-origin API
proxy, so the public edge needs no new route. Every request needs current
`agent.admin`. pgAdmin keeps its own login and CSRF checks, and Agent cookies and
bearer credentials are never sent to it.

To enable it, add this to the control-plane deployment's `.env`, keeping any
existing profiles (for example `COMPOSE_PROFILES=edge,pgadmin`), and run the
normal deployment:

```dotenv
COMPOSE_PROFILES=pgadmin
AGENT_PGADMIN_BOOTSTRAP_URL=http://pgadmin:5050
AGENT_PGADMIN_BOOTSTRAP_DIR=/var/lib/cloud-agent/pgadmin-bootstrap
```

On an existing stack, this starts the service and applies the new control-plane
environment (for an artifact deployment, use the release-generated Compose file):

```bash
AGENT_DEPLOYMENT_SHA="$(cat .deployed-sha)" docker compose -p <project> --env-file .env \
  -f <selected-compose-file> up -d pgadmin control-plane
```

Then open **Admin → Database**, choose an administrator email and a password of
at least 12 characters, and wait for **Open pgAdmin**. Only a current Agent
administrator can complete setup, and no account or default password is shipped.
Setup saves the connection under **Admin → Settings → Security** if
none is saved. The public URL defaults to the web base URL plus
`/api/admin/agent/pgadmin/`; for another prefix, set
`AGENT_PGADMIN_BOOTSTRAP_PUBLIC_URL` before setup. Keep the
`agent-pgadmin-bootstrap` and `agent-pgadmin` volumes across deployments.

Sign in with the email and password you chose. The server definition points to
`postgres:5432`, with the database and user named by `AGENT_POSTGRES_DB` and
`AGENT_POSTGRES_USER` (both `cloudagent` by default); enter the database password
when you connect. pgAdmin imports that definition only once, so after changing
either variable, edit the connection in pgAdmin.

**pgAdmin, private address** can only select a pgAdmin the deployment names: the
bundled `http://pgadmin:5050`, or the scheme, host and port of
`AGENT_PGADMIN_URL` or `AGENT_PGADMIN_BOOTSTRAP_URL` in the control plane's
environment. Any other saved URL gets 503 without being contacted, because the
proxy forwards every method, path and body and could otherwise reach a cloud
metadata endpoint or another private service. To run pgAdmin elsewhere, set
`AGENT_PGADMIN_URL`, restart the control plane, select the same address, and keep
the variable set.

**Security.** pgAdmin runs on the Agent's origin, where the administrator's
session authorizes every admin route. The proxy therefore adds a second
`Content-Security-Policy` that keeps pgAdmin's fetches, forms, frames and
workers under its own path, plus `frame-ancestors 'self'`, `nosniff`,
`X-Frame-Options: SAMEORIGIN` and `Cross-Origin-Opener-Policy: same-origin`.
For the policy to hold, the proxy keeps pgAdmin's redirects under its path, and
the shipped nginx edge refuses a path with a dot segment hidden by an escape,
which the browser checks as part of pgAdmin's path but nginx would resolve to
another route; a proxy that takes its place must refuse it too.
This narrows what an injected script could do, but it is not an origin boundary:
pgAdmin shares the origin's browser storage, and only a separate origin would
remove the shared session, which this release does not provide. Keep the pinned
image and its default security headers, enable the profile only where it is
used, and grant `agent.admin` only to operators. pgAdmin connects as the database
owner, and the Agent audit log records no SQL (only
`agent.database.pgadmin.setup` and `agent.database.pgadmin.open`), so treat
pgAdmin access as full database access.

**Troubleshooting.** For the HTTP-only local stack, set
`AGENT_PGADMIN_COOKIE_SECURE=False`. If the dashboard reports pgAdmin
unavailable, check `docker compose logs pgadmin`. Before setup, the container is
healthy and logs `Waiting for first-time setup in Admin -> Database.`; after
setup, unreadable bootstrap storage or an unavailable PostgreSQL stops it. A
setup that cannot write the bootstrap volume is recorded as failed: fix the
volume and set up again. To turn access off, reset **pgAdmin, private address**;
removing the profile keeps the volume.

## What a job does

```text
POST /v1/agent/jobs             owner queues work
  → enrolled host claims        exact shared-live capability attestation
    → runner creates/starts     one retained Docker group and its writable layer
      → native Agent CLI        one live process/session per member chat
      → normalized events       streamed to the owner over SSE
      → model calls             the owner's provider, on their own key
      → push and pull request   git/gh as the owner, through the GitHub relay
  → turn settles                the workspace stays in the retained sandbox
```

The platform never pushes or opens a pull request itself. When the owner asks,
the agent does, as the owner, through the [GitHub relay](#the-github-relay), and
the pull requests it opens are recorded for the conversation
([Resume, Fork, and pull requests](#resume-fork-and-pull-requests)).
**Watch PR and merge** asks the agent to merge once required checks and reviews
pass; the repository's GitHub rules decide what may merge without a person.

Credential boundaries:

- **No repository credential enters the sandbox.** The owner's GitHub token stays
  in the control plane for the GitHub relay. The runner's clone credential is
  read-only, scoped to one repository (a named project's chat gets one for each
  of its repositories) and never written to `.git/config` (it
  travels in git's environment), and the runner refuses to start the agent if it
  finds the token anywhere under `.git/`.
- **git and `gh` act as the owner without the owner's token.** A member's
  `GH_TOKEN` is its residency's placeholder, which only the GitHub relay accepts.
- **Model and MCP credentials are narrow.** The CLI runs on the owner's provider
  key, handed over only in that owner's claim and residency, or, on a provided
  model, holds only a placeholder that the model relay accepts. Its residency's
  MCP credential reaches only the MCP relay, and there only the servers the
  conversation's bindings authorize, while the residency serves a running turn.
  Neither can write the event log or end the job; only the runner's token can.
- **There is no per-job spend cap and no local quota.** The provider keeps the
  key's quota and bill.

### Temporary workspaces

A job created with `"repo": null` starts a conversation without a repository.
Any user with `agent.use` may create one, and its claim carries no clone or
`GH_TOKEN` credential. The host makes `/workspace` a new Git repository on `main`
with one empty commit, the same on every host
(`77bbec2039abcd5c7663078db4f90f3c860a751a`), which becomes the job's base. Its
`.git/info/exclude` ignores Python bytecode, `.pytest_cache`, `.mypy_cache`,
`.ruff_cache`, `.venv` and `node_modules`, as a repository's `.gitignore`
would. The Git view and the changed-file counts apply the same rule themselves,
so they leave these out even when the agent has replaced `.git`; a file that is
committed or added, or that a `.gitignore` in the workspace takes back, is
listed, and so is build output such as `dist/`. A
request that also names `base_ref`, `base_sha` or `environment_id` is refused.
The GitHub relay sends the agent's requests without credentials and records no
pull request. Everything else (archive, delete, Fork, Side chat, goals, MCP,
retention, checkpoints, S3 archiving) works as for a repository chat, but no
project memory is built. `temporary=true` on `GET /v1/agent/jobs`,
`/conversations` and `/sessions` lists only these conversations and cannot be
combined with `repo`. While a configured GitHub App cannot be loaded, creating
one answers `503`, like any job.

`GET /v1/agent/jobs/{job_id}/workspace/archive` downloads any retained chat's
`/workspace` as a gzipped tar. The host compresses it to disk first, so a
workspace over `workspace_download_max_mib` (default 1024 MiB, before
compression) is refused with `413` instead of arriving truncated. The download
leaves out Git data and the platform's own tool folder,
`/workspace/.cloud-agent-tools`, though both count toward the limit. The file
stays on the host's disk until it is sent, so an account has at most two
downloads open at a time, and one more is answered `429`.

### Conversation titles

A new conversation is titled with its prompt's first meaningful sentence, at
most 80 characters, cut at a word's end where it has one. A link in it becomes
its host and last path segment (`github.com/…/issues/123`). Heading, list and
quote markers, fenced code and inline-code ticks are left out, and so are a
request opener such as "Can you" or "Please" and quotes around the whole
sentence (`task_titles.py`). The web app shows a title on one line and cuts it
where its space ends, with the whole title in its tooltip. The owner can
rename it; follow-ups keep the name, and forks inherit it.

An agent that names its own session during a turn names the conversation
instead. The host reports the name as a `lifecycle` event of phase
`session_title`, and the control plane tidies it like a prompt's title and
stores it as `generated`, which admin pages show. It replaces the title taken
from the prompt or an earlier agent name. An owner's rename and a fork's
inherited title stay, and a name from an attempt that no longer holds its
lease is dropped. Claude Code reports the name its owner gives with
`/rename <name>` (`system/session_title_changed`) from the second prompt on:
the first prompt starts with the platform's notes, so the CLI reads a
`/rename` there as text for its model. A resumed Claude session reports its
name again, so a fork, which resumes a copy of its source's session, keeps
its inherited title. An agent over ACP reports a name in a
`session_info_update`; Grok Build names its sessions itself, and a name it
sends after its turn has ended is not used.
Codex, OpenCode, Kilo and pi report none.

The platform asks no model for a title, and Claude Code as the runtime
launches it writes none: the pinned CLI asks its model for a title only when
an Agent SDK host launched it and nonessential traffic is allowed, and the
launch sets `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`.

Admin pages show an agent's name and the owner's rename, never a title taken
from the prompt. An admin session page without one is headed **Session in
*owner/name***, or **Scratch session** without a repository, and a turn page
**Turn *n***. The ID follows once under the heading, with **Copy**.

### Conversation status and run history

The UI shows **Queued**, **Running**, **Idle** or **Failed**. A running turn wins
over queued ones; otherwise the latest turn decides, and completed and
user-stopped turns leave the conversation idle. The owner API reports this as
`conversation_state`, separate from the selected job's `state`. A turn's
execution history appears only when it had several attempts, and viewing history
never restarts or moves a task.

### Native agent questions

Claude Code `AskUserQuestion`, Codex user-input requests, and OpenCode/Kilo
questions open a dialog while the turn waits; submitting continues the same
native tool call. **Answer later** closes it, **Review question** reopens it,
and **Skip** declines. Claude Code `ExitPlanMode` uses the same dialog:
**Approve plan** lets Claude leave plan mode, and **Skip** asks it to keep
planning. Pending questions are read from the resident agent, so a reload finds
them again. A turn that leaves more than 32 of them unanswered fails. An answer
names the job, attempt and request, both the API and the host fence it, and
answers are never queued as follow-ups. Codex lets the model ask in its default
mode only with `features.default_mode_request_user_input`, which every launch
sets. Claude Code and Codex refuse a question from a subagent.

Deploy the runner, Sandbox Manager and rebuilt sandbox image together. The
`http-agent-live-bridge` helper pin is `5`
([native conversation recall](context-recall.md)), and anything older fails the
turn-time attestation. Before starting a replacement OpenCode/Kilo process, the host
installs its trusted bridge into the retained container, keeping the workspace
and native sessions.

## Who may run a job against which repository

A repository needs at least one entitlement, the user's GitHub connection or the
deployment allowlist; job creation fails closed without one.

**User connection.** The user authorizes the GitHub App through the frontend
callback. The control plane exchanges the code for a user token, records the
account in `agent_github_accounts`, and stores the installations GitHub reports
in `agent_repo_grants`; reconnecting removes grants the user can no longer reach.
The composer, job creation, claims and workspace reads check repositories
**as the user** through `/user/installations/{id}/repositories`, and only
repositories the user can **push** to qualify. The answer is cached per user for
the time in **Keep GitHub repository lists for** (60 seconds by default; under
Advanced on **Admin → Settings → Integrations**). Do not replace this check with
an installation-token listing: GitHub can report an organization's installation
to a collaborator who can see only one of its repositories, and the installation
token would expose the rest.

The user token stays in the control plane, encrypted with
`AGENT_SOURCE_CONTROL_ENCRYPTION_KEY`. GitHub App user tokens last eight hours,
with a six-month, single-use refresh token; refresh starts five minutes before
expiry under a row lease. A connection without a usable token grants nothing, and
the composer asks the user to **Connect GitHub** again. Connecting and installing
the App are separate steps: if the App is not installed on the user's own
account, the connect flow offers GitHub's installation page (the user can choose
**Not now**), and **Configure repositories** and
**Configure repository access** open the same page.

An account keeps the **GitHub API address** that was set when its user connected
(`connected_to`). After a change of the address the user's token is not used until
they connect GitHub again. **Settings → Integrations** says so, and the composer
asks for the connection. In every chat `git` and `gh` are refused with that
reason. In a chat whose repository is checked as the user, the next message is
refused with it as well, and a goal pauses with it. Once the former address is set
again, the connections made at it are good again. Someone who disconnects
meanwhile has to end the authorization on GitHub, since the platform does not ask
GitHub to.

The address is another way to github.com's API, such as a proxy, for the requests
of the control plane. Another GitHub server does not work: users sign in at
`github.com`, and repositories are cloned from there. `git` and `gh` in a chat
always use `github.com` and `api.github.com`, whatever the address is.

**Deployment allowlist.** `AGENT_REPO_ALLOWLIST` (comma-separated `owner/name` or
`owner/*`) is for single-tenant use. It is not per user: every admitted user may
have the platform clone every listed repository with the deployment's App, so
list only repositories all of them may work on. It grants no push; pushes and
pull requests always use the owner's own connection. When the App's OAuth
credentials and `AGENT_GITHUB_APP_INSTALL_URL` are configured, the composer still
requires a connection before any repository can be chosen; until then a task
runs in a [temporary workspace](#temporary-workspaces).

**Withheld repositories.** GitHub can refuse a user who has access, until
something changes there: the organization requires its single sign-on or admits
only the addresses on its IP allow list, or the App's installation is suspended.
None of these is treated as an outage. A new message, a claim and a goal are
refused with the reason, and **Settings → Integrations** names each such
organization. After signing in to the organization, the user also has to
reauthorize GitHub there. GitHub leaves an organization out of the user's
installations when the user connected without its sign-on, and gives at most its
number, so the page then says that one is missing without its name. The control
plane asks for the installations beside the repositories and waits three seconds
for them. If GitHub does not answer in that time, the repositories are listed
without that notice and the log has `agent_github_installations_unavailable`. A
list that lacks only withheld repositories is kept as long as a whole one, until
the user refreshes it or connects GitHub again. A claim ends its turn in the same
way when GitHub refuses the App itself the clone token for one of these reasons,
or for a permission that the installation has not approved. While GitHub does not
answer or limits the rate, the claim goes back to the queue. An organization with
an IP allow list has to add the control plane's public address and those of its
hosts.

**Renamed or moved repositories.** A chat keeps the `owner/name` it started
with. When GitHub redirects that name, the check follows the one redirect, on the
configured API only, and asks the same two questions of the repository behind it:
whether one of the user's installations covers it, and whether the user can push
to it. If both hold, the chat's files, changes and terminals stay open, and a new
message is refused with the repository's present name, to start a new chat with.
An active goal pauses with the same reason. A positive answer is kept for as long
as a permission answer, and dropped with it.
Nothing else follows the redirect: the allowlist, the installation tokens and the
GitHub relay all go by name. A repository created later under the old name is
checked for itself.

**Projects.** A chat of a named project works in several repositories, each in
its own folder. A new message, a claim and a goal need all of them. When GitHub
refuses one, or cannot answer for it, only that repository's folder closes:
opening it or a file in it answers the reason, and the **Changes** view lists it
as not shown. The sandbox host decides where a path leads, so a link into the
closed folder is refused too, and a renamed folder stays closed. Terminals, the
workspace download and restoring files reach every file, so they need every repository. A repository that passed
the check is not checked again for 15 seconds. Only a host that advertises
`closed-repositories-v2` can close one folder. Until a host is upgraded, a
refused repository closes the whole workspace of a chat there.

**Open terminals.** An open terminal is checked again about once a minute. Once
GitHub refuses a repository of the chat, also when the chat has only one, input
is refused, the stream ends and the chat's terminals are closed. While GitHub
does not answer, an open terminal goes on for 15 minutes after the last check
that passed, also when the page connects to it again. When the owner has to reconnect GitHub, input is refused but the
terminals are kept until their usual time limits.

**Disconnecting.** **Disconnect GitHub** under Integrations deletes the account,
token and grants and asks GitHub to withdraw the authorization. Uninstalling the
App revokes the platform's installation access.

## Sandbox inventory, resource usage, and controls

The admin **Sandboxes** page lists every group recorded as running, including
containers retained between turns; Fork members share one row. **Running**,
**Stopped** and **Removed** choose the list, and **Sort and filter** has the other
states, the server, the activity and the order. The search covers titles,
repositories, owners, hosts and their server names, agent versions and container
identifiers, and combines with the filters, which the page's address keeps. The
list is read again every 30 seconds from `GET /admin/agent/sandboxes` (default
`state=running`; `state=all` for every state). The figures above it always count
the running sandboxes, without those that were removed from the list.

A row opens the page of its sandbox: readings, lifecycle, container identity,
member tasks, deletion attempts and history, but no native session identifiers,
credentials, prompts or raw container diagnostics. The menu of a row and of the
page holds every action below. Each action first reads the sandbox again, says
what follows, and asks once. The request names the container, generation and last
activity that were read, so what changed since is refused, and a list that is read
again meanwhile changes nothing about it.

### Stopping an idle sandbox

**Stop** stops the shared container for every member of the group
and keeps its workspace and native sessions for a later turn. The API checks the
reviewed container, generation and last activity, and refuses a busy group, a
group with open terminals, and one whose terminal observations are stale; the
host repeats the idle check before stopping. When the terminal report is zero,
missing or older than 90 seconds, the sandbox's page (and a stop request) asks the
owning sandbox manager for the group's terminal count directly. An unavailable sandbox
manager or unknown activity keeps stopping refused, and the question shows the
recovery step. The request is audited and shown as pending until a host
observation confirms the stop, so an offline host cannot complete it, and new
turns wait meanwhile. Stopping neither deletes the container nor frees its disk.
When the host has already stopped the container itself, the question says so, and
its next heartbeats [record the stop](#the-idle-clock-and-safety-watchdogs).

### Deleting a sandbox

**Archive and delete** removes a stopped or dead, idle container after its
whole retained filesystem (`manifest.json` and `container-rootfs.tar`, with the
workspace and native session files) has been uploaded to the
**Sandbox archives** bucket and verified
([Sandbox archive storage](#sandbox-archive-storage)). New turns, Fork and
workspace operations wait while the archive is prepared. An archive over 100 GiB
is refused, and so is one that the host has no disk space for; the sandbox's
page says which. A refusal or a failed upload keeps the container. The host
removes the container only after the object's checksum and length match and the
receipt is committed; if the host reports the container missing or changed first,
the request fails for operator review. Once an archive is verified, an uncertain
deletion acknowledgement keeps admission blocked and retries the same request,
and the sandbox manager keeps its deletion receipts on its persistent volume
across restarts.

**Delete without archive** removes the same container without uploading
anything, and needs no bucket. The host still refuses a running, busy or changed
container, and native resume is marked lost only after the host confirms
removal. While the host is offline or removed from the pool, the page says so,
and what ends the wait: the host reconnecting, or being enrolled again. The
exception is a host whose server its provider confirmed `terminated`: after 10
minutes of silence, the container is taken as gone with the machine and the
deletion finishes without it (`host_reclaimed` in the sandbox's history and
audit), even after automatic retries have stopped. Because the workspace files
and native session history cannot be recovered, the red button stays disabled
until you type the phrase shown, such as `delete 1 sandbox`.

**Delete without archive** also takes over a request for an archive that waits for
its turn or for its next attempt, or whose retries have stopped. The host first
deletes what it had packed, and the control plane aborts the uploads. While an
attempt runs, the action is refused; try it again later. Once an archive is
verified, the request for it deletes the container, and the archive stays in S3.

A `cold` sandbox lives only in its
[checkpoint](#restoring-a-removed-hosts-sandboxes), so
**Archive and delete** refuses it. **Delete without archive** deletes it at
once, with no host call, once the host it names is gone (removed, forgotten, or
silent for 30 minutes). One transaction marks it `lost` and deleted, marks its
chats' native context lost, fails their queued turns and supersedes its
checkpoint receipts (`checkpoint_only`), so the chats cannot continue and the files
in the checkpoint are lost to them. The checkpoint objects stay in S3 under
the bucket's lifecycle rules; the control plane deletes no objects. Until the
host is gone, the next message to one of its chats restores it, and
**Remove from the list** can hide it.

A sandbox may have no container at all: its first turn failed before the host had
made one, or its last restore failed. While one of its chats may still continue in
it, the deletion is refused: the checkpoint can be tried again
(`restore_awaited`), or a message waits to run (`turn_awaited`). Have the waiting
message stopped or the chats deleted, then delete the sandbox. The chats of a
closed account do not count, so close the account of an owner who is suspended.
Chats that lost their context do not count either, and a checkpoint cannot be
tried again while archives are disabled.

Otherwise **Delete without archive** asks the host to prove that it holds no
container. The host also records that it must not create one of this generation
later, under `deleted-sandboxes/` in its archive state directory, and only then
is the sandbox deleted (`container_absent`). Its chats cannot continue, and the
files saved in a checkpoint are lost to them. If the host does hold a container,
the request fails and nothing is deleted. The host's next report then adds the
container. It does not for a `cold` sandbox, whose container is left from a
failed restore: remove that container on the host, restart the host's sandbox
manager, which counts it until then, and delete the sandbox again. A host
removed from the pool is not asked, and its history record can be forgotten. The
host must run this release or a later one; an older one fails the request.

**Sandboxes of deleted chats are removed automatically.** When an owner
permanently deletes the last chat in a sandbox on an online host, a sweep that
runs every minute (actor `user-deletion-sweeper`, source `system`) stops it and
queues its deletion, archived first while the **Sandbox archives** policy is
enabled. A sandbox that never had a container is deleted 15 minutes after its
last change. If its host refuses, the wait doubles each time, up to a day. A
sandbox that another chat still uses is never touched.

Both deletions also accept a sandbox still recorded as running, but only when the owning sandbox manager confirms that the container is
stopped or dead, and idle. On failure, the error names the cause (missing host
registration, an absent or refused advertised URL, a missing or rejected sandbox
manager credential, a connection failure, a timeout, or unavailable status), and
the control plane logs `agent_sandbox_delete_verification_failed`. For a
connection failure, check the
[reverse sandbox manager route](#the-way-back-the-control-plane-reaching-this-hosts-sandbox-manager).

Deletion keeps chat history, memberships, execution records and audit receipts,
but deleted native sessions cannot resume. Each row shows a deletion as pending,
failed or deleted, and a finished one leaves the list (**Removed** has it).

**How requests run.** The control plane works on two requests at a time: one that
has its sandbox packed and sent to S3, and one of all others. Each kind is
handled in order. Only transient failures retry, with backoff from one minute to
one hour, for up to eight attempts or 24 hours after the first one. If the host
answered the last of them but no archive was verified, the request fails, the
host deletes what it had packed, and you can request either deletion again. Any
other stopped request stays fenced. After you fix the cause, **Resume deletion**
starts a new retry window for the same request, keeping its archive or discard
choice and any verified receipt. The sandbox's page shows each request's attempts (host,
last confirmed stage, outcome, failure code); this history is best-effort and
never holds up a deletion.

When the host did not answer the last attempt, or the control plane was killed
during it, the host keeps what it had packed. The packed archive takes disk space
and one of the host's four places for pending archives until you choose
**Resume deletion** or **Delete without archive**.

### Removing a sandbox from the list

**Remove from the list** hides a stopped sandbox, or one whose owning host has not
reported for more than 90 seconds, without contacting the sandbox manager, so a
retired host does not leave an entry that can never be cleared. The server refuses
it while turns, workspace operations or a deletion are active. It keeps every
record and deletes nothing: no container or file is removed, no archive is made
and no disk is freed, so restore the sandbox manager connection to finish archival
and deletion. **Removed** lists these sandboxes, and **Put back on the list** in
the menu undoes it; a matching host observation or new work also brings the entry
back.

### Batch operations

Tick rows, or the box in the heading (only what the current filters show), then
press an action in the bar above them. Pressing it reads each sandbox and lists
those that will be left alone, with the reason; nothing is applied yet. The button
names the action, the number of eligible sandboxes and their owner, such as
_Archive and delete 2 sandboxes owned by ada@example.edu_, and is red for the two
deletions. **Delete without archive** also asks you to type `delete N sandboxes`
first. **Archive and delete** leaves out a sandbox whose earlier deletion without
an archive ran out of retries, because the server would go on without one. One
confirmation then applies the action to the eligible entries, with the
same checks as for one sandbox, up to four at a time. A stop or deletion result
means the request was accepted (a cold sandbox's deletion is done at once).
Skipped and failed entries say why and stay ticked, and expired reviews and
changed containers are refused.

### Resource measurements

CPU is occupied cores between Docker samples, memory excludes inactive file
cache, and network and block I/O show cumulative counters and rates, all for the
whole shared container. The sandbox's page also shows process and terminal counts,
session capacity, active operations and sandbox age (counted from
group creation, not container uptime). The sandbox manager samples Docker in the
background and sends the observations with the heartbeat, each keeping its
original age. Readings older than 90 seconds are marked stale and left out of the
fleet totals, which show their coverage; a current heartbeat does not mean
current measurements. Only the latest observation is stored, so there is no
resource history.

### The owner's Usage page

**Usage** in the account menu (`/usage`) shows each owner their own containers,
what the running ones use now, and what their work used over the last 7 or 30
UTC days. It reads three owner-scoped routes, none of which names a host,
container ID, image or generation:

| Route | What it reads |
|---|---|
| `GET /v1/agent/usage/containers` | Containers behind chats the owner has not deleted, active first, with limits and the latest sample of a running one. Fresh samples (90 seconds) are summed into current CPU and memory. |
| `GET /v1/agent/usage/resources?range=` | For `today`, `7d`, `30d` or `all` (`7d` when absent), per UTC day, week or month: running time from the lifecycle events in `agent_sandbox_events`, and measured CPU and memory from `agent_sandbox_usage_days`. |
| `GET /v1/agent/usage/tokens?range=` | The admin Usage aggregation over the same range, filtered to the owner's runs: reported tokens and turns by bucket and by model (see [Usage](#usage)). |

Running time counts the `starting`, `running` and `stopping` states. Each
accepted sample adds the time since the
previous one (at most 120 seconds), and its CPU and memory over that time, to the
container's rows for the UTC days it covers, split at midnight. The page shows
how much of the running time the measurements cover, and that its days are UTC.
It shows no disk usage and no cost.

## Usage

The owner's Usage page, the admin Usage page (`/admin/agent/usage`), a run's
usage line in a conversation's Context tab (`/v1/agent/jobs/{id}/usage`), Token
stats in the same tab (`/v1/agent/jobs/{id}/thread/stats`) and the admin run
detail all show the tokens each turn's agent reported about its own model
calls. They are not a provider bill, and these pages hold no pricing,
quota or billing. Several accounts using keys of one provider account share that
account's allowance. The model relay keeps its own record of provided-model use
([Provided models](#provided-models)), which the admin Usage page shows beside
the reported tokens as an estimated cost
([The admin Usage page](#the-admin-usage-page)).

Each count stands on the answer that it was reported for, or on the whole attempt
where the agent counts only that, among the attempt's
[spans](database-schema.md). What the spans of an attempt add up to is stored in
`agent_attempt_totals` in the transaction that ends the attempt. An attempt that
runs, or whose row is missing, is added up as it is read. A repeated report counts
once, a retry's attempt counts as its own report, and a Fork's copied history is
not counted again. A turn that reported nothing shows as pending, then
unavailable, never as zero.

Context insights reads the same tables. What an attempt's requests carried is among
its totals, so no step is needed before the page can be opened.

| Agent | What it reports | Input total |
|---|---|---|
| Claude Code | Anthropic counters per response, and at the end of a turn for everything it spent, subagents and compactions included: uncached input, cache reads, cache writes, output | The three input counters added |
| pi | The same counters per assistant message | The three input counters added |
| Codex (0.145.0, 0.174.0) | `thread/tokenUsage/updated` per model call: `inputTokens` (cached included), `cachedInputTokens`, `cacheWriteInputTokens`, `outputTokens`, `reasoningOutputTokens` | `inputTokens` |
| Grok Build (1.0.92) | At the end of each prompt, a failed one included, for the prompt and the subagents it waited for: `inputTokens` (cached included), `cachedReadTokens`, `cacheCreationTokens`, `outputTokens`, `reasoningTokens` | `inputTokens` |
| Antigravity (1.5.25) | With the answer to each prompt, a failed one included, for the main conversation: `inputTokens`, `cachedReadTokens`, `cachedWriteTokens`, `outputTokens`, `thoughtTokens` | The three input counters added |
| Muse Code (1.4.25) | Nothing | None |
| OpenCode (1.18.9), Kilo (7.4.17) | Per model request, a compaction's and a subagent's included: uncached input, cache reads, cache writes, output, reasoning | The three input counters added |

Codex, Grok Build, Antigravity, OpenCode and Kilo report reasoning tokens, which are
part of the output and shown beside it. OpenCode and Kilo count them beside their
output, so the platform adds the two. No agent reports a cost or a request count, so those are always null.

**What is not counted.** Codex reports each model call with its thread's running
total. A call counts toward a turn only when the notification names that running
turn, or comes from a subagent spawned during it. A call that Codex reports again
in a later turn counts once. Calls from a subagent after its turn ended, or spawned
in an earlier turn or process, and malformed reports count nowhere, so a provider
can bill more than the totals show. The pages say so where the numbers appear.

Claude Code reports everything it spent as a total of the whole session, so a turn
counts as the growth of that total. The first turn of a process that resumes a
session, after an idle time, a model switch or a move to another host, has no
total to start from and counts only the main conversation's calls. So does every
turn of a Claude Code version that reports no such total. Claude Code 2.1.220
leaves the call of `/compact` out of the total, so that call is not counted;
2.1.337 includes it.

pi reports no usage for the model call that writes a compaction's summary, so that
call is not counted.

OpenCode reports no usage for the short request that names a new conversation, so that
request is not counted. Turns from before the platform counted the requests of OpenCode
and Kilo hold the counts of the main conversation, which are read from their events.
They hold none of their subagents' requests, so those are missing from their totals.

Grok Build leaves the subagents it runs in the background out of what it reports,
and Antigravity leaves out all of its subagents. What these two spend by
themselves between two runs is not counted either.

OpenCode and Kilo figures include the requests of the subagents that the main
conversation starts. Requests of a subagent's own subagents are not counted.

### The admin Usage page

**Admin → Usage** reads `GET /admin/agent/usage`. Beside the reported tokens it
shows:

- **Window.** The last 24 hours, or the last 7, 30 or 90 days, up to now. **Dates…**
  takes whole UTC days instead, 90 at most; today's part ends now.
- **Account status.** A ranked user whose account can no longer run agents
  carries the status the account's page shows for it: Suspended, Closed, Access
  withdrawn, Waiting for approval or Declined (the response's `accounts`). A
  user is named as every admin page names an account
  ([Local accounts](local-accounts.md)). The name opens the account's page, and
  the rest of the row narrows the page to that user.
- **One user or model.** Held to one user or one model and nothing else, the
  page also reads all turns of the same window. Each day then shows the
  selection's part of all turns, and the ranking it was chosen from keeps every
  row with the chosen one marked. If all turns cannot be read, the part is
  drawn alone and the page says so. With more filters, only the selection is
  shown.
- **Estimated cost.** What the model relay recorded for provided models: each
  request's tokens at the model's listed prices then, added up over the whole
  UTC days the window touches and narrowed by the user and model filters (the
  response's `provided_cost`). The relay records cost by UTC day, so a window
  that starts or ends during a day counts all of that day, and the page says
  "whole UTC days" under the cost. `provided_cost.by_day` has the cost and the
  requests of each of these days, and today's so far. A request of a model
  without a listed price is recorded at no cost. `unpriced_requests` counts
  these requests, in total and for each day. It goes by the prices listed now,
  so it leaves out a model that got a price since, one taken off its
  connection, and a request on the same day as a priced one of the same
  account, model and connection. It counts a model that was listed at a price
  of zero and is listed without one now. Where no request of a day or of the
  window has a price, the page shows a dash and the number of requests instead
  of a cost of zero. Where only some have none, it says how many, for a day in
  the chart's reading and for the window under the figures, and each ranking
  says behind its information icon that a cost there can leave some out. The
  cost is not a bill, and a turn on an owner's own connection is not in it. A
  selection narrowed by agent or repository has no cost, because the relay
  records neither. The cost's change is from as many whole UTC days just before
  its own (`provided_cost.previous`): the window before a window that starts
  during a day ends in that day, so comparing with it would count that day on
  both sides. The page shows the cost, a cost column in both rankings and
  **Cost** in the chart of days only where the relay recorded a request on
  either set of days.
- **Change from the window before.** A percentage (a multiple such as `10×`
  at tenfold), or, when the previous value is below a tenth of the current one,
  the previous value itself (`from 7`), with the change in its tooltip: a
  change from a near-zero baseline says more about the baseline than about the
  change. Each change names the window it is from (`from 7 in the previous 7
  days`); the cost's names its UTC days by count, and its tooltip gives their
  dates.
- **CSV.** Each ranking downloads as CSV with a header row and the numbers it
  shows, unshortened. The cost column's header names the whole UTC days it
  covers, since the other columns count the window. The response ranks the 20
  largest users and models and adds up the rest as Other; when it did, the
  tooltip of the ranking's **CSV** button says so, and the file has the rows
  shown and Other.

## Operation measurements

**Admin → Measurements** has two views. **Startup** shows how long every turn
took to start, from [the stages it recorded](#the-stages-of-every-startup), and
nothing has to be turned on for it. The rest of this section is about the other
view, **Terminals and files**.

It times terminal opens, and file listings and reads, while an administrator has
turned collection on, and shows the timings and samples below its switch. It
needs no configuration; the
[profiling variables](../../ENVIRONMENT.md#sandbox-manager-runtime-and-reporting)
can override who controls it. The view uses
`GET /admin/agent/profiling-control`, `POST /admin/agent/profiling-runs` and
`POST /admin/agent/profiling-runs/<run>/stop`, and the audit log records every
**Turn on** and **Turn off** under `measurements`.

- **Turn on** asks what to measure (**Terminal opening**, **File access**) and
  where (one online or draining server, or **All servers**), then collects until
  **Turn off**, whether or not the page stays open.
- **Samples come only from real use:** opening a terminal, and listing or
  opening files in a workspace. The switch starts no work of its own. One
  terminal interaction can store several samples.
- **Startup samples** are from when the page still measured startups. They stay
  in the list.
- **Turn off** stops selecting new operations. Measurements already under way
  finish, and stored samples stay.
- **On and Off are the stored configuration,** not what every process has
  applied. The control plane applies a change at once; each runner picks it up
  at its next sync and passes it to its sandbox manager, so a server can take
  about 30 seconds to start collecting and about 5 seconds to stop. A runner
  that cannot reach the control plane keeps its last configuration until it
  can.
- **No switch.** **Set by deployment configuration** means the control plane is
  in environment mode (`AGENT_OPERATION_PROFILING_MODE=environment`): a static
  run descriptor decides, and the deployment may still be collecting.
  **Unavailable** means profiling is disabled on the control plane
  (`AGENT_OPERATION_PROFILING_MODE=disabled`, or an invalid value).

### The stages of every startup

Every turn records the stages of its startup, whether or not measurement is on.
In its log they are spans of the kind `stage`. The runner makes these of events of
the type `stage`, which a runner of an earlier release uploads as they are:

| Field | Meaning |
|---|---|
| `ended`, `began` | The stage that ended and the one that began, at the event's `occurred_at` |
| `state` | `failed` or `stopped` for a stage that did not end well |
| `facts` | On the end of `startup`: the path of the start (`startup_path`), and what it did to the container, the agent's process and the workspace (`container_action`, `resident_action`, `workspace_action`) |
| `within`, `stages` | The stages that ran inside the one named, each with its `name`, `started_at` and `duration_ms`. Its own `within` is the place in the list of the one it ran inside |

`startup` lasts from the claim until the prompt has reached the agent. The
runner's stages follow one another inside it, and a new chat's `clone` runs
beside them. The stages inside `supervisor_acquire` and `resident_start` are the
sandbox manager's, also those of a call that failed. A stage holds no output, no
error text and no container id. One that began and never ended is where the
turn's process died.

The stages bring no upload before the prompt, and nothing waits for them: they
go with the turn's next upload, or by themselves after five seconds. The names
are in `cloud_agent_shared/trajectory/stages.py`.

**Admin → Measurements → Startup** shows the startups of a period, on one server
or on all:

- **Medians, percentiles, the shortest and the longest** are of the startups
  that ended well. **Not finished** counts the others: failed, stopped, cut off
  or still under way.
- **A row of By path and agent** holds the stages and the list below it to that
  path, agent, version and execution profile.
- **Stages overlap,** so their times do not add up to the startup. Those that
  the sandbox manager timed stand below the runner's stage that called it.
- **A startup** opens with its stages on a timeline. A turn's page in
  **Activity** links to the startup of each of its runs.

Three admin routes read them:

| Route | Answer |
|---|---|
| `GET /admin/agent/startups/summary` | The startups of a period: how many there were and how each ended, and the median, 95th percentile, shortest and longest of those that are done, together and by agent, agent version, execution profile and path. Then each stage, with the part that ran it |
| `GET /admin/agent/startups` | The startups themselves, newest first. With `job_id`, `thread_id` or `attempt_id` and no `since`, those from any time |
| `GET /admin/agent/runs/{job_id}/attempts/{attempt_id}/trajectory?kind=stage` | One startup with its stages |

A startup that was still open when its attempt ended is `lost`. An attempt whose
process never started has no stages, and is counted as `never_started`. A
summary counts nothing from before stages were first recorded, which is its
`recorded_since`. Above 3,000 startups its stages are those of one startup in
`stages_one_in`, and every other figure is still of them all. A period with too
many startups to sum up within five seconds is refused.

## Reading a task's recorded events

The admin console shows tool-call measurements and reported token usage, but has
no route to a task's raw runtime events; owners read their own through the
session routes. **Do not read `agent_job_events.payload` directly.** A `psql`
query returns prompt text, tool arguments and tool output with no audit record,
no size bound and no column allowlist. If an investigation needs raw events,
build an audited route.

**The audit trail.** _Admin → Audit log_ (`GET /admin/agent/audit-log`) shows who
did what, to whom, with what result, newest first, paged by `before` (the oldest
`id` of the previous page). Each action is declared once in
`cloud_agent/domain/audit.py`, with a `category` (`accounts`, `settings`,
`servers`, `sandboxes`, `measurements`, `sensitive_access`, `access_control`,
`admin_access`),
its target (`target_type`, `target_id`) and the user it affected
(`target_user_id`).

- **Who acted** (`actor_type`, derived from `actor_id`): `admin`,
  `named_token` (a [named admin token](local-accounts.md#admin-tokens),
  `token:<token id>`, shown with its name and owner), `break_glass`
  (`ADMIN_TOKEN`, first-run setup, the bootstrap command), `service`, `system`,
  `user` or `anonymous`. The page shows `admin`, `named_token` and
  `break_glass` unless asked for everything (`actors=all`), one account's
  history included; break-glass access is always shown, in red, and the shared
  `ADMIN_TOKEN` with the warning that no person is attached. Its uses are
  recorded as `agent.admin_token.shared_use`, at most once per client per
  hour ([The shared recovery token](local-accounts.md#the-shared-recovery-token)).
- **Names** are kept as they were when the row was written. The page names
  the acting and the affected account as every admin page names an account
  ([Local accounts](local-accounts.md)), from the account as it is now; one
  that no longer exists keeps its recorded name and the end of its id. A
  sentence keeps the recorded name with the end of the id. Erasing an account
  deletes no audit row.
- **Outcome** is `applied`, `refused`, `failed`, `replayed`, or `requested` for
  work that runs later. A requested sandbox deletion or compute operation
  carries its final result; the worker's steps are in the sandbox's history.
  Removing a server deletes its operations and keeps their results. One that
  had not ended is kept as `cancelled`, but the release of a server already
  gone as `applied`. While a compute operation runs, `progress_at` is when it
  last changed. A request with no result and no change for 6 hours reads as
  stale, with how long since that change; a sandbox deletion, which has no
  operation to read, counts from the request. A server request whose operation
  is gone and whose result was not kept has the result `unrecorded` and reads
  *Outcome no longer recorded*.
- **Filters.** `user=<account id>` shows everything about an account, and
  `target_type=` with `target_id=` everything about one host, sandbox or server
  operation. `document=` with `setting=<key>`, and `host=` for a server's own
  value, keeps the saves that changed one setting: the records of its history,
  under any name the setting had. `action=` keeps one exact action; `actor=` matches text in the
  actor's id or name or a named admin token's name, `target=` in the
  target's type, id or name or
  the affected account's id or name, and `q=` in any of them, the action, the
  caller's address, the reason or the details; each case-insensitively, with
  `%` and `_` taken literally. `since=` and `until=` bound `created_at` (from,
  inclusive; until, exclusive). Every filter is a condition on the row, so
  `before` pages the same filtered list. The page keeps its filters in the
  address bar, with `entry=<id>` for the entry that is open, so a link opens
  the same rows and the same entry. It asks for the last 24 hours or 7 days, or
  for whole days in the viewer's time zone.
- **Changes.** An opened entry shows a change field by field, before and after,
  with the raw `details` one click away. A change to the configuration
  (application, server and archive settings, the server for new sandboxes, a
  server's turns at once and lease, compute defaults, the SSH key, the Server
  setup values and autoscaling) is saved in one transaction with its row, which holds the
  fields that changed as `changes: {field: {previous, value}}` and the new
  `revision` of what was changed. When the row cannot be written, the change
  stands and its revision is missing among the rows. Of a secret it says only
  whether it was set, replaced or cleared, and a text over 4,096 characters is
  cut there, with its length and a hash. A save that changes no value adds no
  row and raises no revision, except in the forms of autoscaling and of a server's
  lease, whose every save starts a new revision.
  Values imported from a server's environment at its first contact are recorded
  as a service's change, by `service:host-settings-import`, and the turns at once
  that auto-scaling sets by `service:cloudlab-autoscaling`.
- **Export.** The page's export reads the same route a page of 100 at a time
  and writes the rows the filters match, newest first, as CSV or JSON, each
  with the sentence the page shows. It stops at 5,000 rows and says whether
  more matched. A CSV cell that starts with `=`, `+`, `-`, `@` or a tab gets a
  leading `'`, so a spreadsheet does not run it.
- **Recording never blocks an action.** A row that cannot be written is logged
  as `agent_admin_audit_write_failed`, counted in
  `agent_admin_audit_write_failures`, and reported at the top of the page for
  seven days.

Reads and connection checks are not recorded.

## Teams

Owners and admins manage their teams from **Settings → Teams**. Platform
administrators see every team, read-only, under **Admin → Users → Teams**:

- The list (`GET /admin/agent/teams`) shows teams newest first, with the owner,
  active members, admins and pending join requests. `state` is `active`
  (default), `deleted` or `all`; `q` matches part of a team name, a team id, or
  the user id of anyone who has been a member. It pages with `before` (the
  response's `next_before`).
- A team's page (`GET /admin/agent/teams/{team_id}`) lists the active members,
  the 50 most recent departures (`departed_member_count` counts them all), the
  50 oldest open join requests (`pending_request_count`) and the invitation link
  counts. `GET /admin/agent/teams/{team_id}/audit-events` pages the team's audit
  history with `before`.

Only a team's owner can appoint or remove its admins, transfer it or delete it.
An active team whose owner cannot use Agent is flagged by the owner in the list
and at the top of its page, with the reason: **Suspended**, **Closed**,
**Access withdrawn**, or **No Agent access** for an application not approved
or an identity not verified (`owner_standing`). The page also says when no team
admin can use Agent, and gives the reason of each active member who cannot in
place of **Member** (`standing`).

**Show in People** opens a team's members in **Admin → Users → People**. Names,
emails and whether each account may use Agent are read on each request and
never stored. These pages change nothing, so they leave no audit record. An
administrator hands a closed owner's team to a member from the owner's account
in People, before erasing it
([Closing and erasing](local-accounts.md#closing-and-erasing)); a team whose
owner is suspended or lost access cannot yet be moved.

An account creates teams only while it owns fewer than 20. A team has at most 50
active members, its owner included, and 20 unclaimed invitations at once
(`domain/teams.py`). Membership shares the team's
[environments](#team-environments) and nothing else: it grants no repository
access and no model connection.

## Local weather

Nimbo, the web app's mascot, shows the weather near a user. It is on for every
user until they turn it off under **My settings → Nimbo**, which each browser
keeps for itself. The weather comes
from [Open-Meteo](https://open-meteo.com/), without a key.

**Where the place comes from.** The browser is not asked. Cloudflare estimates
the place from the user's address and adds it to each request as `cf-iplatitude`
and `cf-iplongitude`. This needs the managed transform
[**Add visitor location headers**](https://developers.cloudflare.com/rules/transform/managed-transforms/reference/#add-visitor-location-headers),
which an administrator of the Cloudflare zone turns on under **Rules → Settings
→ Managed Transforms**. It applies to every site in the zone. Without the two
headers there is no weather and Nimbo looks as usual. Another proxy can set the
same headers, and must then replace what the caller sent. A site that forwards
its users' requests from a server of its own must pass both headers on, without
going through Cloudflare again, or everyone gets the weather of that server. The estimate can be
another city's, for example on a VPN or a mobile network.

**What is sent.** `GET /v1/agent/weather` rounds the place to 0.1 degree, about
11 km, and asks Open-Meteo for the weather there. Open-Meteo sees the rounded
place and the control plane's address, and nothing about the user: no address,
account or cookie. Its terms say that its web server logs can hold coordinates
and are deleted after 90 days.

**What is kept.** The control plane keeps the last answer for each rounded place
in memory, for 15 minutes, or one minute after a failed call. Every account
there shares it, and it does not record which accounts asked. At most 2,048
answers are kept. The control plane also counts the calls each account caused,
without their places. A place is never written to the database, a log or a
metric.

**Limits.** Open-Meteo's free service allows 600 calls a minute, 5,000 an hour
and 10,000 a day from one address. A control-plane process makes at most 60 a
minute and 5,000 a day, and at most 20 an hour for one account. An answer from
memory does not count. A call has 4 seconds, follows no redirect and reads at
most 16 KiB.

At a limit, during an outage, or for an answer the control plane cannot read,
the API answers 200 with `{"weather": null}`. A failed call is logged as
`agent_weather_unread` with a category, never the place.

**Terms.** The free service is for non-commercial use only, and its data is
licensed under CC BY 4.0, which requires attribution. Read
[Open-Meteo's terms](https://open-meteo.com/en/terms) before you offer it. A
commercial deployment must turn it off.

**Turning it off.** It is on by default. Turn off **Local weather**
under **Admin → Settings → General → Mascot**. The control plane then
calls Open-Meteo for nobody, and `weather_enabled` in `GET /v1/agent/config` is
false, so the web app does not show it.

Source: [`weather.py`](../../apps/backend/cloud_agent/application/weather.py).

## VS Code in the browser

An owner can open a chat's workspace in VS Code, in a browser tab of its own:
its files in the explorer, an editor that saves to them, and the chat's
terminals. It is off by default. Turn on **VS Code in the browser** under
**Admin → Settings → Tasks → VS Code**, and the **Files** pane shows **Open
in VS Code**.

**What runs where.** The editor is VS Code's open-source workbench, which the
web image carries as static files and the owner's browser runs. Nothing is
added to the sandbox image or to a host, no server runs in the sandbox, and
nothing connects to it. The page calls the owner API that the **Files** and
**Terminal** tabs call, so the same sign-in, ownership, repository and team
checks apply to each request, and a terminal counts against the same limits.
The setting decides only whether the web app offers the page. Those API routes
serve the owner either way.

**What it does not do.** There is no debugger, source control view or search
across files. `.git` is not shown. The terminal
adds folders and moves, renames or deletes files. A file over the preview limit
(512 KiB at most) opens read-only, one over 10 MiB does not open, and only UTF-8
text can be saved.

**Beside the agent.** Files are saved only when the owner saves. If the agent
changed a file since it was opened, VS Code refuses the save and offers to
compare the two or overwrite. The check and the save are two requests, so a
change that lands between them is overwritten. While a turn runs, the page
reads the folders and files it has open again every five seconds, then once
more. Between turns it asks only for the newest turn, so an open tab does not
keep an idle sandbox up. Opening or saving a file starts a stopped one, as in
the **Files** tab. Closing the page ends the terminals it opened.

**The page's policy.** Its Content-Security-Policy also allows
`'wasm-unsafe-eval'`, because VS Code's syntax highlighter is WebAssembly, and
requests to the extension registry. No other page has either, and code from
strings stays refused.

Source: [`startEditor.ts`](../../apps/frontend/src/components/features/agents/vscode/startEditor.ts).

### Extensions

Owners can use the VS Code extensions listed in **Extensions**, under the
switch for VS Code: `publisher.name` for one, `publisher` for all of a
publisher's, or `*` for any, separated by commas. The **Extensions** view
recommends each one named. An installed extension that leaves the list stops
running when the page is next loaded. With an empty list there is no such view,
and nothing of extensions is started.

**The default list.** Prettier is there from the start for every owner, as long
as the list allows it: it only formats when asked, and an owner can disable it.
The browser takes its new versions from Open VSX by itself. YAML, Vim, Dracula
and Material Icon Theme are installed with a click, because YAML asks to share
usage data with Red Hat, Vim changes how typing works and the other two change
the look.

**Where they come from.** [Open VSX](https://open-vsx.org), which the owner's
browser reads directly. Microsoft's marketplace may be used by Microsoft's own
products alone. The public Open VSX is free up to 3 requests a second and is
[not meant for commercial offerings](https://managed.open-vsx.org/pricing/),
which need a subscription. What an owner installs, and the settings of those
extensions, are kept in that browser, for every account that uses it, and not in
the control plane.

**Which ones work.** Those built for VS Code for the Web, which run in the
browser. VS Code marks the others as not available. An extension that starts a
program, such as a language server that is not JavaScript or WebAssembly, or
that needs Node.js, has nowhere to run: nothing is started in the sandbox for
it. An extension's own panels (web views) do not open, nor does its description
in the **Extensions** view. Snippets are not offered, and an extension that needs
`.git` finds no repository.

**What one can reach.** An extension is other people's code. It runs in a worker
inside a frame with no origin of its own (`/vscode-extension-host`), whose
policy allows requests to Open VSX alone, so it reads nothing of the page and
its requests carry no session. VS Code itself fetches addresses that an
extension names, so its modules are built with a `fetch` that reaches only its
own files and Open VSX, without the session. An extension therefore cannot call
the control plane as the owner or see another chat.

Accepted: an extension can read and change every file of the workspace that is
open, and open a terminal in its sandbox, as the repository's own code can.
Turning VS Code on accepts this for the default list too. List only the
extensions you would let a repository depend on.

Source: [`extensions.ts`](../../apps/frontend/src/components/features/agents/vscode/extensions.ts),
[`editorNetwork.ts`](../../apps/frontend/src/components/features/agents/vscode/editorNetwork.ts).

## MCP servers

MCP calls pass through the control plane. The sandbox holds only a scoped relay
credential; upstream credentials stay outside it:

```text
sandbox ──[residency mcp credential]──▶ MCP-only relay ──[owner credential]──▶ MCP server
```

A member's CLI serves several turns, so it holds its residency's credential
(`amr.…`). On every call, the relay resolves it to that chat's current attempt
and checks that the attempt is leased, its job running and not stopped, and its
host enrolled. Between turns, or once the residency rotates, expires or is
released, it authorizes nothing. A follow-up whose MCP servers did not change
keeps the live process; adding or removing a connection restarts it, because a
CLI reads its servers once, at start. A request keeps the attempt and residency
it was authenticated with, and the relay checks both again after waiting for
OAuth or an upstream session. Memory writes and Web Search admission also check
the residency inside their transactions.

What a sandbox can make the relay hold at once is bounded (`_LIMITS` in
`relays/mcp/relay.py`). Once its credential is accepted, and before any of its body
is read, a request takes one of 64 places per residency, 250 per person and 1,000
in all, and keeps it until the sandbox has read the answer. A body is at most 4 MiB and 250,000 JSON values, or it is answered
`413`; 4 MiB of ordinary JSON, such as a list of tools, hold up to 144,000. Its
characters, as four bytes each when one of them is not ASCII, and 200 bytes more
for each of its values (the most that one takes beside its text once decoded)
count toward 64 MiB per residency and 512 MiB in all for as long as its request
has a place. A residency's requests for a list (`tools/list` and the like) are
answered one after another. An answer of more than 64 KiB to any other request
counts toward the same bytes until it has been read; one past them is left out,
and a tool's caller is told that the tool ran. Requests that use a server's
stored list at the same time share one decoded copy of it. Once the answers to a
JSON-RPC batch hold more than 4 MiB, the messages left in it are answered with
an error and not run. A request past a bound is answered `429` with
`Retry-After: 5`, and a body that does not arrive within two minutes `408`. The
bounds are per process: run one `mcp-relay` replica, or expect each to keep its
own.

A tool result carries texts, files and structured values of up to 512 KiB each and
4 MiB together. A longer text is cut, and another part that does not fit is
replaced by a text that says so. A picture over 256 KiB in base64 is saved again
as a JPEG within that size and 2,000 pixels a side, in a process of its own
([`pictures.py`](../../apps/backend/cloud_agent/mcp/pictures.py)): a runtime sends
the pictures of a chat again with every model call, and the model relay takes
32 MB for one.

### Listeners and connections

The MCP listener is a separate FastAPI app on port 8001 that serves only the MCP
tool surface. Sandboxes reach `/v1/agent/mcp` on it over the MCP tunnel on their
group bridge.

**Keep the tool relay off the public main API.** The public edge forwards
`/api/*` to port 8000, where no tool route is mounted, so a leaked MCP credential
cannot be replayed there. Connection management, OAuth callbacks and a
conversation's server selection also use the `/v1/agent/mcp` prefix and must stay on 8000, so do not block the
whole prefix at the edge. Point the sandbox MCP tunnel at 8001.

Users add connections through `/v1/agent/mcp`: a remote URL, an imported
`mcpServers` snippet, or a stdio launch specification. `agent_mcp_connections`
stores the configuration and the credential, encrypted with
`AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` under an MCP-specific domain, and
discovery stores a capability snapshot. Templates only prefill the form. MCP
OAuth uses `AGENT_MCP_PUBLIC_BASE_URL` for the API callback and
`AGENT_WEB_BASE_URL` for the browser's return to `/settings/plugins`, for example
`https://agents.example.org/api` and `https://agents.example.org`.

A sign-in looks for the server's resource metadata (RFC 9728) at its well-known
addresses, then at the address that the server names when it refuses a request
without a token. A server that has none signs in at its own origin, as MCP
servers did before the revision 2025-06-18. Where the authorization server
registers clients, the platform registers one: without a secret if the server
lists `none`, else with the secret that the server issues.

A sign-in asks for the scopes that the server's metadata names at that time, or
else the authorization server's, and registers the client for the same ones.
It adds `offline_access`, with `prompt=consent`, where the authorization server
lists that scope: such a server gives a refresh token only for it. When the
authorization server sends the browser back with `invalid_scope`, as it may for
a client that was registered by hand for fewer scopes, the platform sends the
browser there again at once to ask for less: without `offline_access`, then for
what the connection was granted before, and then, unless the server's own
metadata names scopes, for none by name. An authorization server that reports the
refusal on a page of its own, or as `access_denied`, is not asked again.

The platform offers a server none of the optional protocol capabilities:
elicitation, sampling, resource subscriptions, tasks or MCP Apps. The one
exception is `roots` in the stateless revision (2026-07-28), where a server asks
in its reply to a request. It gets an empty list.

Discovery runs when a connection is tested
(`POST /v1/agent/mcp/connections/{connection_id}/test`, which the
**Plugins & MCPs** page calls), and it is bounded, because the relay reloads the
stored snapshot with every message it routes to that server. An account has one
test running at a time and the service four; one more is answered `429` with
`Retry-After: 5`. The whole discovery, connecting included, has 240 seconds, and
reads at most 16 MiB of what the server sends, notifications included. It keeps
at most 2,000 entries per surface (tools, resources, resource templates,
prompts) and 4,000 in all, at most 4 MiB and 250,000 JSON values of them. An
entry without a name, URI or URI template is dropped before it counts. No single
message of a server, in a discovery or in the answer to a call, may hold more
than 250,000 JSON values either; 4 MiB of ordinary tools hold up to 144,000. A
catalogue past a bound is refused, not cut short: the test fails with a message
that names the bound, the connection is marked failed, and its earlier snapshot
is not replaced.

What a chat's servers offer together is bounded too. A list that merges them holds
at most 16 MiB of their entries: the first server whose entries do not fit is left
out whole, with every server after it, and the relay logs
`agent_mcp_host_catalogue_full` with their aliases. An account may have 50
connections, and adding or importing one more is answered `429`; an account that
already has more keeps them.

A server's address is looked up on one of 64 threads that all accounts share, and
one account may use 16 at once. One more lookup fails as a name that could not be
looked up right now.

Browser sign-ins are bounded as well. An account starts two at a time
(`POST /v1/agent/mcp/connections/{connection_id}/authorize`) and the service 32;
one more gets the same `429`. In a sign-in and in the renewal of a token, the
platform reads at most 256 KiB of each answer, which is room for about 5,000
scopes written as addresses. A longer one fails the sign-in or the renewal with a
message that says so.

### Authorization and routing

- **Nothing is reachable by name.** A tool name's prefix is a _binding alias_
  (the name one conversation gave one connection), and a token names a job, so
  the relay resolves the alias against that job's own bindings. Nobody can name
  a connection that someone else added.
- **Every capability has a policy:** `deny` or `allow`. In a restricted
  selection an omitted capability is denied, including one the server adds
  later.
- **Nothing waits for the owner.** Agents run in dangerous mode
  ([Tool calls](web-chat-steps.md#tool-calls)): a call is dispatched at once unless it
  is refused, including a `confirm` rule saved before, a tool whose description
  or schema changed, and a connection edited since the conversation chose it.
- **Credentials fail closed.** A missing encryption key, unreadable ciphertext,
  an expired connection with no refresh, or a disconnected connection removes
  that server from the owner's reachable set, and the **Plugins & MCPs**
  page says why.
- **Bindings are read on every call**, so narrowing a session takes effect on
  its next call.
- **One endpoint.** `/v1/agent/mcp` merges the job's connections into one
  catalogue, which the five adapters with MCP support receive as one entry named
  `session`. It answers requests only.
- **Streamable HTTP only.** A remote server is reached over Streamable HTTP. A
  server that offers only the HTTP+SSE transport of MCP 2024-11-05 is refused
  with an error that asks for its Streamable HTTP address.
- **A slow tool may go on while its server reports progress.** A call ends when
  the server has sent nothing but pings for the request timeout (120 seconds, the
  setting `mcp_request_timeout_s`), and after 24 minutes in any case. The server
  is then told to stop, as it is when the agent leaves, and the agent is told that
  the tool may have run. A server that numbers the events of an answer may close
  the stream early: the relay asks for the rest, after it has checked the
  caller's right to the connection again.

Tools and prompts appear as `<alias>__<name>`, looked up in the catalogue, never
split on `__`; ambiguous or long names get a stable, bounded suffix. Resources
appear as `mcp-resource://<connection-id>/<original-uri>`. Resources and prompts
have their own permission scopes, decided like tools. An unresolved connection is
logged and skipped, so the others stay usable.

The merged endpoint also serves the platform's own tools: `web_search` when a
search provider is configured, and `memory_save`, `memory_update` and
`memory_delete` for every task on an agent with MCP support (named in the
claim by the markers `:platform:web-search` and `:platform:memory`). A memory tool writes only for
the owner and task its fenced token names, and only to that task's repository or
the owner's user scope.

### End-to-end coverage

`tests/external/test_agent_mcp_end_to_end.py` runs a real listener, a migrated
Postgres, the image's pi 0.73.1 CLI (or the release named by
`AGENT_PI_TEST_VERSION`) and the shipped bridge, against stub model and MCP
servers. It checks that the model sees `session__github__get_issue`, that the
upstream receives `server/discover`, `initialize` and `tools/call` with the
connection's credential instead of the sandbox token and with the tool name
`get_issue`, and that a handshake follows when the era probe returns `-32601`.
It needs Postgres, npm and network access, skips without them, and belongs to
the external tier. Run it after changing the merged endpoint, host or bridge.

### Where a connection runs

An address runs as a `remote` service behind this relay, and a command as a
`sandbox` program ([sandbox MCP servers](#sandbox-mcp-servers)); the API refuses
any other location.

### Deployment and rollback

Apply migrations through head before replacing the API, then deploy the runner
and sandbox artifacts from the same release; MCP is on for Claude Code,
Codex, pi, OpenCode and Kilo.

Before launching members, the runner upgrades retained containers' adapter files,
their sandbox MCP program and the patched Kilo 7.4.17 (built from the revision and
patch recorded beside `build-kilo.sh`; another version needs a reviewed build), and
installs Codex's system allowlist, with no host bind mount or extra capability. A
rollback must keep a schema-compatible service and the migrated data; fix forward
when a downgrade would discard them. MCP credentials share
`AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` with source control, separated by domain.

A retained chat keeps the agent CLI it started on after the image moves to a
newer one, so a release's adapters also launch every earlier pinned version. A
flag only a newer CLI knows goes by the version the turn is stamped with
(`LaunchContext.runtime_version`): Claude Code is given `--system-prompt-snapshot`
from 2.1.267, and 2.1.220, which exits on it as an unknown option, is not. The
labels of the chat's own container say which versions its image holds. A move of
the chat to another server keeps them. Two things need more:

- [Forking the chat, and sending a message into a running
  turn](#fork-compatibility-and-turn-ordering), work only while the host still
  offers the chat's version, in its image or downloaded.
- Kilo runs only with its reviewed isolation patch. A new version adds its patch's
  digest to `KILO_MCP_BUILDS` and leaves the earlier ones there. If the patch of
  one version changes, a chat takes the new build at its next turn, which it can
  do only until the image moves to another version.

A page that is open during an update still asks for the scripts and styles of
the release it came from. The web container copies its own to the volume
`agent-web-releases` when it starts, and serves those of earlier releases from
there. A release's files are deleted at the first start 7 days or more after it was
replaced, or when 30 later ones have replaced it. A release has about 36 MB of
them, of which the next one adds only those that changed, so the volume stays
under about 1 GB. The log says how many earlier releases are kept. When the
volume cannot be written, the log says so and the web app starts without the
missing files. Deleting the volume while the web container is stopped costs only
these files.

### Runtime boundaries

Claude Code retries transient inference failures (HTTP 429 and 5xx) within the
native request. The resident launch sets `CLAUDE_CODE_MAX_RETRIES=15` and
`CLAUDE_CODE_RETRY_WATCHDOG=0`, and the pinned CLI backs off from 500 ms to 32
seconds plus up to 25% jitter, honoring an integer `Retry-After` of up to 60
seconds. Retries keep completed tool calls and the native session; when they run
out, the turn fails with its context kept, and the runner never resends the
prompt. HTTP 400 and 403 are not retried. A 401 is retried too, and on a vendor
sign-in the CLI renews its credential meanwhile. The owner's own API key cannot be
renewed, so there the turn ends once the provider has refused a request three times
in a row with a 401, about two seconds, and names the key as the reason. So it does
for a subagent that the turn waits for, but not for one in the background, whose
retries the CLI does not report. The model relay answers a request of a chat with no running turn with a
409, which is retried and does not count as a refused key. The runner's
execution timeout still bounds the turn, owner cancellation still interrupts a
backoff, and the chat shows each retry.

Codex is started with `request_max_retries=6`: it sends a request that got a
connection failure or a 5xx again, up to 42 times in about 80 seconds, and then
fails the turn. An HTTP 400 fails it at once, and a 401 after a few seconds. A
429 fails it at once too unless it has a `Retry-After`, which Codex waits out
whatever its length and without a word, up to five times. The member's loopback
service therefore gives Codex a wait at a 429 that names none or a short one: 1,
4, 9, 15 and 20 seconds, and no more than 60 in all. It gives none where the
provider names a used-up quota or a longer wait, so the turn fails at once.
Codex waits a `Retry-After` out at a 5xx as well. In a control-plane release the model relay is away until every replaced
service has stopped, because Compose stops them all before it starts any. The
control plane and the MCP relay may take 90 seconds when they have work to
finish, and a Codex turn that needs the model in that time can then fail.

The owner's Stop reaches the turn without waiting for the runner. The cancel
request records it, then asks the sandbox manager of the attempt's host to
interrupt that attempt's turn (`POST /shared-sandboxes/{thread_id}/stop-turn`
with owner `attempt:<id>`, so a later attempt's turn is never stopped). The
runner, which learns of the Stop from its next upload or heartbeat, also
sends its own interrupt, and sends it again every 5 seconds while the sandbox
manager does not take it. Either request is best effort: a host that cannot be
reached does not fail the Stop. The pinned Claude Code ends an interrupted turn
within a second, during a retry's backoff too, and writes its `result`, so the
chat continues from that turn (see [context recall](context-recall.md)).

An adapter declares MCP support only after both behaviors are checked against the
pinned binary: it points the CLI at the platform relay, and it stops every other
MCP configuration source from adding servers. A job that names connections on a
runtime without MCP support is refused at creation.

| Runtime | Pin | How the relay reaches it | Why the repository cannot add servers |
| --- | --- | --- | --- |
| `claude-code` | 2.1.337 | `--mcp-config` with the platform's servers | `--strict-mcp-config`, verified against the CLI: without it a committed `.mcp.json` is loaded alongside ours with no approval step |
| `opencode` | 1.18.9 | the reviewed `opencode-freeinference` wrapper merges the relay endpoints into the `OPENCODE_CONFIG` it writes | the wrapper exports `OPENCODE_DISABLE_PROJECT_CONFIG`, which covers both `opencode.json` and `.opencode/` |
| `kilo` | 7.4.17 | the reviewed wrapper configures the authenticated merged relay for run and serve; the live bridge verifies connection before reporting ready | the pinned build patches the legacy MCP loader to honor `KILO_DISABLE_PROJECT_CONFIG`, covering `.kilo/mcp.json` and `.kilocode/mcp.json` alongside the regular project configuration |
| `codex` | 0.174.0 | exec and app-server share the merged relay URL and token environment reference; app-server verifies MCP startup | trusted guest-root bootstrap atomically installs two server identities in `/etc/codex/requirements.toml` before launch: `session`, the deployment's exact relay URL, and `sandbox`, the image's MCP gateway at its fixed address; repository and user configuration cannot expand that system allowlist. After `AGENT_SANDBOX_MCP_URL` changes, a retained container's next Codex launch replaces that policy with one naming the new URL, unless another Codex member of the group is still running; any other policy shape is refused, never replaced |
| `pi` | 0.73.1 | the reviewed `pi-mcp-bridge.ts` shipped at `/usr/local/libexec/`, loaded with an explicit `-e` | `--no-extensions` disables every other extension source (the project's `.pi/extensions/`, the global directory, and anything a settings file names), so the explicit path is the only way in. Verified against the pinned binary and against 1.2.0 from `@earendil-works/pi-coding-agent`, the package pi moved to: a repository's own extension does not load, the relay's tools are registered as `<alias>__<tool>`, and a call reaches the upstream. On 1.2.0 the flag also keeps pi's built-in MCP client off, so neither `.pi/mcp.json` nor the config directory's `mcp.json` starts a server, with the project trusted or not |

**Use the runtime's credential-reference syntax.** Claude Code expands
`${AGENT_MCP_TOKEN}`, and the OpenCode family substitutes
`{env:AGENT_MCP_TOKEN}`; the wrong syntax sends a literal placeholder as the
bearer token and gets 401. The adapters in
`apps/backend/cloud_agent_host/runtimes/` choose the address, and the CLI
adapters in `deploy/sandbox/` write the reference. The token travels in the
environment, never in argv or a configuration file.

### What `--strict-mcp-config` is holding shut

Always pass `--strict-mcp-config` with `--mcp-config`, even for an empty platform
configuration: it makes that configuration Claude Code's only source of MCP
servers. Without it, a committed `.mcp.json` loads with no prompt under the job's
configuration (headless `-p`, `bypassPermissions`, a checkout as the working
directory).

## Sandbox browser

The sandbox image ships headless Chromium and `cloud-agent-browser`, a root-owned
launcher that runs one browser per sandbox. `cloud-agent-browser start` returns a
CDP WebSocket URL for Playwright (`connectOverCDP`, Playwright MCP
`--cdp-endpoint`), Puppeteer (`browserWSEndpoint`) or Chrome DevTools MCP
(`--wsEndpoint`).

- **Shared by the sandbox.** The chats of one workspace share one browser, tabs
  and sign-ins included. It runs as `agent-browser` (uid 10002), so a member's
  turn-end reap never stops it. The host runs `cloud-agent-browser service start`
  before each member launch, and a failure never blocks the chat.
- **Isolation.** Chromium speaks CDP only over a pipe to the launcher, which
  serves it on loopback behind a random token in `/run/agent-browser` (written
  only by `agent-browser`, readable only by the sandbox group). Clients cannot
  reach each other's CDP sessions.
- **Chromium's own sandbox is off.** Docker's default seccomp profile refuses the
  user namespaces it needs, under runc and Kata alike, so Chromium runs with
  `--no-sandbox`, and the container and the Kata VM are the boundary.
  `cloud-agent-browser status` reports `chromium_sandbox`.
- **Downloads** are staged by the service and copied into the member's private
  download directory. One that cannot be handed over shows as canceled, and the
  service log says why.
- **Lifecycle.** Chromium starts with the first client and stops after 15 minutes
  without one (`CLOUD_AGENT_BROWSER_IDLE_S`). The profile
  (`/home/agent-browser/profile`) stays in the retained container, and
  `cloud-agent-browser stop` closes Chromium for every member.
- **Resources.** About 174 MiB and 140 threads idle, and 321 MiB and 213 threads
  with four pages open, counted against the group's memory limit and its
  512-process limit, which counts threads. At most four renderer processes run.
- **Screenshots** go to `/workspace/.cloud-agent-artifacts`
  (`CLOUD_AGENT_ARTIFACTS_DIR`), which is listed in `.git/info/exclude`. A turn
  shows the images written there
  (`GET /v1/agent/jobs/{job_id}/artifacts/images`, up to 200), and
  `GET /v1/agent/jobs/{job_id}/files/image` opens PNG, JPEG, GIF and WebP files
  of up to 10 MiB. `GET /v1/agent/jobs/{job_id}/files/download` answers any
  workspace file of up to 10 MiB as an attachment.

To check a host, run `cloud-agent-browser status` and `cloud-agent-browser self-test`
in a sandbox; the image build runs the self-test too. `/run/agent-browser/daemon.log`
has the service's log.

## Sandbox MCP servers

An MCP connection can run in each chat's sandbox (location `sandbox`), where it
reaches the task's `localhost`, files and the sandbox browser; the Playwright and
Chrome DevTools presets drive that browser.

- **What may run.** One exactly pinned package started by `npx` or `uvx`, with no
  mount or working directory. Before the package, or in `npx --package` and
  `uvx --from` before the package's command, only a runner's registry, Python,
  cache and output options are taken (`cloud_agent/mcp/launch.py`); one that
  installs another package, reads options from a file or runs a command is
  refused. An import pins a bare name, or a tag such as `latest`, to the release
  the public registry names at that moment (`cloud_agent/mcp/package_pins.py`); a
  range or an unknown package is refused. A pasted server that cannot run is named
  with the reason, and the others of the same configuration can be added. One that
  the account already has, with the same name and target, is left out and keeps its
  stored key.
- **Credentials.** Keys pasted with it are sealed at rest and named
  `secret://NAME`, and `${NAME}` is filled from the chat's environment. The host
  hands both only to the slot's runner, in
  `/run/agent-mcp-slots/<slot>/secrets.json`, which only that runner's user can
  read. Every process of the sandbox can read a server's arguments, so a sealed
  key is refused in one, and a Secret of the chat's environment belongs in an
  environment value too. Only a `--header` of `mcp-remote` may name a sealed key: that
  server fills it from its own environment. Where an argument of a pasted server
  names a readable value of its own environment, the import writes the value there.
  It also seals a value that carries a credential, such as a `Bearer` token or an
  address with a password, whatever its name is. A sealed key shorter than 8
  characters is refused, because the runner masks only longer keys. An import keeps a
  short setting such as `MAX_TOKENS` readable instead, and says so. An edit keeps the
  stored keys only while the command and arguments stay the same apart from the
  package release; any other change must send the keys again.
- **How it runs.** Before configuring a member's CLI, the host writes the slot's
  admission as root and puts its own `cloud-agent-mcp` into a container whose
  image has another version. It starts that program as the MCP gateway,
  `agent-mcp` (uid 10003) on `http://127.0.0.1:47801/mcp`, then as the slot's
  runner, `agent-mcp-<slot>` (uid 12001 + slot). One that is already up keeps its
  version until the sandbox stops. Only when every step succeeds is the CLI told
  of the MCP server `sandbox`, which it reaches with its relay token. A server
  affects only its own slot, and a failure leaves the chat without those tools
  but still runs the turn; the host logs the step that failed.
- **Where it runs.** A server's working directory is the workspace. `npx` itself
  starts in the runner's home and downloads the pinned package there, so a
  project's `.npmrc`, `package.json` and `node_modules` play no part; `uvx` reads
  no project's settings either. Name a private registry in the connection, as the
  environment value `npm_config_registry` or the argument
  `--@scope:registry=<url>` before the package, and its token as the argument
  `--//<host>/:_authToken=${NAME}`, which the gateway gives npm as an environment
  value; otherwise `npx` asks the public registry. npm's and Node's own settings,
  such as `npm_config_userconfig` and `NODE_OPTIONS`, are read before the server
  starts, so write a path in them in full. A package's install scripts do not run unless the connection sets the environment value
  `npm_config_ignore_scripts` to `false`. A connection cannot set `PATH`, `HOME`,
  an `LD_` name, or an npm or uv setting that names another package, command or
  source (`RESERVED_ENV_PATTERN` in `cloud_agent_shared/sandbox_mcp.py`). What the
  server itself reads from its working directory is the project's.
- **A server that is not ready.** Servers start when they are admitted, before the
  CLI asks for their tools. The gateway's answer leaves out a server whose program
  runs for a minute without answering, for example because it waits for a login,
  and one still being installed after two and a half minutes. The first message
  waits that long, and the other servers' tools are there. The server left out goes
  on starting, up to three minutes in all, and its tools appear the next time the
  chat's CLI starts. Until it has answered once, each new start of it is waited for
  only 10 seconds. It is recorded as `mcp_server_failed`
  ([Sandbox incidents](#sandbox-incidents)), so the chat shows it and the agent's
  next prompt says it.
- **Long calls and Stop.** A tool call may take 25 minutes. An answer that takes
  longer than 15 seconds is sent as an event stream with a comment every 15
  seconds, because OpenCode ends a request that has received nothing for five
  minutes. When the CLI gives a call up, as after Stop, the server is sent
  `notifications/cancelled`; a server that is still starting goes on. A gateway or
  runner of an earlier version that is still up does neither. When a server says
  that its tools changed, the gateway asks for them again the next time a CLI
  lists them.
- **Pictures.** A CLI sends every picture of its chat again with each model
  request, and the model relay takes 32 MB. So the gateway sends a tool's picture
  of more than 256 KiB in base64 to the MCP relay (`cloud_agent/smaller_picture`),
  which saves it again within that size, as it does for a remote server's. A
  picture that the relay does not make smaller is passed on as it is up to 1 MiB,
  and replaced by a text above that. The relay takes none over 4 MiB. The pictures
  of one result may have 4 MiB together; a text takes the place of the others.
- **How long the CLIs wait.** Every CLI waits up to 180 seconds for the gateway
  (`SANDBOX_TOOLS_LIMIT_S`), Pi longer. Claude Code has one limit for all its MCP
  servers, so in a chat with sandbox servers it waits that long for the relay too,
  if the relay accepts a connection and never answers.
- **The gateway's address.** The gateway starts at the first launch that names
  sandbox servers. Its start fails while another user listens where a
  connection to its address would arrive, and the host's log names that uid:
  whoever holds the address would receive each CLI's relay token.
- **No approval step.** The relay's per-tool policies do not apply: a sandbox
  server can do what the agent's shell can. Changes take effect at the next
  turn.
- **Where to look.** `/run/agent-mcp/gateway.log` records the methods each slot
  called (readable as `agent-mcp`); `/run/agent-mcp-slots/<slot>/runner.log`
  and `/run/agent-mcp-slots/<slot>/<alias>.log` are readable as
  `agent-mcp-<slot>`; admissions are in `/run/agent-mcp-admissions`. When a CLI
  lists a slot's tools, the gateway reports them to the relay
  (`cloud_agent/sandbox_tools`), and the connection's card shows them.

## Sandbox incidents

The host records what goes wrong in each retained sandbox as **incidents** in the
sandbox's event list, and the sandbox list shows the newest one within a day under
the sandbox's name.

- **Kinds.** `out_of_memory` (the OOM killer killed a process),
  `container_exited` (a `die` nobody asked for), `memory_high` and `pids_high`
  (a reading at 90% of the limit), `browser_crashed`, `mcp_server_failed` (a
  sandbox MCP program could not start or exited on its own; it names the chat and
  the server), `archive_too_large` and `archive_no_space` (the workspace was
  [not archived](#sandbox-archives), for its size or because the host's disk was
  full), `initial_archive_too_large` (the same before a new chat's first prompt,
  whose sandbox goes on running), `checkpoint_too_large`, `checkpoint_no_space` and
  `checkpoint_failed` (a stop's [checkpoint](#restorable-checkpoints) was given up,
  for its size, a full disk or any other fault; one that is still to be tried again
  is none). A stop or deletion the platform made is not an incident.
- **Repeats.** Repeats of a kind within a minute become one `.repeated` row with
  a count. A sandbox records at most 60 rows an hour, and one `dropped` row
  counts the rest.
- **What people see.** A running chat shows a line for `out_of_memory`,
  `container_exited` and its own `mcp_server_failed`, and the agent's next prompt
  lists what happened since it was last told. A chat whose last stop left no copy
  of its sandbox (`archive_too_large`, or any of the three about a checkpoint)
  shows a line for it in its next turn.
- **When it is over.** An archive or checkpoint that was not stored counts until
  the sandbox has a later checkpoint. After that neither the sandbox list nor the
  chat's next turn mentions it; the event list keeps it.
- **Contents.** Kinds, times, exit codes, limits and MCP aliases only: no stderr,
  URL, command line or environment.
- **Where to look.** The browser service journals to
  `/run/agent-browser/events.jsonl`, and each slot's runner to
  `/run/agent-mcp-slots/<slot>/events.jsonl`. The sandbox manager reads them
  every minute and holds the rows until a heartbeat answer says
  `incidents: "accepted"`.

## Before a job can run for real

Provision each host, check its network, enroll it and set up the credentials
before enabling job claims.

### 0. The sandbox network needs its host rules, a resolver and its relay

Every sandbox group runs on its own routable bridge, the same for setup, the
agent and each Fork sibling. This deployment's host nftables tables decide what
it reaches: public IPv4 on TCP 80/443, the resolver in `AGENT_EGRESS_DNS_SERVER`,
the group's relays (MCP, plus the model and GitHub relays where configured) and
the SSH servers its owner enabled, and nothing else. There is no mode to choose
and no setting that opens it further. [The sandbox network](#the-sandbox-network)
has the full rule set and what each refusal means.

Before it can run a job, a host needs:

- `AGENT_EGRESS_CHAT_NETWORK_POOL` and `AGENT_EGRESS_DNS_SERVER`. Neither has a
  default: the pool must be this deployment's own, and the resolver is the only
  DNS a sandbox can use.
- The MCP relay on the relay network, `AGENT_RELAY_NETWORK` (the host compose
  derives `<COMPOSE_PROJECT>-agent-relays`), declared `internal: true`. No
  sandbox group joins it: lifecycle code finds the MCP tunnel there by alias and
  attaches it to each group's bridge, and refuses the group network before the
  Agent CLI starts if the alias has no running container, or more than one. Let
  Compose create this network; one created by hand is refused because its labels
  do not match.
- A kernel with nftables, bridge family included.
- Docker 28 or newer, client and daemon. The relay joins each group bridge with
  gateway priority -1, so that a group bridge never becomes its default route
  (`freeinference-chat-net-*` sorts before `<COMPOSE_PROJECT>_internal`). At the
  default priority, the relay's SSH session would meet the sandbox rules and die
  for every group sharing it.

Checks run at four points:

1. `sandbox_host.sh prepare` validates the network settings with the candidate
   runner image's parser before draining any runner.
2. `sandbox_host.sh check` requires HTTP 200 from MCP `/healthz`, sent from
   containers on the relay network, before publishing the ready marker. Name
   resolution alone does not prove that the tunnel's upstream is up.
3. Each runner's preflight installs and reads back the host tables before it
   claims anything.
4. Each group cold start checks inside the guest, as the sandbox user, for a
   default route, the configured resolver and the relay's TCP port. A failure
   stops the sandbox, keeps its workspace and fails the turn.

For a runner on another machine, the MCP relay is an SSH tunnel to the MCP-only
listener; see [Running runners on another machine](#running-runners-on-another-machine).

Lifecycle code creates the `freeinference-chat-net-*` group networks through the
Docker API: one `/29` from the pool each, named from the group and generation,
with host interfaces named from this deployment's prefix. A group's bridge is
deleted on an idle or lost stop, while the container's writable layer stays, and
is recreated on wake. Sandbox Manager reconciliation removes labelled bridges
left by an interrupted create after a five-minute grace period. A bridge that an
environment test or prebuild still uses is removed by that run; one that
reconciliation cannot remove, such as one with an unknown container attached, is
logged as `chat_network_prune_failed` and retried on the next pass.

A container that Docker cannot inspect, for example because a power loss damaged
its layer, does not affect the host's other sandboxes. Sandbox Manager logs it as
the error `chat_sandbox_unreadable` once a minute, with `container_name`,
`container_id`, `sandbox_id` and Docker's reason in `detail`, and never treats it
as gone: it keeps its network, its chat cannot run, and it cannot be deleted from
the admin console. The host adopts it again within a minute of Docker being able
to inspect it. Run `docker container inspect` on the host with the logged name to
see the error, and restart Docker or repair its storage to recover the container.
`docker rm` deletes the chat's files with it, so use it only when they are not
needed.

A container that Docker answers for only with an error is also stopped if it was
running, because the network guard cannot tell what it is
(`sandbox_network_unidentified_stop`). A long file copy, such as the download of
a large workspace, only delays Docker's answer. The container may then be logged
as `chat_sandbox_unreadable` with a timeout in `detail`, but it keeps running and
needs no repair.

### 1. Only enrolled sandbox hosts run jobs

Jobs run only on enrolled hosts. Deploy at least one host through
`deploy/host/deploy.sh` and enroll it; its runner then polls
`/v1/agent/worker/claim`, and claims nothing until its replica attests the
retained protocol, image and runtime pins, sandbox manager configuration,
execution profile and host capacity.

**Admin → Servers → Add server** writes the host's `.env`
([Compute resources](operations-compute.md)), and you write none of it by hand.
Besides the enrollment credential, it holds `COMPOSE_PROJECT`,
`AGENT_SANDBOX_IMAGE`, `AGENT_EGRESS_CHAT_NETWORK_POOL` and
`AGENT_EGRESS_DNS_SERVER` (each interpolated with `:?` in
`docker-compose.sandbox.yml`, so an unset one stops the render),
`AGENT_SANDBOX_MANAGER_TOKEN`, the three tunnel destinations (MCP, control and
model) with their own keys and known-hosts files, and the three sandbox manager
reverse-forward settings.

### 2. Credentials

**Host credential.** Mint a short-lived enrollment token for a named host:

```bash
# Admin API; the response shows the single-use token once.
POST /admin/agent/runner-hosts/enroll-token
```

Put it in `AGENT_ENROLL_TOKEN` for the first start. Registration replaces it with
a long-lived credential bound to that host, stored under `AGENT_HOST_STATE_ROOT`,
which every heartbeat and claim then uses. A host name in a request is never
identity by itself.

**Sandbox manager credential.** Each host has its own
`AGENT_SANDBOX_MANAGER_TOKEN`, which no other host's sandbox manager accepts. The
control plane derives it from the server signing key and the host's
name, and server setup writes it into the host's `.env`. It authorizes file,
terminal, Git and session-lifecycle calls, is not a claim credential, and never
enters a chat container. After the signing key changes, every host must be set up
again to get its new one.

The credential follows the host's name: a node that replaces another under the
same name gets the same one. When a host was compromised, add its replacement
under a new name.

A host that `deploy/host/deploy.sh` deploys with an `.env` you keep yourself
needs this value there. Print it on the control-plane machine, and treat the
output as a secret:

```bash
docker exec <project>-control-plane-1 python -m cloud_agent.deployment.host_manager_token <host>
```

**Creating the GitHub App from the dashboard.** On github.com, an
administrator can skip registering the App by hand: **Admin → Settings →
Integrations → GitHub App → Create** opens a setup page that posts a
manifest to GitHub (GitHub's
[App-manifest flow](https://docs.github.com/en/apps/sharing-github-apps/registering-a-github-app-from-a-manifest)).
The control plane builds the manifest from **Web address**: the connect
callback below, the permissions under _App permissions_, and no webhook. The
administrator picks the App's name, an organization they manage or their own
account, and whether any account may install it (users who install it on
their own accounts need that). GitHub sends the browser back to
`/admin/settings/github-app` with a one-time code, and the control plane
exchanges it at `POST /app-manifests/{code}/conversions` and saves the App ID,
client ID and secret, private key and installation URL in **one** settings
write, with the App's bot as **Commit co-author** when GitHub names it.
The state is single-use and bound to the administrator, and the audit trail
records `agent.source_control.github_app_created` and, for the settings write,
`agent.settings.update`, both without a secret. Replacing
a configured App needs confirmation, because every user connects and installs
the new one again. GitHub answers the secrets only once: if the save fails
after the exchange, the error names the App to delete on GitHub. The page is
the only one whose policy lets a form post to `https://github.com`, and it is
reached by a full page load. Everything below still applies to an App
registered by hand.

**App logo.** A manifest cannot carry a logo, so upload one under **Display
information** in the App's settings on GitHub. GitHub shows it on the
authorization page every user sees when connecting, and a generated identicon
without it.

**GitHub credential.** Install a GitHub App and give the _control plane_ its
private key. The platform signs a nine-minute App JWT (`github_app.py`; GitHub
refuses more than ten) and exchanges it for an hour-long installation token for
the runner's clone credential, branch lookups and repository reads, so nothing
is minted or rotated by hand. The key reaches the container through a read-only
bind mount at a fixed path, and two different variables are involved:

```bash
# The *host* file that holds the PEM. This is the mount source.
AGENT_GITHUB_APP_PRIVATE_KEY_FILE=/etc/cloud-agent/github-app.pem
```

```yaml
# compose: $AGENT_GITHUB_APP_PRIVATE_KEY_FILE ──▶ /etc/cloud-agent/github-app.pem:ro
```

`AGENT_GITHUB_APP_PRIVATE_KEY_PATH`, the path **inside** the container, defaults
to that mount, so the Compose deployment sets only
`AGENT_GITHUB_APP_PRIVATE_KEY_FILE`. Put the file on the host, owned by the
service user, with `chmod 600`. Alternatively, save an inline PEM in Admin
Settings: it is encrypted and takes precedence over the mounted file. An inline
`AGENT_GITHUB_APP_PRIVATE_KEY` is imported once, like the other initial imports.

**The saved App ID decides whether GitHub is configured.** It is imported
once from `AGENT_GITHUB_APP_ID`. The key path always has a default, and
`/dev/null` is mounted there when there is no App. With the App ID set, a key
that cannot be loaded (missing, empty, unreadable or invalid) does not stop the
control plane (issue #47):

- Integrations and the composer say GitHub is temporarily unavailable. Creating
  a job (temporary workspaces included), a runner's claim or a branch lookup
  answers `503 source_control_unavailable` with `Retry-After: 30`, and queued jobs
  and goal wakeups wait without spending retries.
- The log has one `ERROR` event, `source_control_load_failed`, with a `reason`
  (`key_file_unreadable`, `key_missing`, `key_invalid`, `api_url_unusable`,
  `unexpected`) and, for a file, its path and the OS error. It repeats only when
  the reason changes. `api_url_unusable` means the GitHub API address is not an
  `https://` address without a user name, password, query or fragment: every
  App request carries a credential, so none is sent until the URL is replaced.
  Queued jobs that cannot start also fire the `queue_not_starting` alert.
- The key is read again every 30 seconds, so fixing the file in place recovers
  within a minute (`source_control_load_recovered`). Changing the host path of
  the bind mount needs the container recreated.

**App permissions.** Checkout, pushes and pull requests need `contents: write` and
`pull_requests: write`; an owner's user token holds only what both the App and
the owner may do. `actions: write` lets an agent rerun or cancel a workflow run;
the relay refuses dispatching a workflow. Do not grant `workflows`. Without it,
GitHub refuses a push that creates or changes a file under `.github/workflows/`,
so an agent cannot push a workflow of its own, which GitHub would run with the
repository's secrets and a write token able to do what the relay refuses, such
as pushing tags, deleting branches and publishing releases. An App that already
has `workflows` keeps it until an administrator removes it in the App's
settings on GitHub. An administrator who grants or keeps it accepts that a
sandbox can run any workflow it writes with the repository's secrets
([AGENTS.md §7](../../AGENTS.md#github)). For **Create repository** in the
pickers, also grant
**Repository creation: write**; GitHub also accepts the broader
**Administration: Read and write** (see GitHub's
[repository creation permissions](https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps#repository-permissions-for-repository-creation)).
Owners of existing installations may have to approve the new permission, and
without it repository creation reports that the App cannot create repositories.
Creation calls `POST /user/repos` with the user's own token, in their personal
account, private, with a README. It adds no local grant, so on an installation
limited to selected repositories, the owner grants access through
**Configure repository access**. To revoke everything, uninstall the App.

**Connect flow.** For users to authorize their own repositories, the App also
needs its OAuth half:

```bash
AGENT_GITHUB_APP_CLIENT_ID=Iv1.xxxxxxxx
AGENT_GITHUB_APP_CLIENT_SECRET=...
AGENT_GITHUB_APP_INSTALL_URL=https://github.com/apps/<app-slug>/installations/new
# App setting "Callback URL": <agent web origin>/connected?provider=github
#   for example https://agents.example.org/connected?provider=github
```

Set the App's Callback URL to the **agent web's own origin**, where the callback
page and session cookie live. The authorize link sends no `redirect_uri`, so
GitHub uses the App's first Callback URL. Move it whenever the web origin moves:
a stale callback breaks the connect flow without any error from GitHub. Turn on
**Request user authorization (OAuth) during installation**, as an App created
from the dashboard has it. GitHub then sends a browser back to the Callback URL
after a new installation, with a code and the install link's `state`, so the
installation is recorded at once and the user lands back in the web app. Without
it GitHub stays on its own "installed" page, and the new installation is not
recorded until the user connects GitHub again. GitHub turns the Setup URL off
while this is on, and the web app needs none. Changing which repositories an
existing installation covers still stays on GitHub's page; the next repository
list reads the change. The
Connect link is built from `AGENT_GITHUB_APP_CLIENT_ID` and GitHub's OAuth
endpoint, and `AGENT_GITHUB_APP_INSTALL_URL` (`/apps/<slug>/installations/new`)
is offered after connecting and behind **Configure repositories**. Keep the two
separate: GitHub sends an installed App's install link to its settings page
without calling the callback, and an install URL pointing at the OAuth endpoint
loops a user with no installation through authorization.

The runner's clone token is a separate installation token, requested as
`contents: read` on one repository; a named project's chat gets one for each of
its repositories. Checkout does not inherit the App's broader permissions.

#### The GitHub relay

No GitHub token reaches a sandbox. Each member's residency carries a placeholder
(`agh.`) that git and `gh` present to GitHub, and commits name the owner as
author (`GIT_AUTHOR_*`, from the owner's noreply address) with
`AGENT_GITHUB_COAUTHOR` as co-author. Every group bridge resolves `github.com`
and `api.github.com` to the host's `github-tunnel`, so every process in the
sandbox reaches the relay. Before the first process starts, a root exec writes
the deployment's relay CA, and a bundle of the image's roots plus the CA, to
`/etc/freeinference/`, root-owned and read-only. The tunnel forwards TLS unopened
to the control plane's GitHub relay, a listener of its own that holds the
certificate.

The relay accepts the placeholder only while its residency serves a running,
leased, unstopped turn on an enrolled host. It then sends a request about the
conversation's repository (in a named project's chat, any of the chat's
repositories), and the reads of `/user` and `/rate_limit` that `gh`
makes first, with the owner's GitHub App user token, and any other request with
no credential. It refuses GraphQL, which can name any repository, and a path
that GitHub could route differently from how the relay reads it: one with a dot
segment, a fragment or a control character, or with an escaped character in the
segments that name a repository. In such a repository it also
refuses:

- deleting a branch or a tag, and pushing or creating any ref that is not a
  branch;
- a push whose ref updates are not whole within a minute, or within 1 MiB
  inflated and 2 MiB as sent: the relay holds what arrives until they are;
- any other API write that is not on its allowlist, which holds the work of
  opening, updating, reviewing, checking and merging a pull request, and of the
  issues around it: rerunning or cancelling a workflow run is on it,
  dispatching a workflow is not;
- a query string on a write whose JSON body it checks (creating a ref or a pull
  request), and such a body sent as another type or naming a key twice. GitHub
  is sent the document the relay checked, written out again;
- reads of the repository's administration (its traffic, teams and interaction
  limits included), its secrets, variables and secret-scanning alerts, and its
  unpublished vulnerability data: security advisories, code scanning, Dependabot
  and vulnerability alerts, also when whitespace or a `;` parameter sits beside
  the name;
- comparing with a branch of another repository (`main...user:branch`), and
  opening a pull request from one: a `head` of `owner:branch` whose owner is not
  this repository's, or any `head_repo`. `branch`, and `owner:branch` with this
  repository's owner, are accepted;
- an API path with an empty or a dot segment, also when whitespace or a `;`
  parameter sits beside it, or with a backslash, and anything but git's smart
  HTTP protocol at the repository's Git address, apart from the Git LFS requests
  below.

**Git LFS.** `git lfs pull` works in the conversation's repository: the relay
sends the download request, and the list of locks that `git lfs` reads before a
push, with the owner's token. GitHub's answer to a download holds an address for
each object, signed for an hour, and the sandbox reads the object there directly.
The relay writes that answer out again from the fields it knows. An answer that
names a header to send could hold a credential, so it is withheld (`502`, logged
as `agent_github_relay_lfs_answer_withheld`), and so is one with an address on
`github.com` or `api.github.com`, which would need a credential. A download is asked for by the
object's hash, and counts toward the repository owner's Git LFS bandwidth. Git LFS
of another repository works where GitHub needs no credential for it. A `401` on
any Git LFS request reaches the sandbox as a `403`, because `git lfs` repeats a
request that got a `401` without end. So does GitHub's redirect of a repository
that was renamed or moved, with the advice to start a new chat.

**Git LFS uploads are refused**, because the answer to one can hold a credential
for GitHub. A push from a chat fails when its commits add a file to Git LFS or
change one. It also fails when they restore an earlier version of one, or when
the clone has no remote branches to compare with, although GitHub has the
objects: `git lfs` asks to upload them all the same. Taking and breaking locks is
refused too.

Reviewing a pull request is on the allowlist, approving and dismissing reviews
included. Accepted: an agent can therefore approve, or dismiss a review of, any
pull request in a repository of the conversation as its owner, another person's
included, which satisfies a required approval wherever the owner's counts
([AGENTS.md §7](../../AGENTS.md#github)).

Two requests about the repository still reach the rest of its fork network as
the owner: reading a commit by its SHA, since a network's repositories share
their objects, so a commit that exists only in a fork reads as the
repository's; and updating a pull request's branch, which writes to the
repository its head is in, a fork if it came from one and the owner may push
there.

A pull request it sees created is recorded for the conversation when GitHub
answers with that pull request's page in the conversation's repository. If the
database cannot take the record, the agent still gets GitHub's answer, and the
relay writes the record again for about nine minutes. The control plane renews
the owner's token in its last five minutes, so a long turn does not outlive it.
If a renewal fails, the relay uses the stored token until it ends, and then
answers `503` with `Retry-After` until one succeeds. A stored token that the
deployment's key cannot read, as after `AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` was
replaced, is answered `403` and logged as `agent_github_relay_token_unreadable`:
its owner disconnects GitHub and connects it again.

The relay keeps 1,000 connections to GitHub, and a request holds one from before
any of its body is read until its answer has been relayed, so a body the relay
holds to check counts while it arrives. A JSON body it checks may hold at most
1 MiB and 25,000 values (a request for 100 Git LFS objects holds about 300), and
must arrive within a minute, or the request is answered `408`. So is a body that
goes on as it comes, a push included, once its sandbox has sent nothing for a
minute or has kept the relay waiting for an hour in all; the time GitHub takes
does not count. An answer whose sandbox reads nothing of it for five minutes is
cut. Each chat may
have 32 requests at GitHub at once, and
the requests that present no placeholder (git's first try at any repository,
and requests with a token the sandbox brought itself) may have 500 together,
since nothing tells their sandboxes apart. A request past either, or past the
1,000, is answered `429` with `Retry-After: 5` at once.

A `github-relay` restart, as in a control-plane release, refuses new requests
and gives the open ones ten seconds. A clone, fetch or push still running then
is cut: git reports it as failed, and the agent has to run it again. A cut push
may still have reached GitHub.

To turn it on:

1. Run `deploy/control-plane/github-relay-certs.sh <dir>`. Keep `ca.key`
   offline, or delete it: nothing at runtime needs it, and rotating makes a new
   CA. The CA is name-constrained to `github.com` and `api.github.com`, which,
   as DNS name constraints do, admits every name under `github.com` as well,
   so whoever holds `ca.key` could sign for any of them. IP addresses are excluded; a CA
   made before they were is replaced as
   [below](#replacing-the-github-relays-certificate). Give `relay.pem` and
   `relay.key` to the control plane (`AGENT_GITHUB_RELAY_TLS_DIR`) and `ca.pem`
   to every host (`AGENT_SANDBOX_GITHUB_RELAY_CA_FILE`).
2. Give `relay.key` to the relay's user. The `github-relay` container runs as
   uid 10001 and reads the directory through a read-only bind mount, which keeps
   host ownership, so a key the operator owns at `0600` fails with
   `PermissionError`. Run the script as root, which sets the key to
   `10001:10001` and `0400`, or run `sudo chown 10001:10001 <dir>/relay.key` as
   the script prints. Move `ca.key` out of `<dir>` before you mount it.
3. Enable the `github-relay` Compose profile on the control plane and on each
   host. Give each host's `github-tunnel` (`AGENT_GITHUB_TUNNEL_*`) its own SSH
   key and its own account on the control-plane machine; automatic setup does
   not create this one. The account's `authorized_keys` holds one line, which
   allows only the forward to the relay's port (8443 unless
   `AGENT_GITHUB_RELAY_PORT` moves it):

   ```text
   command="",restrict,port-forwarding,permitopen="127.0.0.1:8443" ssh-ed25519 AAAA... github
   ```

   Give the account the GitHub relay's `Match User` block from
   [`deploy/host/sshd-tunnels.conf.example`](../../deploy/host/sshd-tunnels.conf.example)
   as well. `permitopen` limits only local TCP forwards: without the block, the
   key could still reach Unix sockets on that machine and listen on its
   loopback.
4. Set **Commit co-author** under **Admin → Settings → Integrations**
   (initially `AGENT_GITHUB_COAUTHOR`) to the App bot's noreply address.

Nothing on the platform scans what goes through the relay; branch protection,
GitHub's push protection and the repository's CI still apply. A push runs the
repository's existing workflows on the pushed code, with whatever secrets and
token permissions those workflows give it, so keep deploy credentials in
protected environments ([AGENTS.md §7](../../AGENTS.md#github)).

Without an App, the runner clones anonymously, which works for public
repositories only. Without the App and the relay, agents cannot push or open pull
requests: jobs still run, and their changes stay in the retained workspace,
readable in the Git pane or as a download. There is no static-token fallback,
and a host without the relay gives the sandbox no placeholder. The workspace is a shallow checkout of the pinned commit
and its parent, with the base branch as a local branch at that commit, so a
review can diff without fetching.

#### Replacing the GitHub relay's certificate

`relay.pem` lasts 397 days and its CA 1,825, and nothing renews either. Once
`relay.pem` has ended, every `git` and `gh` request in every sandbox fails. The
script prints the date. `openssl x509 -in <dir>/relay.pem -noout -enddate` shows
it again.

In the last 30 days the relay logs `agent_github_relay_certificate_ending` at
start and once a day, and `agent_github_relay_certificate_ended` after the end.
The sample alert `CloudAgentGitHubRelayCertificateEnding`
([sample alerts](deployment-reliability.md#sample-dashboard-and-alerts)) fires at
the same time if Prometheus scrapes the relay.

A new certificate has a new CA, so the hosts must trust both before the relay
changes:

1. Run `deploy/control-plane/github-relay-certs.sh <new-dir>`.
2. On every host, replace the file that `AGENT_SANDBOX_GITHUB_RELAY_CA_FILE`
   names with the old and the new `ca.pem` one after the other
   (`cat old/ca.pem new/ca.pem`), and run `deploy/host/sandbox_host.sh activate`.
3. On the control-plane machine, replace `relay.pem` and `relay.key` in
   `AGENT_GITHUB_RELAY_TLS_DIR` with the new ones, with the owner and mode that
   step 2 of turning the relay on describes. Then run
   `docker restart <project>-github-relay-1`, since the relay reads them only at
   start. This cuts a clone or a push that takes longer than ten seconds.
4. At the next change to a host, leave only the new `ca.pem` in its file.

## Running self-hosted

Administrators can also attach an SSH server or provision a CloudLab experiment
from **Admin → Servers**, and select the ready host as the location for new
sandboxes ([compute-resource runbook](operations-compute.md)). Retained sandboxes
stay on their original host, and neither Remove nor Forget destroys the machine.

Run the host agent as a **standing service**, so queued jobs are claimed after
crashes and reboots. **Add server** writes the host's `.env` and runs the
commands below for you; installing a host from a hand-written `.env` is not
supported, and this section is for operating a host that exists. Its `.env` holds
the enrollment token and the host's sandbox manager token. The example below
includes the shared-kernel setting for trusted internal repositories; untrusted
repositories need the default `kata` backend and
[Kata provisioning](#provisioning-kata-on-a-runner-host).

```bash
AGENT_ENROLL_TOKEN="<single-use token for this host>"
AGENT_SANDBOX_MANAGER_TOKEN="<this host's token, written by Add server>"
AGENT_SANDBOX_BACKEND=container  # explicit trusted-repository downgrade
```

`AGENT_SANDBOX_BACKEND=container` is an **explicit downgrade**: sandbox groups
share the host kernel. Compose uses `restart: unless-stopped`, so enable the
host's Docker daemon at boot. The host lifecycle commands are:

```bash
deploy/host/sandbox_host.sh up      # build images, tunnel + runners
deploy/host/sandbox_host.sh preflight # validate this host against an existing image
deploy/host/sandbox_host.sh check   # probe all relay/control paths
deploy/host/sandbox_host.sh status  # containers + recent log tail
deploy/host/sandbox_host.sh down    # stop them

# `up` in its two halves, for a deployer that has to put something between
# them. Nothing in `prepare` replaces a container that is serving.
deploy/host/sandbox_host.sh prepare  # pull or build, Kata smoke test, candidate check
deploy/host/sandbox_host.sh activate # drain, replace, prove
```

Use the standalone host stack even on the control plane's machine, with tunnel
destinations pointing to its local listeners. `preflight` checks Docker, the
retained-session configuration, host isolation and the configured image, and
`up` repeats those checks for the image it deploys.

### Host configuration reference

`sandbox_host.sh` validates the required environment before starting and prints
the runner's preflight verdict: control plane reachable, retained image and
runtime usable, Docker data root correct, relay network present and route-less,
host network rules installed and read back. The equivalent by hand:

```bash
# The image carries exactly the source-reviewed pins, which change together
# with SHARED_SANDBOX_RUNTIME_PINS. Other agent versions are installed from
# Admin -> Agents, without a rebuild.
docker build -f deploy/sandbox/Dockerfile.agent-sandbox \
             -t freeinference-cloud-agent-job:latest .

AGENT_SANDBOX_IMAGE=freeinference-cloud-agent-job:latest \
AGENT_HOST_SLOTS=4 \
  docker compose -f deploy/host/docker-compose.sandbox.yml \
               up -d
```

`AGENT_SANDBOX_IMAGE` has no default: the runner and the Sandbox Manager both
interpolate it with `:?`. Tag it per environment (`…-job:staging`, `…-job:prod`)
so a rebuild on one side cannot replace the other's image. All hosts share one
queue (`claim_job` uses `FOR UPDATE SKIP LOCKED`), with no leader and no
sharding.

| Variable | Default | Notes |
| --- | --- | --- |
| `AGENT_SANDBOX_BACKEND` | `kata` | Deploy refuses `kata` until the host has the shim and a real container proves it gets its own kernel. `container` is an explicit shared-kernel downgrade. |
| `AGENT_SANDBOX_IMAGE` | required | Image built from `Dockerfile.agent-sandbox`, or an equivalent deployment-owned image |
| `AGENT_RUNTIME_DOWNLOAD_NETWORK` | `bridge` | Docker network for the download step of an agent update from Admin → Agents. Only npm runs there, with package scripts off and `/bin/false` as its script shell, or, for a vendor's release such as Muse Code, `curl`, which fetches only the HTTPS file pinned by digest: under the sandboxes' runtime on `bridge`, and on Docker's default runtime on any other network, which a Kata guest may not be able to use; the scripts and the check run with no network, under the sandboxes' runtime |
| `AGENT_RUNTIME_REGISTRY_URL` | public npm | Registry for agent updates until the host's first heartbeat answer; after that, **Package registry** in Admin → Settings → Servers. pi updates come from `@earendil-works/pi-coding-agent`, so a private mirror must carry it as well as the image's `@mariozechner` package |
| `AGENT_EGRESS_CHAT_NETWORK_POOL` | required | This deployment's RFC1918 IPv4 pool, one `/29` per active group bridge. Keep it disjoint from every other deployment's pool on the machine (of two that overlap, the host rules refuse the one installed later) and from the host's Docker, VPN and private-service routes |
| `AGENT_EGRESS_DNS_SERVER` | required | The one IPv4 resolver sandboxes may use, on TCP and UDP 53, and the only exception to the protected ranges. Not loopback, and not inside the pool; see [Choosing the resolver](#choosing-the-resolver) |
| `AGENT_EGRESS_PROTECTED_CIDRS` | none | Extra IPv4 blocks to refuse on top of the built-in ranges, such as an institution's services on public addresses. It can only add protection. Set the same value on the control plane, whose SSH server and model connection checks and MCP connections refuse these blocks too |
| `AGENT_RELAY_NETWORK` | derived | Where lifecycle finds the MCP relay: `<COMPOSE_PROJECT>-agent-relays`. It must exist and be `internal`, and no sandbox group joins it. Set it only to name an existing network |
| `AGENT_RUNNER_HOST` | host name | The enrolled execution environment that the admin placement switch picks between; `sandbox_host.sh` fills it from the host's name. After enrollment the persisted credential decides identity, so editing it renames nothing. Unset keeps the host out of the pool |
| `AGENT_PHYSICAL_HOST` | `hostname -s` | Display-only name of the physical server. The admin inventory groups hosts by it, and Activity, a turn's page, Measurements and Sandboxes show it for a host that belongs to no named server, with the host ID on hover. Set it explicitly when invoking Compose directly |
| `AGENT_HOST_SLOTS` | `3` | Turns at once until an admin sets a number in the server's settings; 2 to 128 |
| `AGENT_RETAINED_DOCKER_DATA_ROOT` | `/var/lib/docker` | Expected daemon `DockerRootDir`. Keep the default; see [Retained Docker storage](#retained-docker-storage-on-a-host) |
| `AGENT_HOST_STORAGE_PROBE` | `overlay_root` | Probe behind the **Storage** figure on a server's page; `off` turns it off. See [How full is the sandbox storage?](#how-full-is-the-sandbox-storage) |
| `AGENT_STORAGE_MIN_AVAILABLE_MIB` | `5120` | Bootstrap value for **Free disk to keep**, replaced by the admin setting after the first settings heartbeat. Below it, the host claims only turns of sandboxes it already holds; new chats and restores wait or go to another host. It is an admission guard, not a disk quota |
| `AGENT_SANDBOX_MCP_URL` | derived | Host only: the MCP-only relay URL as this host's sandboxes see it, derived from the MCP tunnel alias. Never point it at the full control API |
| `AGENT_MCP_TUNNEL_*` | none | MCP-only listener destination and its own restricted SSH key and known-hosts; see `ENVIRONMENT.md` |

Start either OAuth flow only from the signed-in `/settings/integrations` page. The
OAuth state is bound to that user and provider, expires after ten minutes and
works once; GitLab also uses PKCE. GitLab tokens are encrypted at rest, rotated
on refresh, never returned to the browser, and revoked best-effort on
disconnect. GitLab support covers identity and discovery only: the control plane
verifies the GitLab user and lists their projects, but GitLab projects do not
appear in the task composer, and it neither reads their source nor opens merge
requests.

### Provisioning Kata on a runner host

Kata gives each sandbox group a lightweight VM with its own kernel. Use it for
untrusted repositories, whose build and test scripts run arbitrary code; plain
containers share the host kernel and are for trusted internal repositories only.
Kata needs an x86_64 Linux host with KVM, bare metal or with nested
virtualization. Install the runtime on the **host** (the runner image has only a
Docker client, and the host daemon must resolve `io.containerd.kata.v2`), once,
as root:

```bash
sudo deploy/host/setup_kata_runtime.sh
```

The script is idempotent. It checks for `/dev/kvm` and CPU virtualization before
downloading, verifies the release against a pinned SHA-256, and links the shim
into `/usr/local/bin`. After the pinned version changes in the script, `--check`
fails on every host still carrying the old one.

#### Guest tracing and member isolation

The setup selects the release's `vmlinuz-debug.container` kernel, which carries
the eBPF/BTF support the process observer needs, and sets
`runtime.disable_guest_seccomp=false`, without which Kata ignores the OCI seccomp
filter; `--check` verifies both. Runner preflight then starts a disposable
sandbox shaped like a real guest and runs the observer and tool-marker
self-tests, so a missing BPF syscall, BTF image, tracepoint or exec permission
fails the deployment before the runner claims work. See Kata's
[debug-kernel build contract](https://github.com/kata-containers/kata-containers/blob/main/tools/packaging/kernel/README.md#debug-kernel).

Only the fixed observer and lifecycle helpers run as guest root. Agent CLIs and
repository code run under per-member UIDs with all capabilities dropped and
`no-new-privileges`, and cannot touch the root-only journal. The bounding set
keeps `BPF`, `PERFMON`, `SETUID`, `SETGID`, `CHOWN`, `DAC_OVERRIDE`, `KILL` and
`SYS_PTRACE` for those helpers, and ordinary exec enters through
`setpriv --no-new-privs`, because Kata 3.32 does not inherit PID 1's setting.
Preflight requires non-root execution, zero effective and permitted
capabilities, `NoNewPrivs=1` and `Seccomp=2`. Privileged helpers verify the
inspected container's Kata runtime first, so an old runc container can never
become a guest-root target.

Per-tool attribution is diagnostic only, never a security or billing authority.
Member turns report aggregate CPU, memory, I/O and network as unavailable
(`coverage=0`, `sampler_version=shared-member-v1`), because Docker statistics
cover the whole shared container; per-call numbers come from the eBPF process
census, which charges a process to the one tool call whose window contains its
start, and marks ambiguous calls partial.

#### Faster VM boot settings (opt-in)

Two installer settings change the VM that every new or resumed group waits for.
Both stay off until they are qualified on a bare-metal host
([#1054](https://github.com/HarvardMadSys/cloud-agent/issues/1054)). To try them
on one host:

```bash
sudo KATA_STATIC_SANDBOX_RESOURCES=true KATA_DEFAULT_MEMORY_MIB=512 \
  deploy/host/setup_kata_runtime.sh
```

- `KATA_STATIC_SANDBOX_RESOURCES=true` sets
  `runtime.static_sandbox_resource_mgmt`: each VM boots with its container's
  `--cpus` and `--memory` already added, instead of hot-plugging them. The VM
  cannot grow later, which the platform never needs, and a VM larger than the
  host's memory plus 1 GiB fails to start.
- `KATA_DEFAULT_MEMORY_MIB` sets `hypervisor.qemu.default_memory` (Kata's default
  is 2048 MiB), added to every VM on top of its container's limit for the guest
  kernel, its page tables and the Kata agent. The kernel's page descriptors
  alone need 64 MiB of it for every 4 GiB the VM has, so the smallest size that
  works grows with **Memory**. The installer refuses less than
  256 MiB: Kata would boot its 2048 MiB default instead.

They go into one drop-in, `config.d/cloud-agent-vm-boot.toml`, which `--check`
reads back; it refuses any other file there and any change to this one. An
install without the settings deletes the drop-in. The control plane's automated
deploy of a managed host installs prerequisites by default, so it reverts the
settings unless they are passed again. VM templating stays off, because it shares
kernel memory and RNG/KASLR state across tenants, and so does the uncompressed
debug kernel, which would boot every guest at the same kernel addresses.

Measured on a Kata host with nested KVM, with Kata 3.32.0 as this installer
sets it up and a sandbox with 4 GiB and 2 CPUs. Nesting inflates absolute
times, so only the differences between settings carry over:

- A smaller `default_memory` boots faster: 512 MiB instead of 2048 MiB saved
  about 0.35 s on a container's whole life (`docker run --rm`) and 0.15–0.4 s
  on `docker start`. It is the candidate for a new default.
- Static sizing made `docker start` slower: by 0.4–0.65 s at 4 GiB, and at
  12 GiB it took 6.15 s against 3.79 s under hot-plug, because the guest
  initializes all of its memory while it boots. Under hot-plug the container's first process sees only part
  of its memory, and the rest comes online 0.7 s (4 GiB) to 2 s (12 GiB) after
  `docker start` returns, so the time to full memory is about the same either
  way. Static sizing buys memory a process can count on from its start, not a
  faster boot.
- At 4 GiB of **Memory**, 256 MiB worked with and without static
  sizing. At 12 GiB, 512 MiB with hot-plug and 256 MiB with static sizing
  worked, but 256 MiB with hot-plug lost the guest's agent connection about
  50 s after start. Give it about 64 MiB more for every further 4 GiB.
- The guest observer's preflight probe passed under every combination.

A full turn and a bare-metal host were not measured. The defaults change only
after both.

#### Guest networking

Docker's embedded DNS resolver (`127.0.0.11`) is outside the guest, so after each
Kata activation a guest-root helper writes the relays' bridge addresses into
`/etc/hosts` and `AGENT_EGRESS_DNS_SERVER` into `/etc/resolv.conf`; under runc
the container gets `--dns` instead. Kata 3.32 does not apply live network
changes to a running guest, so a running sandbox that is not on exactly its group
bridge is refused until stopped.

`AGENT_KATA_GUEST_NETWORK_RESYNC_S` (Admin → Settings → Sandboxes, 0 by default)
lets the sandbox manager skip that rewrite when it reuses a running guest. It
reads both files back through Docker's archive API, the read behind `docker cp`,
and skips only while they are root-owned, writable by neither group nor others
and exactly what the helper would write, and for at most that many seconds
after a rewrite carrying a fresh random mark was read back from them in this
boot of the container. Where Kata copies the files into the guest instead of
sharing them, the mark never arrives and every activation rewrites them, as a
turn's own process always does. It stays at 0 until it is qualified on a Kata
host ([#1056](https://github.com/HarvardMadSys/cloud-agent/issues/1056)).

#### Existing runc groups and activation checks

A backend change does not change an existing container's runtime, and the
privileged helpers refuse old runc containers. When switching a host from runc,
keep its retained runc groups on a compatible sandbox manager or migrate them
separately; do not delete their workspaces. Installing the shim does not prove
that a sandbox reaches its relays, so check from the host checkout, with its
`.env`, before switching:

```bash
AGENT_SANDBOX_BACKEND=kata deploy/host/sandbox_host.sh preflight
AGENT_SANDBOX_BACKEND=kata deploy/host/sandbox_host.sh check
```

`preflight` verifies the image and guest kernel. `check` starts relay probes under
Kata on the relay network, requires HTTP 200 from MCP `/healthz`, and checks the
live runner's sandbox preflight (which installs and reads back the host tables),
the sandbox manager and the control-plane paths. A bare `alpine getent` probe or
the compose `..._internal` network proves nothing here. Then drop
`AGENT_SANDBOX_BACKEND=container` from the `.env` and redeploy: `up` requires the
shim **and** a real container from the sandbox image reporting a kernel other
than the host's. Nothing falls back to a shared kernel; that takes
`AGENT_SANDBOX_BACKEND=container`, and every deploy warns about it.

#### Scheduling and runtime attestation

`AGENT_DEFAULT_EXECUTION_PROFILE` is `untrusted-kata-v1` in
`deploy/control-plane/docker-compose.yml`, so **a deployment whose hosts have not
been through Kata provisioning claims no secure work at all**. Set it explicitly
in the `.env` once a Kata host passes preflight, so the value is visible. A
secure job is claimable only when, in one claim transaction, the caller presents
the host's current enrollment credential, the runner replica reports
`io.containerd.kata.v2`, and preflight saw the configured image boot a guest
kernel different from the host's. The claim, not the host's heartbeat row,
supplies the attempt's runtime, image digest, CLI version and kernel stamp.
`trusted-v1` selects the shared-kernel boundary for trusted internal
repositories. Follow-ups and forks inherit the thread's execution profile, and a
retained chat's image digest is fixed in its container labels.

### How many runners

Each chat runs in a group that shares one retained container and workspace. A
Fork makes a group of its own on the same host, with a copy of the files. A side
chat or a new chat in the same workspace adds a member with its own native
session and CLI process, and members run turns concurrently.

#### Execution slots

Set a host's concurrency on its server's **Settings** tab (**Turns at once**), or
with `PUT /admin/agent/runner-hosts/<host>/slots` and `{"slots": N}`. An empty
field, or `null`, returns it to the host's `AGENT_HOST_SLOTS` default (3). The range is 2 (a side chat
runs beside its parent) to 128. The limit is how many turns the host runs at
once; the rest wait in the queue. A sandbox gets 2 cores and 4 GiB by default, so
budget roughly that per slot. Environment runs and [sign-ins made before a
task](#bring-your-own-subscription) hold slots too. The host reads a new limit from its next heartbeat
answer, so nothing restarts.

Saving is not applying, and the server's page shows the difference. Claims admit
against the lower of the saved number and the host's reported `slots_total`, so
lowering takes effect at once (running turns finish as _finishing_), while raising
waits for the host to confirm (_applying N_). An offline host shows _N not
applied_. The **Settings** tab names every value that is _Not in use yet_, and
behind its (i) the one that is.

#### Member process cleanup

Each member has its own UID. Before handing over a turn, the host records that
UID's processes with the root-owned `member-process-reaper`; cleanup passes the
baseline to a fresh helper over stdin, rechecks each process's identity before
signalling, escalates TERM to KILL, and fails closed if anything survives. The
baseline never lives in a member-writable file, so repository code cannot edit it
to keep a process alive.

The end of a turn runs `left_commands_reaper.py`, which the host sends with the
request. A sign-in that is open in the Terminal stays: a process that the host
started as the member on a terminal of its own. After a turn of Claude Code that
leaves commands in the background it also keeps each command that the CLI itself
started and that still runs under it, with the processes below it. The kernel's
process table decides both, so a process that detached from its command is still
ended. When the host closes a Claude Code process, or finds one that has died,
the same program ends every process of the member except those under a command
that the host itself runs as the member, such as a sign-in in the Terminal. If
that fails, the host logs `shared_member_left_commands_cleanup_failed`, and the
member's next launch ends them. See [Commands left in the
background](web-task-control.md#commands-left-in-the-background).

#### Fork compatibility and turn ordering

The claiming process must advertise `shared-sandbox-v1`. Forking from an earlier
point also needs the host's image to still ship the CLI version the container
runs, or to be the group's own. Before it forks a Claude Code chat, the host
puts its own `claude-session-fork` helper into the container, so a chat in an
older image uses the current one. A host that does this advertises
`fork-helper-v1`. On another host, a group whose image is not the host's needs
the reviewed helper version (`agent_sandboxes.fork_helper_version`).
A Fork with [files of its own](context-recall.md#files-of-its-own) needs a host
that advertises `workspace-copy-v1` and takes new sandboxes. Until the host is
upgraded, it is refused with `workspace_copy_unavailable`, and side chats and
new chats in the same workspace go on working.
Sending a message into a running turn follows the same CLI-version rule.

The Docker socket (or a reviewed mTLS Engine endpoint) is the host's only
interface to chat state; nothing is mapped from the host. Every turn that has
not started is `queued`, and a runner claims one only after every earlier turn in
the chat is terminal.

#### Removing a server

Under **Admin → Servers**, choose **Remove server** in the menu of the server, in the list or on its
page. The dialog lists what is on the server and asks for its name. While a host of it is at work,
this [takes the server out of use](operations-compute.md#recovery-and-release-boundaries) and keeps
its records: those of a server added by hand are then under **Removed** on the Servers page, with
**Forget**. Once no host is at work, the same dialog removes the records, which cannot be recovered:
the server's allocation, nodes, hosts, host settings, capacity history, registration tokens,
admission holds and compute activity; shared connections, deployment profiles, conversations, runs
and deleted-sandbox audit records stay. A refusal says in the dialog what holds the records and
leads to it. First:

1. Release its cloud resources (an attached server without release support can
   be removed once its hosts are disabled).
2. Delete its retained sandboxes and wait for cleanup to finish. Once the
   provider confirms the machine is gone, a `lost` sandbox no longer holds the
   server: it lost its only copy, and its chats never run again.
3. Clear the default placement pin, running attempts and deployment drains.

Removal also refuses with _The external operation is unresolved_ while the
server's **History** shows:

- an operation still running, or waiting to confirm a provider call: wait for
  it, or stop it;
- an operation whose outcome is `unknown`, such as an acquisition whose create
  request timed out: retry it or, for an acquisition, adopt the experiment it
  created;
- on a server that was never created, a `discard` that has not succeeded: it
  frees what the acquisition had set aside, such as a public IP. It normally
  ends within seconds. Retry one that stopped. If it keeps waiting or stops
  again, for example because the provider no longer answers, tick in the dialog
  that Cloud Agent should stop freeing it;
- on a server that never recorded its provider resource, an operation suggesting
  the provider has one: release the server, after checking the provider for a
  resource the request created.

Once the provider confirms the machine is gone, stopped operations no longer
hold the server. The API is `DELETE /admin/agent/servers/<allocation_id>` with
`{"expected_revision": N}` (refresh after a revision conflict), or
`DELETE /admin/agent/runner-hosts/<host>` for a host without an allocation. Stop
an unmanaged host agent first; removal does not touch its machine or files.

A server that has ended is removed on its own once its provider confirms the
machine is gone: as soon as the lease end it recorded has passed or, for a
server released before its lease end, an hour after it was released and found
gone. The control plane removes it with the same checks, at most five servers in
each scheduling pass. While one of them keeps it, such as a sandbox not yet
marked `lost`, it tries again 10 minutes later, then less often, down to once an
hour while the same check keeps it. A server never released and without a known
lease end, such as an attached server, stays until you remove it.

A server whose provider cannot confirm its machine is gone, for example because
the provider now refuses the account's credential, can never be released, so its
records stay. When you know the machine is gone, tick **The machine is gone** in
the dialog of **Remove server**, which has it once no host of the server has
reported for 10 minutes and its provider does not find the machine, has not
carried out its release, or cannot be asked for one (the API adds `?force=true`
to the same request). Otherwise the dialog leads to **Release server**: the
machine still runs and is billed. Nothing is asked of or released at the
provider, so delete anything left there yourself.

Cloud Agent records your statement and ends the server as the provider's own
answer that the machine was terminated would: its waiting operations are
cancelled, a stopped sandbox its checkpoint covers continues on another server,
and the sandboxes only the machine held are marked `lost`, failing their chats'
queued messages with a reason. The records are then removed with the checks
above, and the Audit log shows the statement as an entry of its own.

For a server that was never created, the dialog offers to stop freeing it once
its `discard` holds a removal, whether that is waiting or has stopped. This
cancels the `discard` and removes the records. A public IP or a lease may then
stay allocated at the provider, and Cloud Agent keeps no record of it: check
there and delete it yourself. On Chameleon such an IP carries the description
`cloud-agent allocation <server ID>`.

When the provider's answer to a server's creation was lost, no machine is on
record, but one may be running and billed. Removing the server neither looks for
it nor deletes it. The dialog asks you to tick that you will: find it at the
provider and delete it there, with its address and its lease.

A server is not ended on your word while one of the server's hosts reported in
the last 10 minutes, an operation is running, the server is moving to a
replacement node, or the default placement pin, a running attempt or a
deployment drain holds it. If something else still holds the records once the
server has ended, such as a sandbox deletion still in progress, the server stays
recorded as gone (_The server is now recorded as gone, but its records were
kept_) and an ordinary removal finishes once that clears.

#### Sandbox settings

**Admin → Settings → Sandboxes** holds the sandbox and workspace limits
for every server: turn time limit, repository size limit, container CPU, memory
and disk, idle timeout, sessions per sandbox, workspace command and file limits,
and terminal limits (the less common ones under Advanced). The **Settings** tab
of a server gives that server values of its own, under **Only on this server**, and
**Use here too** returns one to the value for every server. A server's value wins
over the global one, and otherwise the built-in default applies. `ENVIRONMENT.md`
§_Sandbox settings from the admin pages_ lists the keys, the precedence and the
initial variables; once imported, `.env` edits have no effect.

The API for every server is `GET` and `PUT` `/admin/agent/configuration`, with the
document `servers`. A save names the keys that it changes, where `null` clears one,
and the revision that was read:

```sh
api=https://agent.example.org/api/admin/agent/configuration
auth="Authorization: Bearer $ADMIN_TOKEN"
revision=$(curl -fsS -H "$auth" "$api" | jq .documents.servers.revision)
curl -fsS -X PUT -H "$auth" -H "Content-Type: application/json" "$api" -d '{
  "documents": [{"document": "servers", "reviewed_revision": '"$revision"',
    "changes": {"agent_timeout_s": 10800, "terminal_max_sessions": null}}]}'
```

A key that somebody else changed since that revision is answered with 409, and
nothing is saved. One server's own values are saved in the same way, with the document
`server` and the server's name as `host`. Its revision is `settings_revision` in
`GET /admin/agent/runner-hosts`, and `null` returns a key to the value for every server.

Settings travel in the heartbeat answer. Until every online server uses the saved
values, the page says how many do. Nothing running is cut short: a turn keeps its time limit,
an existing sandbox keeps its size and capacity, and a shortened terminal
lifetime closes terminals already past it at the next sweep. The repository size
limit holds for each new import: by a chat's first turn, an environment test or a
prebuild.

Container size applies to each new group (default 2 cores, 4 GiB, disk 0, meaning
no quota) and stays with it through follow-ups, restarts, snapshots and Fork. An
environment test or a prebuild gets a container of the size set when it starts.
The CPU and memory also size an agent-version download's containers and its
check on that server, as each download starts, with no more CPUs than Docker
counts there. A positive disk limit bounds the writable layer with
`--storage-opt size=`, which needs `overlay2` on XFS mounted with project quotas
(`pquota` or `prjquota`); elsewhere Docker refuses to create the container.

**Set a disk limit on servers that run untrusted work.** A Kata sandbox's
writable layer, workspace and installed files included, shares one disk with
every other sandbox on the server, so without a limit one tenant can fill it for
all. Set **Disk** above 0 once the Docker data root is on XFS with
project quotas. It is not enforced, but the control plane and runner log
`agent_untrusted_sandbox_without_disk_quota` when an unlimited server gets an
untrusted group, and the server's page shows **No container disk quota**.

#### Restore points

**Restore points** on the same page is how many earlier states of a
sandbox's files a server keeps, one from before each run. 0, the default, turns
it off: nothing is saved then. 20 is a good value to turn it on with. A server's
own value lets you try it on one server first.

The states are kept in the sandbox itself, outside `/workspace`, and are deleted
and archived with it. They count toward its disk limit, and take at most
512 MiB or a quarter of that limit. Saving one may take 5 seconds, or 30 for a
sandbox's first, and a run goes ahead without one after that. Most runs do not
wait, because the end of the run before already saved it. `node_modules`,
`.venv` and Python's and the test tools' caches are not saved.

The sandbox manager logs `workspace_history_saved` with the files,
bytes and seconds of each state, and `workspace_history_missed` with the reason
there is none. After three misses in a row the server waits ten minutes before
it tries that sandbox again. A secret that is deleted from the workspace stays
in the saved states until they are dropped.

An owner can put the files back to before a run, or undo that, once no agent
works on them. Every agent that shares the files is told in its next prompt.

#### Sandbox archives

**Archives** under **Admin → Settings → Sandboxes** stores the
deployment-wide archive policy. When enabled, it captures an initial and a final
lifecycle archive of each sandbox under `s3://<bucket>/cloud-agent/sandbox`, and
**Archive and delete** uses the same bucket
([Sandbox archive storage](#sandbox-archive-storage)). The prefix is fixed; the
bucket defaults to `freeinference`.

These settings are saved as one revision: the bucket, enabled state, AWS region, the
credentials, and (under Advanced) the maximum compressed archive size, multipart
threshold and part size. Uploads send eight parts at a time, so one upload holds
up to 64 MiB in memory at the default 8 MiB part size. Hosts hold no S3
credential: the control plane signs every archive request
([Archive requests](#archive-requests)), with an AWS access key saved here or
with its own workload identity, which needs the pair of a customer-managed KMS
key ARN and the expected 12-digit bucket owner. With an access key the pair is
optional, and uploads use SSE-S3 unless a KMS key is set. The secret is
write-only and encrypted at rest; only the control plane uses it, and it never
reaches a host, a container or the audit row. Updates carry the revision last
read, so two administrators cannot overwrite each other. The API is admin-only
`GET` and `PUT` `/admin/agent/configuration`. Do not put the policy
or an access key in `.env`. To inspect the policy and its rollout in Postgres:

```sql
SELECT sandbox_archive_settings,
       sandbox_archive_revision,
       sandbox_archive_updated_at
FROM agent_runner_policy
WHERE id IS TRUE;

SELECT host,
       sandbox_archive_settings_applied_revision
FROM agent_runner_hosts
ORDER BY host;
```

The bucket must have versioning enabled; the control plane checks it before it
signs a write. Grant the control plane's AWS identity (its workload role, or the
saved access key):

- `s3:GetBucketVersioning` on `arn:aws:s3:::<bucket>`;
- `s3:ListBucket` on the bucket, without an `s3:prefix` condition. S3 answers a
  read of an object that does not exist with 404 only to an identity that may list
  the bucket, and with 403 to any other. A read names no prefix, and AWS does not
  document its answer when the permission depends on one. With a 403, a missing
  checkpoint looks like a refused one, and its sandbox waits instead of being
  marked lost. The identity can then list the names of all objects in the bucket.
  Use a bucket for this alone if it holds others whose names matter;
- `s3:GetObject`, `s3:GetObjectVersion`, `s3:PutObject` and
  `s3:AbortMultipartUpload` on `arn:aws:s3:::<bucket>/cloud-agent/sandbox/*`;
- for SSE-KMS, `kms:GenerateDataKey` and `kms:Decrypt` on the configured key;
- optionally, for snapshot cleanup, `s3:DeleteObject` and
  `s3:DeleteObjectVersion` on `arn:aws:s3:::<bucket>/cloud-agent/sandbox/env/*`
  (see [Environment installation snapshots](#environment-installation-snapshots)).

Hosts need none of these: their S3 requests are signed by the control plane
([Archive requests](#archive-requests)), so their own identities need no access
to the bucket or its key.

Configure lifecycle retention and access logging on the bucket, with an
`AbortIncompleteMultipartUpload` rule for hosts that vanish mid-upload. The card
shows the saved revision beside the revision each sandbox manager has confirmed, and while
archives are enabled, a host or runner replica that has not applied the current
revision claims nothing.

A retention rule must not expire objects under `cloud-agent/sandbox/v2/`. They
are the [checkpoints](#restorable-checkpoints), and the last one of a stopped chat
is the only copy that another server can restore. Without it the chat is lost when
its server ends or is removed. The control plane deletes no object there.

**What is archived.** The initial object captures `/workspace` once, after source
and setup and before the first prompt, and is immutable. Each clean stop managed
by the sandbox manager flushes native Agent state and stores a final object with
`/workspace`, `/agent-state` and the optional
`/home/agent/.freeinference-platform` state, replacing the previous final key
(bucket versioning keeps older versions). Turns while the sandbox stays live
create nothing. Final capture runs inside the stop hook, within the size limit
and deadline, and an exhausted upload is a failed clean stop. Nothing lists,
downloads or replays these archives: they are for export and forensics, while
moving a sandbox uses [restorable checkpoints](#restorable-checkpoints).

Policy changes apply forward only: a sandbox that ran while archives were off has
no initial object, and disabling them can leave an initial object without a
final one. For paired archives, enable the policy and wait until the card shows
the revision applied on every server before admitting new work.

The first prompt waits for the initial capture, not for S3. The bundle is written
under `AGENT_SANDBOX_ARCHIVE_STATE_DIR/initial-uploads/<sha256(namespace)>/` and
uploaded in the background (`sandbox_initial_archive_uploaded`,
`deferred: true`), with retries after 5 seconds, 30 seconds and 2 minutes, then
every 10 minutes (`sandbox_initial_archive_deferred_retry`). Until it is
uploaded, that directory holds the only copy of the pre-prompt workspace, so keep
it on persistent disk and let it drain before removing a host. When it is full
(8 GiB) or unwritable, the capture uploads before the prompt instead
(`sandbox_initial_archive_handoff_unavailable`). A bundle that is still waiting
when its sandbox is deleted, or restored here under a newer generation, is
dropped (`sandbox_initial_archive_dropped`): the control plane signs uploads only
for a sandbox the host holds.

A stop the Sandbox Manager did not perform cleanly (a host crash or reboot, a
Sandbox Manager that exited, a `docker stop` behind its back) has no final
archive. It records a `skipped` final marker (`sandbox_final_archive_skipped`)
and the chat continues through the ordinary native-resume checks. The next
Sandbox Manager still stores its [checkpoint](#restorable-checkpoints).

**The end of a Sandbox Manager.** A Sandbox Manager that is told to end, as in a
deploy, works in this order:

1. It cuts the requests that are still open after 5 seconds, such as an open
   terminal or a running turn. The step that such a request is in is finished, and
   its later steps are not begun, so a fork or the opening of a terminal can end
   between two of its steps. Only the packing or the upload of a deletion's
   archive is stopped. The next Sandbox Manager goes on with a packed archive, and
   packs the sandbox again if it was not packed to the end.
2. It closes the open terminals together and waits at most 5 seconds for all of
   them. Their programs get a hangup signal first, so an editor can save its
   text. A terminal still open after that ends with its sandbox
   (`workspace_terminals_left_open`). Then it stops the running sandboxes, up to
   eight at once, and tries once more those that Docker refused to stop. It
   uploads no archive of these sandboxes yet; the upload of archives queued
   earlier goes on meanwhile.
3. It finishes the archives queued earlier, tries again to stop a sandbox that
   still runs, and then stores the final archives of its own stops. The deploy
   script gives it the time that takes.
4. It leaves the checkpoints that it has not begun to the next Sandbox Manager
   (`sandbox_checkpoint_left`), which takes them in the background.

When a Sandbox Manager is killed during step 3, as by the shorter window of a
direct Compose operation, nothing of the sandboxes it had stopped is lost: the
next one finishes their archives and checkpoints. A sandbox that it had not begun
to stop gets no clean stop, and only a checkpoint. That can happen when a step that is still being
finished, such as the preparation of an environment, takes longer than the
window.

**Workspaces too large to archive.** The maximum archive size counts compressed
bytes. Docker hands the workspace over uncompressed, so a host also limits those
bytes, to four times the maximum archive size (8 GiB at the default of 2 GiB). A
workspace over either limit is not archived, and its chat continues:

- A new chat's first prompt runs without an initial archive
  (`sandbox_initial_archive_skipped`).
- A clean stop records a `skipped` final marker (`sandbox_final_archive_skipped`
  with `reason: too_large`). It stores no checkpoint either, so the chat cannot
  move to another server until a later stop stores one.

The sandbox gets an `initial_archive_too_large` or `archive_too_large`
[incident](#sandbox-incidents), and the host's log says in `detail` what was over
its limit. Raising the maximum archive size raises the limit on uncompressed bytes
with it. The limit applies when an archive, checkpoint or environment snapshot is
made: lowering it leaves the ones already stored restorable.

**Disk space and time for an archive.** A host builds archives on the disk that
holds its containers. One build takes up to five times the maximum archive size
there, and the builds of a host together at most 20 GiB. A build that would leave
less than 1 GiB free fails, and so does one during which the disk or a quota fills
up:

- A clean stop is tried again until there is space, and its chats wait for that.
  The host tries one such stop at a time: 1 minute after the first try has
  failed, 5 minutes after the second, and 10 minutes after each later one. They
  take turns, and one that was tried with as much free space as there is now goes
  after those that were not. A stop does not wait for that delay when at least
  256 MiB more is free than when it was last tried, with a minute between two such
  tries, or when another one has just succeeded. A stop that is asked for, as at
  the end of the Sandbox Manager, tries at once.
- A first prompt ends with an error.

The sandbox gets an `archive_no_space` [incident](#sandbox-incidents), at most once
an hour while the stop waits, and the host logs `sandbox_archive_no_space` for
every try. Free disk space on the host. The host's next try starts about 10
minutes after the last one has ended, or sooner. A chat waits for its turn, which
can take that long for each stop before it. A message sent to such a chat stays
queued, and the chat says that the server has no room to save its files. The host
refuses to delete such a sandbox, with or without an archive, until its stop is
archived.

Building may take 8 of the 12 minutes an archive operation has. A clean stop that
runs out of them is tried again too. If its workspace holds more uncompressed
bytes than the maximum archive size, it counts as too large after three such
builds.

**The bucket is set once.** It decides where new archives go, and where
checkpoints and environment snapshots are read back and deleted: by the exact
object version their record names, in the bucket the policy names now, since
the record names no bucket. A copy to another bucket does not keep object
versions. So the control plane refuses to change the bucket (HTTP 422,
`settings_refused`; the page shows the reason beside the bucket) while the
current one holds a checkpoint of a sandbox whose deletion has not completed, or
an environment snapshot that is being built, ready, superseded or being deleted.
Of a `lost` sandbox, only the checkpoint that it can be
[restored from again](#restoring-a-removed-hosts-sandboxes) counts. **Delete
without archive** on the sandbox's page gives that checkpoint up, also when S3 no
longer has it. The host first confirms that it holds no container of the sandbox;
a host removed from the pool is not asked. If a message of one of its chats still
waits, have it stopped first. Disabling archives does not lift the
refusal, and the policy's other settings still save. The refusal has no
override: not even a replica that keeps the object versions, such as one that S3
Replication maintains, can take the bucket's place. A new deployment chooses its
bucket freely, and a mistyped bucket can be corrected while it holds none of
these: an upload to a bucket that does not exist records nothing. Moving an
existing deployment to another bucket is not supported.

The control plane counts what hosts have reported. A checkpoint receipt is
recorded under the policy lock that a change takes, so every receipt reported
before the change is counted; an object uploaded with a request signed before
the change and reported after it is not, and stays in the previous bucket. A
stop that a host fenced before it applied the new revision, and an initial
archive waiting to upload, keep the policy they were pinned to. The control
plane refuses to sign their requests for its bucket (`archive_policy_changed`),
so they retry without end, and a group whose final archive is pending refuses
every start and every deletion. So correct a mistyped bucket before any sandbox
stops under it. After enabling archives or saving a bucket, check that the
first initial archive is stored (`sandbox_initial_archive_uploaded`); a bucket
that cannot be written shows as `sandbox_initial_archive_deferred_retry`.

#### Archive requests

The Sandbox Manager does a host's archive I/O without an S3 credential. For each
batch of S3 requests it is about to make, it asks the host's archive relay
(`archive-relay` in `deploy/host/docker-compose.sandbox.yml`), which checks the
Sandbox Manager's token, adds the host's `aht.` credential and forwards the batch
to `POST /v1/agent/host/archive-requests` through the control-plane tunnel. The
relay carries these batches and nothing else; it has no Docker socket and no
place on the relay network. The control plane answers with presigned requests,
valid for at most 5 minutes, which the Sandbox Manager sends to S3 itself, so
archive bytes never pass through the control plane.

Each request is one exact operation on one object: `HEAD`; `GET`, whole or a
byte range, of the version recorded for the object; `PUT` with the SHA-256
checksum and the encryption signed in; a multipart upload's create, parts,
complete and abort; or `DELETE` of a snapshot version. An object written once is
written, by `PUT` or by completing its parts, only with `If-None-Match: *`. The
bucket, encryption and expected bucket owner come from the policy, never from
the host. Each key is checked against what the host holds at that moment:

- lifecycle archives of a sandbox it holds, at the generation it holds it;
- checkpoints written for a group it holds, or read by the host restoring a
  group from that exact object and version, under the attempt's live lease;
- environment snapshots it is building, under its build's live lease, one a
  live attempt of its may start from, or one whose deletion it was handed.

A lifecycle key also names a namespace: the SHA-256 digest of the host's Compose
project name, which is not secret and which hosts may share. The first
lifecycle request granted to the host after it enrolls pins its credential to
the namespace it names, and later requests must name the same; a refused
request pins nothing. What keeps one host out of another's lifecycle archives
is the sandbox and generation it must hold, not the namespace.

Anything else refuses the whole batch with 403 `archive_request_refused`, logged
with the host, action, key and reason. A removed or revoked host's credential
no longer authenticates, so nothing more is signed for it. The other refusals
are 409 `archives_disabled`, `archive_policy_changed` (the policy names another
bucket) and `archive_versioning_disabled`, and 503 `archive_policy_unreadable`
and `archive_storage_unavailable` (logged as `archive_request_signing_failed`).
The relay logs `archive_relay_not_enrolled`, `archive_relay_unreachable` and
`archive_relay_refused`. The Sandbox Manager handles any of these as a failed S3
request, never as a missing object or a failed condition.

**What a host can still do.** Within these checks, a host can:

- write any number of checkpoint objects under a sandbox it holds, at that
  generation, since the checkpoint id is its own choice;
- complete a multipart upload into an object larger than its metadata declares,
  up to about 51 GiB (at most 820 parts of at most 64 MiB each), since S3 does
  not compare the declared size with the object it assembles;
- replace a sandbox's final lifecycle archive, while bucket versioning keeps the
  older versions;
- have writes signed for up to a minute after bucket versioning is suspended,
  since the control plane reuses an `Enabled` answer for 60 seconds;
- use the URLs it was already given for up to 5 minutes after it is removed or
  revoked.

#### Restorable checkpoints

While archives are enabled, every clean archived stop also stores a checkpoint:
the container's changes over its sandbox image, as an OCI image archive at
`cloud-agent/sandbox/v2/<sha256(sandbox id)>/g<generation>/<checkpoint id>.oci.tar`.
The key names the sandbox, not the host, so another server can restore it (see
[Restoring a removed host's sandboxes](#restoring-a-removed-hosts-sandboxes)).
Checkpoints are on by default; clear **Save restorable checkpoints** on the card
to turn them off. They use the archive bucket, credentials, size limit and
permissions, and each object is written once.

- A checkpoint never fails a stop: it runs after the final archive, within the
  same deadline, and a failure logs `sandbox_checkpoint_failed`.
- An upload that S3 or the control plane did not answer, or could not serve just
  then, is tried up to three times, the last of them begun within a minute of the
  first failure. If the fault lasts, or the disk is too full, the checkpoint is
  taken again 60 seconds later and once more 5 minutes after that
  (`sandbox_checkpoint_delayed`). Any other failure, such as a refused
  permission, is not tried again.
- A sandbox gets no checkpoint when what it holds besides its image, every file
  at its full length, is more than four times the maximum archive size (8 GiB by
  default), or when storing it would leave less than 1 GiB of the disk free. The
  `error_type` of `sandbox_checkpoint_failed` is then `CheckpointTooLarge` or
  `ArchiveNoSpace`, and the sandbox gets a `checkpoint_too_large` or
  `checkpoint_no_space` [incident](#sandbox-incidents). The chat continues, but it
  cannot move to another server until a later try or a later stop stores a
  checkpoint. An environment snapshot has the same limits, and a build over them
  fails.
- A Sandbox Manager that ends or is killed before it has taken the checkpoint of a
  clean stop leaves a record of it. The next one takes it
  (`sandbox_checkpoint_resumed`), unless the container has started again, and
  gives up once two more tries did not store it, those after a passing fault
  included. The record is kept while a sandbox runs, within about a second of
  each change, so a sandbox that ran when its Sandbox Manager was killed or its
  host restarted gets a checkpoint too. If a chat was used in the last second
  before that, the checkpoint does not cover the sandbox, which can move only
  after its next use and stop.
- These later tries run in the background, one at a time, and hold no chat back.
  When a turn, a terminal or a file request needs the sandbox, a running try is
  given up (`sandbox_checkpoint_abandoned`) and the sandbox starts at once. Its
  next stop then takes a new checkpoint. A try that was given up counts as none.
  An archive or a deletion of the sandbox also ends the try, and waits up to 5
  seconds for it. Another sandbox's stop ends it too, as does any other capture
  or restore that would have to wait for it. After each try that was given up the
  next one waits twice as long, from one minute up to an hour. No try begins while
  final archives are queued. One that cannot even begin, because its container
  cannot be read for example, is given up after 10 tries, about 40 minutes.
- The first try is part of the stop. Until it ends, the chat waits for the stop.
- A Sandbox Manager also finishes the final archives that a killed one left of
  stopped sandboxes, one at a time. The chats of each such sandbox wait for its
  own and for those ahead of it: a new turn goes back to the queue after 30
  seconds, and a stop, an archive or a deletion of the sandbox is refused as in
  progress. Other background recoveries queue behind them.
- At its start a Sandbox Manager removes the checkpoint images of its deployment
  that no container uses (`sandbox_checkpoint_image_left`). An image that Docker
  finishes for a killed manager after that is removed at the start after.
- The Sandbox Manager reads the new layers from containerd's content store,
  mounted read-only at `AGENT_CONTAINERD_CONTENT_DIR` from
  `AGENT_HOST_CONTAINERD_CONTENT_DIR` (default
  `/var/lib/containerd/io.containerd.content.v1.content`), checking every digest.
  When that mount is missing, empty or belongs to another daemon, it logs
  `sandbox_checkpoint_content_unavailable` and falls back to
  `docker image save`, which is far slower. For a missing or empty mount it logs
  that once. The mount is empty when the host's Docker does not use
  containerd's image store, or keeps it elsewhere; in the second case
  `AGENT_HOST_CONTAINERD_CONTENT_DIR` has to name that place.
- The latest receipt per sandbox is kept under
  `AGENT_SANDBOX_ARCHIVE_STATE_DIR/checkpoints` and repeated on every heartbeat;
  the control plane records it in `agent_sandbox_checkpoints` as `reported`, then
  `verified` once a restore has started it. The admin sandbox page shows the
  latest.
- A receipt covers its group only while the group's start fence (`start_seq`) is
  still the one its stop ended. Every path that can start the container advances
  the fence first, and a stale request is refused with 409 and retried.
  A turn whose request the Sandbox Manager never received, because it refused the
  connection, takes its advance back when it returns to the queue.
- A workspace request (Files, Terminal, Git or an environment retry) advances the
  fence only after the host's Sandbox Manager has answered its registration, so
  opening a chat whose host is down leaves its checkpoint usable. If another
  host has taken the group by then, the fence stays as it is and the request is
  refused with 409. Listing terminals, attaching to one, typing into it and
  resuming paused ones cannot start the container and leave the fence alone.
- The checkpoint holds the writable layer (workspace, native session state and
  anything installed outside `/workspace`), not the credential tmpfs mounts.
- A heartbeat that reports the container stopped, with a receipt that covers the
  group, records the stop whatever is left of the idle window. While a turn runs
  or an operation is open, the stop is not recorded; a later heartbeat records it
  once that work has ended.
- A heartbeat that reports the container running takes the group's checkpoint out
  of use. A Fork request sent again advances the fence, as the first one does.
  When a heartbeat reports the container running and repeats a receipt recorded
  under the current fence, that checkpoint becomes `superseded` and never covers
  the group again.

#### Restoring a removed host's sandboxes

When a host leaves the pool (**Remove server** on its page, or the autoscaler
releasing its node), its credential is revoked, and each stopped group whose
latest checkpoint still covers it becomes `cold` in the same transaction. A
checkpoint covers a group when it matches the group's container, generation and
start fence, records every member's last settled turn, and has a base image
another host can pull by digest. For a chat that has run no turn since the Fork
that made it, a checkpoint that records no settled turn is enough, and a chat marked
lost needs no record. For a chat whose last run was cut short, a checkpoint that names
the turn before that run is enough: the start fence shows that it was taken after the
run, and the new host goes on from the session the control plane recorded. Other groups stay bound to the removed host and
continue only if it is enrolled again; the admin sandbox page shows which is
which. **Remove server** asks first when no other host can restore the covered groups now,
and when groups that left another host would lose the last host that can.
Add another host before you remove the last one, also when that one is dead: its
chats then go on from their checkpoints. A host never takes back a group it left,
so chats that wait after the only host was removed and enrolled again go on by
themselves once another host is there. A provider confirming that a node terminated, or a host
[moving out before its lease ends](operations-compute.md#moving-sandboxes-out-before-a-lease-ends),
also turns covered groups `cold`.

A workspace request (Files, Terminal, Git or an environment retry) to a group
still bound to a removed host answers `workspace_unavailable` (409), and Fork is
refused; a covered group answers `workspace_restoring` (409) until a turn
restores it. A `cold` group does not block **Forget** on its old host, and once
that host is gone, **Delete without archive** deletes it at once.

The next turn of any chat in a `cold` group can be claimed by any host that
advertises `shared-sandbox-v1` with archives enabled, except the one still
holding the group's container (container names carry no generation). The claim
moves the group and advances its generation (`restoring`), and the new host's
Sandbox Manager:

1. pulls the base image by digest if needed;
2. downloads the checkpoint version the receipt names and checks its size and
   SHA-256;
3. checks the archive (one image, every blob verified, every layer the base
   image's or in the archive) and rewrites `index.json` and `manifest.json`
   itself;
4. loads it, creates the container with the group's limits and network, and
   resumes each native session.

At most half of a host's slots restore at the same time, but at least one may. A
restore holds its slot for minutes before its turn starts, so without this limit
the restores after a lost host could take every slot of the hosts that are left.
A turn over the limit stays queued, and the host claims the next turn it can run.

Restores need no permission beyond the archive grant: the control plane signs
the restoring host's downloads. Downloads are
unnamed files in `AGENT_SANDBOX_ARCHIVE_STATE_DIR/checkpoint-spool`. The loaded
image,
`freeinference-checkpoint/<sandbox hash>:<checkpoint id>`, is removed with its
container.

A restore that fails before the group starts removes what it created (logging
`sandbox_create_cleanup_failed` or `sandbox_checkpoint_image_remove_failed` if it
cannot; `docker rm --volumes` or `docker image rm` clears the rest). The group
returns to `cold` and the turn to the queue without spending an attempt, and is
not claimed again for 30 seconds after its first failure, 5 minutes after its
second and 30 minutes after each later one. While another enrolled host reports
heartbeats, the host that just failed waits 5 minutes longer, so the others get
the group first. A host that still holds the group's older container keeps it
until the checkpoint is loaded, because the container can be the only good copy.
It removes the container before that only when it has checked the whole
checkpoint and Docker has no room to load it, and then loads it again. A host
whose archive state directory has no room for the download fails the restore
(`ArchiveNoSpace` in its log) and keeps the container.

Restores go on until one works. Only a checkpoint that is itself invalid ends
them. A host reports it invalid when S3 answers that the recorded object or
version no longer exists (`NoSuchKey`, `NoSuchVersion`), or when the size, digest
or content of what it downloaded is wrong. A host with a bad disk can find that
too, and so can every host while the store has a fault. The group is therefore
marked lost, and its queued turns fail, only in one of these cases:

- another host reported the same at least 30 minutes earlier;
- one host has reported it four times, and no other host is online;
- one host has reported it eight times over at least four hours. Other hosts are
  online then but did not take the group, for example because they are full.

A host's reports count until a day after its last one. Two short faults of the
store that lie days apart do not add up.

A restore that could read the checkpoint clears the earlier reports, also when it
then failed for another reason. Any other failure, such as a base image the host
cannot pull, a full disk, or a missing bucket, never marks a group lost. Neither
does an `AccessDenied` answer from S3. If the log of a failing host shows one,
check the [permissions of the control plane](#sandbox-archives): S3 also
answers that way for an object that no longer exists when the control plane may
not list the bucket.

**A lost sandbox can be restored again** while its checkpoint is recorded, for
example once a fault of the store has ended. Its page in the admin console then
offers **Restore from checkpoint**. The control plane asks S3 for the recorded
version of the object and refuses with the reason if S3 no longer has it, has
another size, or does not say. Otherwise the group returns to `cold`, its count
of failed restores and the hosts' reports are cleared, and the next message to
one of its chats restores it. Messages that failed when it was marked lost are
not sent again. A sandbox whose deletion is pending, archived or complete is
refused, and so is one whose chats are all deleted or have lost their context.
One whose deletion failed is not. The action is recorded in the audit
log as `agent.sandbox.restore_checkpoint`.

After the first failure the chat's owner reads under the waiting message that a
server could not restore the sandbox from its saved copy and that it is tried
again. The sandbox's page in the admin console shows the number of failed
restores and the host that tried last, whose log names the cause. After three
failures with a turn waiting, the queue monitor reports
[`sandbox_restore_failing`](deployment-reliability.md#detection-after-deployment)
and every admin page shows it.

The Sandbox Manager gives the load 12 minutes, including its wait for a capture
slot. The runner waits 15 minutes for the whole request, and counts a restore
without an answer by then as failed. A Stop during a restore ends the turn when
the Sandbox Manager answers.

A turn that was running when its host disappeared is not covered and ends as
LOST. A group created from a locally built image cannot move, so autoscaled hosts
should pull the published image (`AGENT_SANDBOX_IMAGE_PULL=true`, see
`ENVIRONMENT.md`). A host enrolled again after its groups moved cannot use them;
remove its old containers with the admin **Discard** action.

#### Environment installation snapshots

A new task whose environment has an install script can start from a saved
installation: a container after installation, without the repository's files,
stored like a checkpoint.

- **Requirements.** Archives and **Save restorable checkpoints** must be on.
- **Storage.** `cloud-agent/sandbox/env/v1/<sha256(owner)>/<snapshot id>.oci.tar`,
  under the checkpoint rules. The building host keeps the image as
  `freeinference-environment/<owner hash>:<snapshot id>`, and other hosts load it
  on first use after the same checks as a restore.
- **Building.** Only `prebuild` runs build snapshots, in disposable containers,
  never from a chat or a test. A prebuild runs only the install script, so a
  variable or Secret available only at run time never reaches a snapshot. One
  is queued when a new task had none, its lockfiles changed, the owner asked
  (**Prebuild again**, which first deletes the current snapshots), or an
  environment test passed, and only one per installation is queued or running
  at a time. Prebuilds use environment-run slots. A build whose install script
  initialises a submodule fails, since a snapshot keeps none of the repository
  and so not that submodule. After a failed build, tasks
  queue none for that installation for 6 hours, and a prebuild no host started
  within a day is failed.
- **Use.** A new group uses a snapshot only on a host whose sandbox image is the
  snapshot's base, when the setup fingerprint (an HMAC of the install script and
  setup-time variables, keyed by `AGENT_SOURCE_CONTROL_ENCRYPTION_KEY`) and the
  checkout's lockfiles match. Otherwise it installs in full; a snapshot never
  fails a turn. After a new sandbox image, each installation's next task
  therefore installs in full and queues a build on that image.
- **Lockfiles.** The tracked dependency manifests in any directory
  (`package-lock.json`, `pnpm-lock.yaml`, `yarn.lock`, `bun.lock`, `bun.lockb`,
  `uv.lock`, `poetry.lock`, `Pipfile.lock`, `requirements*.txt`, `Cargo.lock`,
  `go.sum`, `Gemfile.lock`, `composer.lock`), compared by Git object id. A
  checkout with more than 200 of them never uses a snapshot.
- **Failed loads.** A snapshot whose object does not match its record (size,
  SHA-256 or archive checks) is deleted. Any other failure to fetch or load one
  logs `environment_snapshot_unavailable` and leaves it on offer.
  The runner waits 15 minutes for a load, as for a restore. Without an answer
  the turn goes back to the queue. From its third attempt on it fails instead,
  whatever ended the attempts before.
- **Retention.** A newer snapshot, or a change to the install script or a
  setup-time variable or Secret, supersedes older ones, which are deleted after
  24 hours. A snapshot is not offered after 25 days, and is deleted after 7 days
  unused, when its environment is archived or deleted, or beyond 20 GiB of ready
  snapshots per owner. Each snapshot's row in `agent_environment_snapshots`
  keeps the reason it failed or was retired in `detail`.
- **Deletion.** Hosts poll `/v1/agent/worker/environment-snapshots/deletions`
  every 10 minutes and ask `/v1/agent/worker/environment-snapshots/retired`
  which local `freeinference-environment/*` images to drop. A deletion handed to
  a host is leased to it for 15 minutes, so no other host is handed it
  meanwhile, and only that host's confirmation closes it. Any other
  confirmation, such as one from a host whose lease ran out and whose deletion
  was handed on, is answered 409 `snapshot_deletion_not_held`; the host logs
  `environment_snapshot_deletion_not_held` and goes on. Without the optional
  delete permissions on the control plane's identity, the host logs
  `environment_snapshot_delete_failed` and
  retries; as a backstop, give the `cloud-agent/sandbox/env/` prefix a lifecycle
  rule that expires current versions after 30 days and noncurrent ones after 1
  day.
- **Preparation marker.** Installation writes
  `/var/lib/freeinference-broker/environment-setup-v1.json`, which the sandbox
  user cannot write. A container the host has no preparation receipt for, from a
  snapshot, restored from a checkpoint or kept through an update of the host,
  skips the install script when the marker's fingerprint matches. A script without
  a fingerprint, such as the `setup_script` a chat was started with, is skipped
  when the marker is that chat's own. Only a container from a snapshot then runs
  the optional update script (for steps that follow the source, such as code
  generation or migrations), before the start script, with setup-time variables
  and a 15-minute limit. A failed update stops the turn like a failed
  installation and can be retried.
- **Team environments.** A team environment's snapshot serves every active
  member and counts toward the quota of the member who queued it; only the
  team's owner and admins can delete or rebuild it.

#### Launch failures and queue order

If a turn process cannot start, or exits before taking delivery, the host
returns the turn with `POST /v1/agent/worker/jobs/<job>/release`, spending no
attempt; once the CLI has admitted the turn, release is refused, so a prompt
never runs twice. Consecutive launch failures pause claims with backoff and show
on the server's page. Run one runner container per host: scaling it would enroll
the host twice. The queue is global FIFO: the oldest turn a host may take starts
first, whoever owns it. [Running turns per user](#running-turns-per-user) can
limit how many turns one user runs at once.

The page of a turn that has not begun says why, and links to what causes it. The
page of a task says it for its newest turn. The answer comes from what a claim
reads, in the order a claim decides, and only the first cause that applies is
shown:

1. The server signing key is empty, so no turn starts.
2. The user may not use agents any more, and the turn will be cancelled.
3. A server gave the turn back before it began, for example because it had no
   disk space, or the control plane did, for example because GitHub gave it no
   credential.
4. An earlier turn of the same task has not ended.
5. The user is at their limit of running turns.
6. The turn's sandbox is only in its S3 checkpoint, and
   [archives](#sandbox-archives) are off or the last restore failed and the next
   one is not due.
7. Its server was removed, has no virtual machine isolation for a turn that needs
   it, is offline, has to be updated, is held by its lease or an operation, is not
   ready at its cloud provider, takes no new sandbox because its state there was
   not read in the last five minutes or not in full, takes no new turns, is not
   ready, is short of storage or memory, or is full. When several servers could run
   the turn and the same thing keeps all of them from it, the page says so of every
   server. Otherwise it names the one nearest to taking the turn.
8. Its sandbox was moved away from its server, which cannot take it back, and no
   other server could run the turn.
9. Its sandbox is being stopped, deleted, copied or restored for another chat.

A turn that a server has taken shows that it is starting, that its sandbox is
being restored, or that its user has to sign in to the agent first. Two causes
are not known to the page, which then shows only "Waiting": the limit on restores
at once, and a server that ran short of storage after its last heartbeat. The
answer is `wait` in `GET /v1/admin/agent/runs/<job>`, and in
`GET /v1/admin/agent/conversations/<thread>` for the newest turn.

#### Running turns per user

**Admin → Settings → Tasks → Running turns**
(`turns.max_running_per_user`) is how many turns of one user may run at the same
time. The default is `4`, and `0` sets no limit. It applies to every user
without a limit of their own (below), administrators included, and to every
turn: new chats, follow-ups, automatic goal rounds and Forks.

A user's turn over the limit stays queued, and other users' turns start ahead of
it. It is never refused or failed. When one of the user's running turns ends,
their oldest waiting turn that a host may take can start, usually at once and
within about five seconds when another host has to take it. A turn that is being
stopped, or that waits for an answer from its user, counts until it ends.

A change applies to the next claim, within about five seconds. Lowering the limit
stops nothing: the user's running turns finish, and none starts until fewer than
the new limit are running. CloudLab and Chameleon autoscaling counts only the
waiting turns the limit allows to start, so it adds no server for the others.
It gives a user's free places to their oldest waiting turns first, including
follow-ups that an existing server can start now.
Turns waiting for the limit raise no queue alert, and the time they wait for it
is in no [queue metric](deployment-reliability.md#metrics).

An administrator can give one account a limit of its own, on the account's page
in **Admin → Users** under **Limits**. It replaces the setting for that account,
whether it is higher or lower:

- **Same as every user** follows the setting, whatever it is changed to. A
  number typed over it is the account's own.
- An own limit is a number from 1 to 10,000. It holds even while the setting is
  `0`. **Use here too** goes back to the setting.
- An own `0` lifts the setting's limit. Where the setting is no limit already,
  **Keep for this user** makes that the account's own, whatever the setting
  becomes.

The change is in the audit log and applies to the next claim, as a change of the
setting does. A deleted account keeps its limit in case it is resumed; erasing
the account removes it.

Environment tests and prebuilds are not turns. They are not counted, and the
limit does not hold them back, although each uses a slot on its host.

#### Queued turns per user

**Admin → Settings → Tasks → Queued turns**
(`turns.max_queued_per_user`) is how many turns of one user, administrators
included, may wait to start at the same time. The default is `20`, and `0` sets
no limit. A change applies to the next turn created, within about five seconds.
Lowering the limit removes no waiting turn.

At the limit, a new chat, or a message that would start a turn at once, is
refused with `429` and the error type `queued_turn_limit`, and nothing is
created. The web app shows the reason and keeps the draft. Running turns do not
count. A turn that goes back to the queue because its host was lost counts, but
is not refused.

Work that starts without its owner waits instead:

- A message left waiting in a chat stays in line, unchanged, when its turn could
  start but its owner is at the limit. A message sent behind a running turn is
  accepted at the limit, for it is not a turn yet.
- A goal waits with its next automatic round. The wait uses none of the goal's
  retries and never pauses it. The owner's waiting message still goes before the
  round.

The control plane looks for work that can start every 30 seconds, and leaves out
the chats of owners at the limit, so that they never delay another owner's. Once
an owner has room, their waiting work starts in one of the next passes, as much
as there is room for: goals longest waiting first, and the messages of one chat
in order.

A Fork is never refused: it copies turns that have ended and queues none.

### The idle clock and safety watchdogs

`AGENT_CHAT_IDLE_TIMEOUT_S` (default **1800 seconds**) is a group's only
inactivity timeout. Once every member's activity has settled and no operation is
active, the container is stopped and its bridge removed (never `docker rm`); the
next acquire recreates the bridge and starts the same container. At startup,
sandbox manager reconciliation stops running orphans before readmitting work; a
group it cannot reconcile is logged as `shared_sandbox_reconcile_group_failed`
without affecting the others. Closing a terminal by hand counts as activity, and
a running container found with no attempt or deadline gets one fresh 30-minute
window. A terminal that cannot be closed no longer counts as activity: once the
container is idle, stopping it ends the terminal. A sandbox manager that
restarts while a terminal is open stops the container under it.

A host also stops containers itself, when it
[runs short of memory](#when-a-server-runs-short-of-memory) or is updated. The
control plane records such a stop at once when a heartbeat brings a receipt that
covers the group ([Restorable checkpoints](#restorable-checkpoints)). Without one,
it records the stop once heartbeats have reported the container stopped for 45
seconds, normally with the third, and nothing has used the sandbox meanwhile.

#### Lost attempt leases

Before a prompt reaches the CLI, the worker records its `job_id` as the
sandbox's admission receipt. If that attempt's lease then expires, the system
stops the activation, marks the context LOST and fails the job without retrying,
so no prompt or tool runs twice. Messages queued behind it fail too, and a new
follow-up gets `sandbox_context_lost`. The reaper waits at most 5 seconds per
member for the host's sandbox manager, so an unresponsive host does not hold up
other hosts.

#### Interrupted runs

A run can break off while its runner still holds the lease: the CLI or the
container was killed, the sandbox manager restarted, or a Stop or the time limit
found a CLI that no longer answered. The turn then fails, or ends as stopped, and
its prompt is never sent again. The chat keeps its session, and its next message
starts a new CLI on it, if the agent has saved a session, the container is the
same and the agent is Claude Code, Codex, OpenCode, Kilo or Pi. Otherwise the
context is LOST, and so it is when the three runs before were interrupted too, or
when the agent answers that it no longer has the session.

A chat's first run counts too, once the agent has written its prompt to the
session. The workspace and the setup script are ready by then. A session without
the prompt is not used, because most agents open one as a new, empty chat:

| Agent | The chat goes on if its first run broke off after |
| --- | --- |
| Claude Code | its first line. It writes the prompt a moment later. If it had not yet, it refuses the session at the next message, and the owner is told to start a new task |
| Codex | it reported the prompt as a finished item, before it calls the model |
| OpenCode, Kilo | it opened its first answer, before it calls the model |
| Pi | its first answer or tool call was complete |

The turn's detail contains `This run was interrupted.`, whatever ends the turn
after the report. An agent can go on in the sandbox when its sandbox manager
dies, and call the model again, until the manager is back: as it starts, it stops
every sandbox that still runs, and so ends the processes of all its chats. After
any other interruption, what the run started can go on until the next message,
which ends it first. The agent may lack that run's message or last steps. Waiting
messages are held, and a goal is paused. A later Fork of the chat is refused at a
message that the agent's own history does not tell apart.

#### Safety watchdogs

These guards add no idle states and do not stop a healthy group:

| Setting | Default | What it bounds |
| --- | --- | --- |
| `AGENT_TIMEOUT_S` | 7200 s | One agent turn, which is interrupted and fails. The chat goes on with the next message if the CLI ended the turn itself; otherwise it is an [interrupted run](#interrupted-runs) |
| `AGENT_TERMINAL_IDLE_TTL_SECONDS` | 30 min | A terminal whose client and process have gone quiet; in a retained chat, the earlier of this and the chat clock applies |
| `AGENT_TERMINAL_HARD_TTL_SECONDS` | 8 h | Any one terminal, however busy |
| `AGENT_RESIDENCY_TTL_S` | 1800 s | A member's ownership of its live process; losing it restarts the member and ends an unfinished activation as LOST |

No timeout removes chat data: a retained sandbox goes only by an administrator's
deletion or when its owner deletes every chat using it, so monitor Docker storage
separately. See [sandbox settings](configuration.md#sandbox-settings-from-the-admin-pages).

#### Resume, Fork, and pull requests

Every agent is claimable only after image, runtime and helper attestation.
A follow-up sends only the new prompt to the resident process, and recovery
resumes the pinned native session in a new process. Fork, which
Grok Build, Muse Code and Antigravity do not have, starts from any settled turn
with a persisted native ordinal and gets a copy of the files, and Edit &
rewind forks from the nearest earlier such boundary with the replacement text in
the composer. The UI shows context as `NEW`, `LIVE`, `RESTORED` or `LOST`.

A settled turn leaves its changes in the retained workspace; every follow-up
starts from the conversation's own base, so the Git view shows all its changes.
Pull requests the agent opens through [the GitHub relay](#the-github-relay) are
recorded in `agent_thread_pull_requests`: a job's `published_pr_url` is the first
its turn opened, and `workspace_pr_url` the conversation's newest. A Fork does
not inherit them, and a pull request opened on GitHub directly is not
recorded.
Admission checks free space only through the
[storage reserve](#how-full-is-the-sandbox-storage).

### Rolling deployment order

Downstream deployment automation runs the host and control-plane scripts; this
repository publishes neutral artifacts (see
[the release contract](../../deploy/release/README.md)). Deploy hosts and the
control plane from one commit. Each works with the other's previous release
while a host finishes its turns
([AGENTS.md §4](../../AGENTS.md#4-workflow)). The two tracks can run in
parallel behind an exact-SHA readiness fence.

#### Host and control-plane readiness

On a host, activation:

1. prepares the new sandbox and runner artifacts and proves Kata, before
   invalidating the ready marker;
2. stops the old runner gracefully, with no time limit: it stops claiming and
   waits for every admitted turn to finish, while the sandbox manager and
   tunnels stay up. A turn that only [waits for its owner to sign
   in](#bring-your-own-subscription) counts too, for up to 15 minutes;
3. replaces the sandbox manager and runner, runs the isolation, tunnel, runtime
   and Docker-root checks, records `.deployed-sha`, and only then publishes the
   `shared-sandbox-deployment:<sha>` capability.

The update stops every running sandbox and keeps its files. Every process in it ends,
including open terminals and each [command that an agent left in the
background](web-task-control.md#commands-left-in-the-background), such as a training run or a
development server. The update does not wait for these commands; the note under the
turn then says that the sandbox has stopped. A server that the control plane installed
is updated after every release. Tell the owners before you update one on which they run
long commands.

Meanwhile the control-plane deployment prepares its artifacts and runs
migrations. Before `compose up` replaces a running API, it waits for a heartbeat
newer than the start of its readiness check and reverse-probes every sandbox
manager eligible for new-chat placement, and every online host that still owns a
retained group. `SHARED_READY_TIMEOUT` (default 900 seconds) bounds that wait.
The claim route enforces the same capability: a pending runner registers and
heartbeats but does not poll, so a runner with a pending or failed marker takes
no work, even during a cold-start bootstrap.

A host the control plane installed (a managed server, or an attached SSH
server) is not waited for, because only the new control plane rolls it forward
([Compute resources](operations-compute.md)). If it owns a retained group, it
must send a fresh compatible heartbeat and answer its sandbox manager, and it
starts no new chats until it reports the target commit.

The sandbox manager of such a host may refuse the control plane's credential
while the host does not run the target commit, because the update gives it the new
one. On the target commit no update follows, so it has to accept the credential.

When the control plane installed every online host, none can prove the target commit first. The
check then passes once each of them that advertises `shared-sandbox-v1` has sent that heartbeat and
its sandbox manager has answered. In such a pool, a host you update yourself fails the check if it
is draining, does not advertise `shared-sandbox-v1`, or is offline and sent a heartbeat in the last
24 hours: its own activation may have failed. Bring it back, or [remove it](#removing-a-server) if
it is gone. Its records cannot be deleted while it holds sandboxes: revoke it then with `POST
/admin/agent/runner-hosts/<host>/remove?force=true&reason=gone` once it has been silent for 10
minutes, after which it no longer counts here ([what happens to its
sandboxes](#restoring-a-removed-hosts-sandboxes)). The deployment log names the hosts that were let
through and those that were not checked: hosts that have been silent for longer, removed hosts, and
hosts the control plane updates that are offline, draining or without `shared-sandbox-v1`. A pool
without an online host does not pass. Neither does placement pinned to a host the control plane
installed, unless a drained host proves the commit.

The deploy user writes `.shared-live-ready` in the deployment checkout; runners
mount only that file, read-only, at `/run/cloud-agent/shared-live-ready`. The
host script keeps its inode when changing `pending:<sha>` to `<sha>`, so mounts
see the change, and a partial write cannot advertise a target SHA.

#### Rollback compatibility

The deployment orchestrator runs separately from the target checkout (in GitHub
Actions, from the workflow commit). Before changing Docker state, it refuses a
target without the current `deploy/DEPLOY_PROTOCOL` or with an incompatible
value; the current protocol is `shared-live-exact-sha-v4`. For downstream
Actions triggered by `workflow_run`, the workflow comes from that repository's
default branch: update the orchestrator there before relying on a new fence,
and do not dispatch an older workflow during the rollout.

Database changes are expand-first. Never downgrade columns under a running new
API: roll code back to a schema-compatible commit first, and treat any later
contract migration as a separate reviewed operation.

The orchestrator must reject a control-plane recipe without
`AGENT_DEPLOY_DRAIN_FENCE_V2`. Every host has a `drain_fence_epoch` that rotates
on each change to its status, credential, fence or compute node. Acquiring or
transferring a fence
must present it with the expected owner token, and a database trigger enforces
the rotation and refuses to delete a host with an active fence. A host that went
`offline` and comes back keeps its inactive receipt, and delayed requests stay
fenced.

Inspect fence state before a rollback or recovery:

```sql
SELECT host, status, slots_used, drain_fence_token,
       drain_fence_status_before, drain_fence_active, drain_fence_epoch
FROM agent_runner_hosts
WHERE drain_fence_token IS NOT NULL;
```

If an active fence is abandoned, use the control plane's token-conditional
release (or the audited force override). If that is
impossible, stop the control plane and every deployment workflow, and clear one
host's fence in a transaction that checks its token, epoch and `slots_used = 0`:

```sql
BEGIN;
SELECT host, status, slots_used, drain_fence_token, drain_fence_active,
       drain_fence_epoch
FROM agent_runner_hosts
WHERE host = '<exact-host>'
FOR UPDATE;

UPDATE agent_runner_hosts
SET status = 'online',
    drain_fence_token = NULL,
    drain_fence_status_before = NULL,
    drain_fence_active = FALSE
WHERE host = '<exact-host>'
  AND status = 'draining'
  AND slots_used = 0
  AND drain_fence_token = '<expected-token>'::uuid
  AND drain_fence_epoch = '<expected-epoch>'::uuid
  AND drain_fence_active
RETURNING host, drain_fence_epoch;
COMMIT;
```

Require exactly one returned row. The returned epoch is the newly rotated value;
do not assign it yourself. To clear only an inactive receipt, use the same host,
token and epoch predicates with `NOT drain_fence_active`, and change the status
only when the recovery requires it. Never bulk-clear fence fields. If the owner,
token or epoch is uncertain, leave the host draining and restore the control
plane.

#### Cold starts and failed deployments

On failure, the existing control plane keeps running and the deploy stops for
repair. On a true cold start, with neither the API nor the MCP relay running,
the host cannot complete its readiness probes, so after migration the control
script starts only the missing services. A failed gate stops only the services
that invocation started, and web does not start until the exact-SHA fence
succeeds. A later API or web probe failure leaves the new stack running for
diagnosis but does not write `.deployed-sha`.

### Applying migrations that are not backwards-compatible

`deploy.sh` migrates before replacing the API, so each migration must stay
compatible with the running version until the replacement, and most do. When
the [upgrade notes](upgrade-notes.md) say a migration needs stopped writers,
apply it as follows.

The runner holds no database connection (its heartbeats are HTTP calls to the
control plane), so stopping the control plane, the MCP, model and GitHub relays
and the web tier leaves the database with no writer. The `psql` commands below run
in the bundled Postgres container against its `POSTGRES_DB`, the database
`AGENT_POSTGRES_DB` names, which must be the one `AGENT_DATABASE_URL` uses
([database settings](../../ENVIRONMENT.md#database)).

1. Drain each online host with
   [`host_fence`](deployment-reliability.md#reaching-the-fence-without-a-credential):

   ```bash
   docker exec cloudagent-control-plane-1 \
     python -m cloud_agent.deployment.host_fence snapshot
   docker exec -i cloudagent-control-plane-1 \
     python -m cloud_agent.deployment.host_fence drain <host> < acquire.json
   ```

   `acquire.json` holds the host's `drain_fence_token` (or `null`) and
   `drain_fence_epoch` from the snapshot as `expected_fence_token` and
   `expected_fence_epoch`, and a new UUID as `fence_token`. Keep each host's
   `fence_token` for step 4. The command is refused for a host an operator already
   drained: leave it as it is, and leave it out of step 4.

   Then wait for both counts to reach zero; neither can settle once the writers
   stop:

   ```bash
   docker exec -i cloudagent-postgres-1 sh -c 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At' <<'SQL'
   SELECT count(*) FROM agent_attempts WHERE status = 'running';
   SELECT count(*) FROM agent_session_forks WHERE state IN ('preparing', 'materialized');
   SQL
   ```

   A fork still `preparing` or `materialized` is one its coordinator has not
   finished, and the reaper that settles it runs inside the API. A stale
   `preparing` operation fails after the stall window (15 minutes by default).

2. Stop the writers:

   ```bash
   docker stop cloudagent-control-plane-1 cloudagent-mcp-relay-1 \
     cloudagent-model-relay-1 cloudagent-web-1
   ```

   With the `github-relay` profile, stop `cloudagent-github-relay-1` too.

3. From the deploy root, with the target commit checked out, build and run the
   target's `migrate` image while nothing writes:

   ```bash
   export AGENT_DEPLOYMENT_SHA="$(git rev-parse HEAD)"
   # `keys` builds the control-plane image that `migrate` runs.
   docker compose -p cloudagent $([ -f .env ] && echo --env-file .env) \
     -f deploy/control-plane/docker-compose.yml build keys
   docker compose -p cloudagent $([ -f .env ] && echo --env-file .env) \
     -f deploy/control-plane/docker-compose.yml run --rm --no-deps migrate
   ```

4. Undrain each host drained in step 1, then deploy the target commit as usual.
   `release.json` holds that host's `fence_token` alone. The control plane is
   stopped, so the command runs in a one-off container of the image step 3 built.
   The deployment's migration is now a no-op, and readiness can see a host that
   may claim:

   ```bash
   docker compose -p cloudagent $([ -f .env ] && echo --env-file .env) \
     -f deploy/control-plane/docker-compose.yml run --rm --no-deps -T control-plane \
     python -m cloud_agent.deployment.host_fence undrain <host> < release.json
   deploy/control-plane/deploy.sh "${AGENT_DEPLOYMENT_SHA}"
   ```

### Retained Docker storage on a host

Retained chat state lives in each container's Docker writable layer, and with
the containerd image store the images live beside it under containerd. For
durable same-host operation, put both stores on a mounted data disk and leave the
daemon paths at their defaults: `docker info` must report
`DockerRootDir=/var/lib/docker`, and `AGENT_RETAINED_DOCKER_DATA_ROOT` stays
`/var/lib/docker`. A custom `data-root`, `graph` or containerd `root` is refused
before the host starts.

Automatic SSH bootstrap sets this up from the server's
[sandbox storage path](operations-compute.md#sandbox-storage-path). On a manual
host, with `<disk>` an existing writable mount (for example
`/scratch/hybridInference-cloud-agent/sandbox`):

1. Bind the two stores:

   ```text
   <disk>/docker      bind -> /var/lib/docker
   <disk>/containerd  bind -> /var/lib/containerd
   ```

2. Persist the binds in `/etc/fstab`:

   ```text
   <disk>/docker /var/lib/docker none bind,nofail,x-systemd.requires-mounts-for=<disk> 0 0
   <disk>/containerd /var/lib/containerd none bind,nofail,x-systemd.requires-mounts-for=<disk> 0 0
   ```

3. Give each daemon a drop-in,
   `/etc/systemd/system/docker.service.d/cloud-agent-storage.conf` and
   `/etc/systemd/system/containerd.service.d/cloud-agent-storage.conf` (naming
   `/var/lib/containerd` instead), and run `systemctl daemon-reload`, so that a
   missing disk keeps the daemon stopped instead of opening an empty store:

   ```ini
   [Unit]
   RequiresMountsFor=<disk> /var/lib/docker
   ```

To move a store that already has data, copy it while the daemons run, stop Docker
and containerd, and copy again with `--delete` until the copy exits 0. Move the
old directories aside, create empty mount points, bind-mount and start the
daemons; do not point `daemon.json` at the new path. Containers with
`restart=no` must be started by hand. Delete the old copies only after a reboot
comes back on the binds.

The sandbox manager refuses an `AGENT_RETAINED_DOCKER_DATA_ROOT` that differs
from the daemon's `DockerRootDir`, but cannot check the mount itself without a
host-root mount, so the `RequiresMountsFor=` drop-ins are the mount check.

- Do not bind `<disk>`, `/var/lib/docker`, `/var/lib/containerd`, `/workspace` or
  `/agent-state` into the sandbox manager or a sandbox.
- Do not run `docker system prune`, container TTL cleanup, `docker rm` or image
  garbage collection against `org.freeinference.chat-sandbox=true` objects;
  operate on them through Docker (`docker inspect`, `docker exec`, `docker cp`)
  and the sandbox manager, not by walking overlay directories. To free space,
  [remove the images of earlier releases](#removing-the-images-of-earlier-releases).
- Back up or move the stores only with both daemons stopped, preserving
  ownership, hard links, extended attributes and sparse files.

With the binds in place, `docker stop` and `docker start` survive restarts of
every service and of the host. Another host can continue a group only from its
[restorable checkpoint](#restoring-a-removed-hosts-sandboxes). A missed
heartbeat or an unreachable sandbox manager does not prove the state is gone:
keep the chat pinned, recover or re-enroll the same named host, and reconcile its
container. Only an inspection on the owning daemon may mark the context `LOST`;
never create a blank replacement elsewhere.

### How full is the sandbox storage?

**Storage** on a server's page shows how much of the filesystem holding
the sandbox writable layers is in use, in `df` terms. It covers the filesystem,
not one chat; a stopped container still holds its repository, dependencies,
changes and native session there. The same reading feeds
**Free disk to keep** (default 5120 MiB): below it, the runner
claims only turns of sandboxes the host already holds. New chats and restores
from a checkpoint stay queued for another host. The server's page gives the reason
until the host reports enough room again, and the host logs
`agent_host_storage_low` and `agent_host_storage_recovered`. Free Docker storage
or lower the reserve to allow new sandboxes
([sandbox settings](configuration.md#sandbox-settings-from-the-admin-pages)).

When only hosts below their reserve could run a waiting turn, its owner reads that
the servers are short of storage or memory, and the queue monitor reports
[`queued_without_storage`](deployment-reliability.md#detection-after-deployment). An
[auto-scaling pool](operations-compute.md#when-the-auto-scaling-pool-grows) then
adds a server, unless one of its servers was below the reserve before its first
turn. A test of a repository's environment does not look at the reserve: a host
below it still runs one, and the test can fail when the disk fills up. A host whose
file system does not answer for a minute claims nothing, and the server's page says so.

#### What the reading measures

A runner shares the sandboxes' Docker daemon and storage driver, so
`os.statvfs("/")` inside it describes the writable layers' filesystem. `used` is
`total - free`, `available` is what an unprivileged writer may still use, and the
percentage is over `used + available`, so free blocks reserved for root are in
neither.

#### Attesting the storage topology

A project quota (`overlay2.size`, or `--storage-opt size=` on XFS) would make
`statfs` report the quota instead of the disk. `sandbox_host.sh` therefore
compares the runner's numbers with `df` of the **mount root** of the upper
directory's filesystem, and writes its verdict to `.storage-probe/verdict.json`
beside `.shared-live-ready`. The mount root's size must equal the runner's
`total_bytes` exactly; a size mismatch with `df <upperdir>`, or `overlay2.size`
in `daemon.json` or on the `dockerd` command line, gives `unsupported`. When a
non-root deployment user cannot traverse Docker's snapshot directories, a
locked-down temporary helper (no network, capabilities or Docker socket) reads
the two directories through read-only binds; it needs **Docker 25 or newer on the
host**, and older Docker reports `unverified`.

Each runner rereads the verdict on every sample and publishes a number only for
its own upper directory with a matching size; otherwise the column shows
`unverified` or `unsupported`. A rebuilt container gets a new upper directory, so
an old verdict stops applying by itself.

#### Refreshing or disabling the metric

Compose binds `.storage-probe/` read-only at `/run/cloud-agent/storage-probe`;
keep the directory. Deleting `verdict.json` reports `unverified` until
`sandbox_host.sh check` recreates it.
**Storage verification never blocks a deployment**: failures are warnings.

```bash
# Re-run the checks without redeploying — this also refreshes the verdict.
deploy/host/sandbox_host.sh check

# Turn the metric off entirely (the rollback). The `.env` is the deploy
# checkout root's, beside `.deployed-sha`, which is where every reader looks.
echo 'AGENT_HOST_STORAGE_PROBE=off' >> .env
deploy/host/sandbox_host.sh up
```

The `up` is required, because a container's environment is fixed when it is
created. The variable takes only `overlay_root` or `off`.

#### Measurement limits

The reading is block space: `available` does not promise that a container can
write (inodes, quotas and read-only remounts still fail), it includes every other
writer on the filesystem, and it does not predict how many more sandboxes fit.
Rootless, remote-Docker, btrfs, ZFS and devicemapper hosts report `unsupported`,
and Docker Desktop shows `unverified`.

### When a server runs short of memory

An idle sandbox keeps its memory until its idle timeout. When less than 3 GiB is
left, the sandbox manager stops idle sandboxes early, the longest idle first and
one at a time, until 4 GiB is free. A start that finds less than 2 GiB does it
first, until 3 GiB is free. A stopped sandbox keeps its files and session and starts
again with the next message. A sandbox with an open terminal or sign-in, or with
a command that a turn left in the background, is not stopped early. One used in the
last two minutes is stopped only for a start that finds no older one, and one with
services from its environment's start script only after all others. The sandbox
manager logs each stop as `shared_chat_stopped_for_memory`.

A stop that returns no memory is logged as `shared_chat_memory_not_returned`.
After two in a row something else on the server holds the memory, and early stops
pause: for 30 seconds, then twice as long after each further one, up to ten
minutes, or one minute if a start needs the room. A pause ends early when the
free memory falls further.

If less than 2 GiB is left all the same, the runner takes no new sandbox until
3 GiB is free, as it does below the storage reserve. The server's page gives the
reason, and the host logs `agent_host_memory_low` and
`agent_host_memory_recovered`. Where the memory is smaller than 8 GiB, these
amounts shrink in proportion.

Under Kata a second pool counts as well: the guests' memory is a file in the
host's `/dev/shm`, a tmpfs that holds half the memory by default, and a guest
that needs more than is left there dies. Host Compose mounts an empty directory of
the host's `/dev/shm` read-only at `/run/host-metrics/shm` to read its free space.
A figure that cannot be read stops and refuses nothing.

### Removing the images of earlier releases

Nothing removes the images of earlier releases, so each release leaves the disk
of both machines a little fuller. This command lists the images of Cloud Agent
on a machine and whether a container uses them. It removes nothing.

```bash
containers="$(docker ps --all --quiet)" &&
used="$(xargs -r docker inspect --type container --format '{{.Image}}' <<< "$containers")" &&
images="$(docker image ls --all --no-trunc \
  --filter label=io.hybridinference.artifact.role \
  --format '{{.ID}}|{{.CreatedAt}}|{{.Size}}|{{.Repository}}|{{.Tag}}|{{.Digest}}')" &&
USED="$used" awk -F '|' '
  BEGIN { printf "%-6s  %-12s  %-29s  %8s  %s\n", "IN USE", "ID", "CREATED", "SIZE", "IMAGE" }
  NF {
    id = $1; sub(/^sha256:/, "", id)
    printf "%-6s  %-12s  %-29s  %8s  %s\n", index(ENVIRON["USED"], $1) ? "yes" : "no",
      substr(id, 1, 12), $2, $3, $4 ($5 == "<none>" && $6 != "<none>" ? "@" $6 : ":" $5)
  }' <<< "$images"
```

Stopped containers and ones that were only created count as use. Do not go by the
creation time alone: images with the same time may be of different releases.

- **Keep** the images in use and, for each deployment on the machine, those of the
  release it runs and of the release you would go back to. Compare the tags or digests
  to tell which those are. On a host they include the image `AGENT_SANDBOX_IMAGE`
  names: new sandboxes start from it, even when no container uses it at the moment.
- **Leave** an image with `-agent-runtime-` in its repository's name. It is an agent
  version that the runner downloaded, and new chats need it although no container
  uses it. Leave those with `-checkpoint/` or `-environment/` in the name too. The
  host removes all of these itself.
- **Remove** others by ID with `docker image rm <ID>...`, and not while a deployment
  runs. Never add `--force`: without it, Docker refuses an image that a container
  uses.
- A cold sandbox's base image is pulled again when the sandbox is restored. Remove an
  old sandbox image only if it is still in the registry.

### Which machine runs the jobs

**Admin → Servers** lists every enrolled execution environment with
authenticated heartbeats, grouped by the physical server it reported. Each server
has a page of its own, with its load, settings, lease and history. Over the list are
the servers online, the turns running and the sandboxes of all servers together, and
what auto-scaling does. The list draws
a server as a dial: around it a segment for each turn it runs at once, lit where one
runs (one unbroken arc from 37 turns), and inside it an arc for CPU and one for memory, amber from 80%. A server of several
machines adds up their turns and shows the highest CPU and memory among them, with each
machine and its own figures beside the dial. **Table** shows
the same servers in rows, and the choice is kept in the browser. A server that has not
reported for 90 seconds is **Offline**; one that is paused, updated or being removed stays so
and says how long it has been silent. One that is up and refuses new sandboxes, as while it is
short of storage or memory, is **Not accepting new sandboxes**, and its own page says why. The menu of a server
pauses it or puts it back to work, sends new sandboxes to it, releases it or removes it, as
its own page does. The
**New sandbox location** selector over the list, which is **Start on** in **Admin →
Settings → Sandboxes**, picks where a chat with no sandbox is
created; the default, **Any server**, offers it first to the waiting server with
the most CPUs for each turn it would run, and then to the others
([how](deployment-reliability.md#empty-queue-waits-and-ci-evidence)).
Once a group exists, only its owning host can claim its turns. Runners pull work,
so placement is enforced when a runner claims a job:

- **The switch is neither preemptive nor a drain.** The new host starts claiming
  chats that have no sandbox yet. Jobs running on the old host finish, holding
  their leases, and existing chats stay pinned to the host that holds their
  writable layer. A group moves only from a covering checkpoint, after its host
  is removed, terminates or moves out
  ([restoring a removed host's sandboxes](#restoring-a-removed-hosts-sandboxes)).
- **An unenrolled runner cannot claim.** The control plane derives the host from
  its persisted credential, so a name in a request cannot impersonate a pinned
  machine. `AGENT_ENROLL_TOKEN` is bound to the chosen host name and redeemed
  once; replicas then share the persisted credential.
- **There is no storage failover.** If the selected host stops, new chats wait
  rather than starting elsewhere, and existing chats wait for their own host.
  The admin page warns when the selected host has not polled recently, but the
  signals that count are its heartbeat and its sandbox manager probe.

A second machine needs more than this switch: it needs the tunnels described
next and everything in
[§0 above](#0-the-sandbox-network-needs-its-host-rules-a-resolver-and-its-relay).
Preflight refuses on that machine at startup, rather than failing jobs at their
first model or MCP call.

### Running runners on another machine

A sandbox's group bridge reaches the public internet only on TCP 80/443, and the
host rules refuse private addresses except the group's fixed MCP relay: an SSH
tunnel that lifecycle code finds on the relay network and attaches to each
group's bridge. A separate control-plane tunnel is visible only to the runner:

```text
runner host                                      service host(s)
┌──────────────────────────────────────┐
│ [sandbox, its own group bridge]      │
│   ├→ mcp-tunnel ─────────────────────┼──ssh──→ MCP-only :8001
│   └→ host rules and NAT ─────────────┼────────→ public IPv4, TCP 80/443 only
│                                      │          (the owner's model provider)
│                                      │
│ [runner, internal network]           │
│   └→ control-plane-tunnel ───────────┼──ssh──→ control API :8000
└──────────────────────────────────────┘
```

Each tunnel is a relay, not a proxy (no CONNECT, no caller-chosen destination),
so nothing a sandbox sends can widen either route. The control-plane tunnel never
joins a group bridge, and its address on the runner's network is a private one
that the host rules refuse from every group. The tunnels use SSH so that each
service keeps listening on loopback; binding them to a shared network would put
scoped MCP tokens and host credentials there in cleartext.

```bash
deploy/host/sandbox_host.sh up       # relays, sandbox manager and the runner
deploy/host/sandbox_host.sh check    # probe relays and runner/Sandbox Manager paths
deploy/host/sandbox_host.sh status
deploy/host/sandbox_host.sh down
```

`deploy/host/docker-compose.sandbox.yml` holds the runner, the sandbox manager
and its archive relay ([Archive requests](#archive-requests)), the tunnels
(MCP, control plane, model, and GitHub with the `github-relay` profile) and two
networks: the stack's own network and the route-less relay network.

| Variable | Notes |
| --- | --- |
| `AGENT_MCP_TUNNEL_*` | The MCP-only relay's destination and SSH material; remote default `127.0.0.1:8001`. Do not point it at the full control API on 8000 |
| `AGENT_CONTROL_PLANE_TUNNEL_*` | The runner-only control API relay; remote default `127.0.0.1:8000`. It never joins a sandbox network |
| `AGENT_*_TUNNEL_SSH_KEY` | Private key, mounted read-only. Each relay has its own key and its own account on the far machine, restricted as [described below](#authorizing-the-tunnels-on-the-far-machines) |
| `AGENT_*_TUNNEL_SSH_KNOWN_HOSTS` | Required host-key file for each relay. Host checking cannot be turned off: an unverified hop would hand scoped tokens to whatever answers there |
| `AGENT_MCP_HOSTNAME` | The name a sandbox resolves on its group bridge, `agent-mcp` by default. A relay named by IP address is refused at startup |
| `AGENT_CONTROL_PLANE_HOSTNAME` | The runner-only control relay's name, `agent-control-plane` by default |

Generate the known-hosts entry, and compare its key fingerprint with a trusted
record for the service host:

```bash
ssh-keyscan -p 22 "<control-plane-host>" > /etc/agent-tunnel/known_hosts
```

#### Authorizing the tunnels on the far machines

Prefer **Admin → Settings → Servers → Server setup → Prepare** ([compute
runbook](operations-compute.md#automatic-setup)). It creates the accounts below,
writes and reads back their sshd policy, refuses an existing policy that would
widen it, and keeps the reverse sandbox manager ports on the Docker bridge with
a firewall table of its own. Authorize a tunnel by hand only when that is not
available, and then reproduce exactly what it generates.

Give each relay its own account with no shell on the control-plane machine. Each
account's `authorized_keys` holds one line:

```text
# control-plane machine, MCP account
command="",restrict,port-forwarding,permitopen="127.0.0.1:8001" ssh-ed25519 AAAA... mcp
# control-plane machine, control account
command="",restrict,port-forwarding,permitopen="127.0.0.1:8000",permitlisten="172.24.0.1:18092" ssh-ed25519 AAAA... control
```

`port-forwarding` re-enables remote (`-R`) as well as local forwarding, and
`permitopen` limits only the local destination, so on its own any of these keys
could open listeners on the far machine. The control key's `permitlisten`
therefore names its single reverse listener: the control-plane machine's Docker
bridge gateway and this host's `AGENT_SANDBOX_MANAGER_REVERSE_PORT`. Each account
also gets its `Match User` block from
[`deploy/host/sshd-tunnels.conf.example`](../../deploy/host/sshd-tunnels.conf.example).
The relay blocks (MCP, model and GitHub) set `AllowTcpForwarding local`,
`AllowStreamLocalForwarding no` and `PermitListen none`; the control block
allows its one `PermitListen` with `GatewayPorts clientspecified`. Every block
sets `ClientAliveInterval 15` and `ClientAliveCountMax 3`: sshd then ends the
session of a host it has lost within about a minute, and the host's next tunnel
can take the reverse port again.
Install the blocks before any other `Match` block that could apply to these
accounts, run `sshd -t`, and confirm each account with
`sshd -T -C user=<account>,host=localhost,addr=127.0.0.1` before reloading sshd.

Then run `sandbox_host.sh check` from the host checkout. Sandbox-runtime
containers on the relay network must get HTTP 200 from MCP `/healthz`, and the
live runner must pass full sandbox preflight (host table read-back included) and
reach the sandbox manager and the control plane. Requests from the host shell do
not exercise these paths. Once it is up, the machine appears in
**Admin → Servers** and can be selected there.

#### The way back: the control plane reaching this host's sandbox manager

File listings, terminal traffic and `git status` go from the control plane to
the sandbox manager beside the Docker daemon that holds the workspace, at the
address the host reported at enrollment. The integrated local stack shares a
network (`http://sandbox-manager:8092`); the standalone host stack does not, even
on the same machine as the control plane. An unreachable sandbox manager answers
**503**, including on `terminals/suspend` during normal execution, so verify the
route before admitting jobs.

The control plane's machine usually cannot reach this host, so the route rides
the connection this host already opens: a reverse forward on the control-plane
tunnel.

```text
  runner host                                control plane host
┌──────────────────────────┐              ┌──────────────────────────┐
│ sandbox-manager         │◀─── -R ──────│ 172.24.0.1:18092         │
│        :8092             │              │  (docker bridge gateway) │
│                          │              │        ▲                 │
│ control-plane-tunnel ────┼──── ssh ────▶│        │ control-plane   │
└──────────────────────────┘              └────────┴─────────────────┘
```

Set all three of these; an advertise URL with no tunnel behind it gives the same
503:

| Variable | Value |
| --- | --- |
| `AGENT_SANDBOX_MANAGER_REVERSE_BIND` | The **control plane host's Docker bridge gateway**. Not `127.0.0.1`, which its containers cannot see, and not `0.0.0.0`, which publishes the sandbox manager to that machine's whole network behind one token. Find it with `docker network inspect <net> --format '{{range .IPAM.Config}}{{.Gateway}}{{end}}'` |
| `AGENT_SANDBOX_MANAGER_REVERSE_PORT` | A free port on that host |
| `AGENT_SANDBOX_MANAGER_ADVERTISE_URL` | `http://<bind>:<port>`: what the runner reports, and what the control plane dials |

The control-plane machine's sshd must apply `GatewayPorts clientspecified` to the
control account, as its block in
[`deploy/host/sshd-tunnels.conf.example`](../../deploy/host/sshd-tunnels.conf.example)
does, with that account's `PermitListen` and the key's `permitlisten` naming this
exact address and port. Never set it to `yes`: sshd then binds every remote
forward to the wildcard address, whatever the client asked for, and still
reports success, so each host's sandbox manager is published on all of that
machine's interfaces behind one token. With the default, `no`, sshd binds
the forward to loopback, where the control plane's containers cannot reach it. A
listener that sshd refuses outright (a port in use, or one `PermitListen` does
not allow) makes ssh exit under `ExitOnForwardFailure` and the container restart;
the two wrong settings do not. On that machine, confirm with `ss -ltn` that the
port listens on the bridge address and nowhere else.

The bind address alone does not keep the LAN out, because Linux accepts a packet
for any local address on any interface. Automatic setup keeps the reverse ports
it assigns on the bridge itself
([compute runbook](operations-compute.md#automatic-setup)). Limit a reverse port
you assign by hand in that machine's firewall to its Docker bridge interface.
Find the interface with `ip -o -4 addr show to <bind>`, then add a rule for each
reverse port (or the range you assign), for example:

```bash
iptables -I INPUT -p tcp --dport 18092 ! -i br-0123456789ab -j DROP
```

Persist the rule the way that machine persists its firewall. Then check from
inside the control-plane container:

```bash
docker exec "<control-plane-container>" \
  python -c "import urllib.request; print(urllib.request.urlopen('http://<bind>:<port>/health', timeout=5).status)"
```

**HTTP 401 proves the route works**: the sandbox manager refuses the
unauthenticated request, and `urllib` reports that as an HTTPError. A DNS error
or a timeout means the route failed.

### Notes on this topology

- **The runner is not the control-plane image.** It builds from
  `Dockerfile.agent-runner`, which adds a Docker client and `git`. A runner
  built from the control-plane image fails preflight on every host.
- **There is no host worktree mapping.** For the first turn, the runner fetches
  the requested commit into a temporary directory, removes all repository
  credentials, normalizes ownership in a tar stream, imports it into
  `/workspace` in the retained container, and deletes the temporary clone.
  Everything after that stays in the container's writable layer.
- **The Docker socket is the host's authority.** The runner and the sandbox
  manager can create, start, stop, inspect and exec in chat containers, so keep
  those services away from users; their Unix UID matters less. The security
  boundary is the retained sandbox (Kata for untrusted multi-tenant work, plain
  Docker only for trusted repositories), not a host bind mount or a per-turn
  container.

### The sandbox network

Each sandbox group (setup, the agent and every Fork sibling) gets one routable
Docker bridge, a `/29` from `AGENT_EGRESS_CHAT_NETWORK_POOL`, and there is no
other network to select
([AGENTS.md §7](../../AGENTS.md#the-sandbox-network)). The
bridge's host interface is named with this deployment's prefix: `ca` and five
hex digits derived from `AGENT_SANDBOX_NAMESPACE`, then eight derived from the
group. Docker routes and masquerades the bridge, and this deployment's host
nftables tables decide what it reaches.

A chat's install script, its environment's or the `setup_script` sent when the
chat was created, runs inside the retained container before the first Agent CLI
turn, on the same network the agent gets afterwards. It runs again when a
repeated first turn checks out the repository anew, because that empties
`/workspace`. Its files persist in the container's writable layer, and a new
task has them only when it starts from an
[installation snapshot](#environment-installation-snapshots). Package managers
reach public registries directly over HTTPS, with no proxy to configure.
Anything that needs another port, such as Git over SSH, is refused, except an
owner's own checked [SSH servers](#ssh-servers) in the chats that enabled them.
The sandbox runs unprivileged, so `apt install` does not work; use `pip --user`,
a virtualenv or `npm ci`.

New chats can select up to eight runtime plugins (**+ → Plugins**, or the create
request's `plugins` field); follow-ups keep them and Fork copies them. Claude
Code and Codex take entries such as
`{"plugin": "review@example", "marketplace": "example/plugins"}`, from a GitHub
repository or a credential-free public HTTPS source (a Git repository for
Codex). pi, OpenCode and Kilo take npm entries such as
`{"plugin": "@example/plugin@1.2.3"}`. Ranges, tags, local paths, install
commands and credentials in source URLs are refused. Plugins install during
member initialization, before the CLI accepts a prompt, under the member's own
identity and network. An error or timeout fails startup with a short
diagnostic, and a successful install is kept across restarts.

#### What it allows and refuses

Allowed:

- public IPv4 on TCP 80 and 443: curl, Python HTTP clients, pip, npm, Git over
  HTTPS;
- the resolver in `AGENT_EGRESS_DNS_SERVER`, on TCP and UDP 53. It is checked
  before the protected ranges, so a resolver on a private address or on this
  host works, on port 53 only;
- the group's own MCP relay, by exact bridge, address and port;
- the model relay, the same way, on a host configured with one
  ([Provided models](#provided-models));
- the GitHub relay's tunnel, the same way, on a host configured with it:
  `github.com` and `api.github.com` resolve to it on every bridge, on port 443
  ([The GitHub relay](#the-github-relay));
- the exact public IPv4 address and port of each SSH server the group's owner
  registered, checked and enabled for one of its chats (the `ssh_targets` set).
  It is checked after the protected ranges, so a protected address stays
  refused ([SSH servers](#ssh-servers)).

Refused:

- every address of this host, the bridge's own gateway included, except the
  resolver when it runs here;
- every IPv4 address that is not ordinary public unicast: `0.0.0.0/8`,
  `10.0.0.0/8`, `100.64.0.0/10`, `127.0.0.0/8`, `169.254.0.0/16` (cloud metadata
  among them), `172.16.0.0/12`, `192.0.0.0/24`, `192.0.2.0/24`,
  `192.88.99.0/24`, `192.168.0.0/16`, `198.18.0.0/15`, `198.51.100.0/24`,
  `203.0.113.0/24`, `224.0.0.0/4` and `240.0.0.0/4`, plus Azure's WireServer
  `168.63.129.16` and whatever `AGENT_EGRESS_PROTECTED_CIDRS` adds, on any port;
- other groups, of this deployment or another;
- every other port and protocol: UDP 443 (QUIC), ping, all IPv6;
- connections started from outside. A reply is accepted only for a connection
  the group opened, and one from a protected address is dropped even then.

The rules judge the address a packet is sent to, so a name that resolves (or is
rebound) to a private address is refused like the address itself. Most refusals
are answered at once with a TCP reset or an ICMP "administratively prohibited",
so a blocked request fails immediately instead of timing out; IPv6 is dropped
silently.

**What it does not promise.** TCP 80/443 is a port rule: nothing inspects the
traffic, so DNS over HTTPS or a tunnel on those ports is not prevented. Nothing
stops a sandbox from sending the repository, its own short-lived tokens or its
owner's provider key to a public host, and the platform's own public addresses
may be reachable.

#### MCP prerequisite and accepted owner-key exposure

The main API does not mount the tool-call router, so the MCP tunnel must point
at port 8001 (see [MCP servers](#mcp-servers)).

The member's CLI holds its owner's provider key for the turn it runs (see
[owner model connections](#owner-model-connections)), and code or instructions
a task meets may cause that key to leave the sandbox. This is accepted: calls
made with it spend the owner's own quota and grant no other user's identity, MCP
tools or platform-management rights. The owner revokes the key at the provider;
deleting the connection here does not revoke it upstream. Accepting this waives
none of the other gates: Kata and network acceptance, member isolation and the
restrictions on long-lived credentials still apply.

#### The host tables

The rules are two nftables tables of this deployment's: an `inet` table for
routed traffic (to the internet, the host, another bridge) and a `bridge` table
for frames between a sandbox and its relays on the same bridge. Both are named
`cloud_agent_ca` plus the first five hex digits of the SHA-256 of
`AGENT_SANDBOX_NAMESPACE`, which on a host stack is the Compose project:

```bash
digits="$(printf '%s' "$COMPOSE_PROJECT" | sha256sum | cut -c1-5)"
table="cloud_agent_ca$digits"
```

The runner and the sandbox manager hold no `NET_ADMIN` and are not in the host's
network namespace. They change host rules through a helper container: their own
image, run in the host's network namespace with only `NET_ADMIN` and a read-only
root filesystem, as the `host_nft` function below does. Each keeps one helper
running and hands it one step at a time. A helper that fails a step is
discarded (`network_guard_helper_discarded`), and for five minutes every step
runs in a fresh helper. Helpers always run under runc, because a Kata VM would
change its own kernel's rules, not the host's.

- **Installed before anything joins a bridge.** The runner's and the sandbox
  manager's preflight install the tables and read them back (every chain, its
  hook and rule count, the protected set, the registered pool). Any difference
  stops the runner claiming and the sandbox manager starting. Group network
  work repeats the check and trusts a pass for 60 seconds, and both services
  renew their pass in the background about every 45 seconds, so starting a group
  rarely waits for it. A turn process that reads a pass already 60 seconds old
  logs `network_guard_verification_aged_out`, checks again itself, and runs only
  if that passes.
- **Scoped to this deployment.** The tables recognize traffic by the bridge
  interface prefix and never touch another deployment's rules, so several
  deployments can share a host.
- **Relays by exact endpoint.** A group's relay bridge, address and port are
  written to a `relays` set in both tables when the relay attaches, and removed
  with the bridge. Every activation and workspace command re-syncs its bridge's
  exceptions.
- **Watched while groups run.** While any group runs, the sandbox manager reads
  the tables back every five seconds, logs `network_guard_rules_changed` when
  they differ, reinstalls what is missing, and restores each running group's
  relay and SSH exceptions (`chat_group_exceptions_not_restored` when it
  cannot). Two failed checks in a row log `shared_chat_network_unguarded` and
  stop every running group, keeping workspaces and native sessions. Waking a
  group reinstalls and verifies the rules first.
- **Only identified sandboxes run.** In the same pass the sandbox manager
  inspects every running sandbox. It logs `sandbox_network_unidentified_stop`,
  with the reason in `detail`, and stops one that it cannot identify. The
  exception is a sandbox that it identified before under the same container ID
  and that Docker now only does not inspect in time, as while files are copied
  out of it. That one keeps running for up to three hours, and the tables are
  still read back in every pass. If they fail, it is stopped first.
- **Kept by the kernel.** A runner exiting leaves the tables in place; a reboot
  clears them, and no group starts until they are installed again.

To read them, use the same kind of helper:

```bash
image="$(docker inspect --format '{{.Image}}' "${COMPOSE_PROJECT}-runner-1")"
host_nft() {
  docker run --rm --network host --runtime runc --cap-drop ALL \
    --cap-add NET_ADMIN --read-only --entrypoint nft "$image" "$@"
}
host_nft list table inet "$table"      # chains; each refusal has a counter
host_nft list table bridge "$table"
host_nft list set inet "$table" relays # relay endpoints, per live bridge
host_nft list tables                   # every deployment's tables here
```

Keep `--runtime runc`: on a host whose default runtime is Kata, the listing would
otherwise come from a VM. The counters are totals across all of this
deployment's groups; no per-connection log is kept.

#### Overlapping pools

After installing, each deployment compares its pool with those of the
`cloud_agent_*` tables created before its own. Of two whose pools overlap, the
later one refuses with `this deployment's pool … overlaps …, registered earlier by …`,
so a neighbour started with a copied pool cannot take a working deployment down.
Give each deployment its own `AGENT_EGRESS_CHAT_NETWORK_POOL`.

The pool must also stay clear of every network the host routes. Docker checks
only other Docker networks, so a group bridge inside a LAN, VPN or
private-service range would draw the host's traffic for those addresses into a
sandbox. The guard reads every IPv4 route (`ip -4 route show table all`) and
refuses with `this deployment's pool … overlaps the host route … on …`. The
default route, catch-alls wider than a `/8` (such as a full-tunnel VPN's two
`/1` halves) and this deployment's own bridges do not count. A network reached
only through the default gateway has no route to find, so choose the pool with
the site's addressing in mind.

A retired deployment's tables stay, with its pool registered, until the host
reboots. Once it is gone for good, delete its two tables, and no one else's,
with the helper above: `host_nft delete table inet cloud_agent_ca<its digits>`,
then the same for `bridge`. Never delete or flush a table that a running
deployment uses: Docker routes and masquerades every group bridge, and the table
is what limits it. Anything that flushes the whole ruleset removes these tables
too. They come back at the next check, but do not run such a reload on a host
with active groups.

#### Choosing the resolver

`AGENT_EGRESS_DNS_SERVER` is one IPv4 address and the only DNS a sandbox can use.
A public resolver works anywhere. A site resolver on a private address or on
this host works too, and becomes the one private address a sandbox can reach, on
port 53 only. It cannot be loopback (a sandbox cannot reach the host's
`127.0.0.53`), unspecified, or inside the pool. Under runc, a container gets it
as `--dns` when it is created, and Docker's resolver at `127.0.0.11` forwards to
it; in a Kata guest the helper writes it into `/etc/resolv.conf`
([Guest networking](#guest-networking)). The in-guest check at every cold start
confirms that the guest uses this resolver and that it answers a query for the
root's name servers within three seconds.

#### Protecting more addresses

`AGENT_EGRESS_PROTECTED_CIDRS` adds comma-separated IPv4 blocks to refuse, such
as an institution's services on public addresses; it can only add protection.
The resolver stays reachable on port 53 even inside an added block. A change
takes effect when the runner and the sandbox manager are redeployed with it.
The control plane refuses the same blocks when its API and MCP relay dial an MCP
server or its OAuth endpoints, and when it checks an owner's SSH server or model
connection, even with private MCP targets allowed; give its services the hosts'
value. They do not start with a value they cannot read, and `deploy.sh` stops
before it migrates the database.

#### When something is refused

**Settings.** `sandbox_host.sh prepare` reads them with the candidate image's own
parser before any runner is drained. A refusal prints
`the sandbox network settings were refused (see the error above)` under one of:

- `AGENT_EGRESS_CHAT_NETWORK_POOL must name this deployment's group address pool`
  or `… must be RFC1918 space holding at least one /29`: unset, outside
  `10.0.0.0/8`, `172.16.0.0/12` and `192.168.0.0/16`, or smaller than a `/29`;
- `AGENT_EGRESS_DNS_SERVER='…' must be one IPv4 resolver address` or
  `… must be reachable from a group bridge`: unset, not IPv4, loopback,
  unspecified, or inside the pool;
- `AGENT_SANDBOX_MCP_URL='…' names a relay by IP; use its network alias`: each
  group bridge gives the relay a fresh address, so only its name carries over.

**Preflight.** Until it passes, the runner claims nothing and the sandbox manager
does not start:

- `the relay network '…' does not exist`: the stack is not up, or
  `AGENT_RELAY_NETWORK` names something else;
- `` the relay network '…' is not `internal` ``: let Compose recreate it as
  declared;
- `nft failed: …` or `network guard helper could not run: …`: the host kernel
  lacks nftables support, or Docker refused the helper container;
- `the network guard runs its helper from this container's own image`: the
  runner finds its image by inspecting its own container, named by `HOSTNAME`,
  so a custom `hostname:` breaks it;
- `… is missing chain …`, `… holds N rules, expected M`, `… is not hooked on …`,
  `… protects …, not the configured set` or `… registers pool …, not …`, each
  naming the table: the tables changed after they were installed, or a runner
  and a sandbox manager with different settings are overwriting each other.
  Redeploy both from one `.env`;
- `this deployment's pool … overlaps …` or `… overlaps the host route … on …`:
  see [Overlapping pools](#overlapping-pools);
- `the sandbox network needs Docker 28 or newer, client and daemon`: see §0.

**Group lifecycle.** These fail the turn or operation that needed the group's
network, and keep the workspace:

- `relay alias '…' has no running container on relay network '…'` (or
  `multiple running containers`): a tunnel is down or restarting, or two stacks
  share one relay network;
- `AGENT_EGRESS_CHAT_NETWORK_POOL … has no free /29 subnet`: every `/29` in the
  pool is taken, by this deployment's groups or by other Docker networks in the
  same range;
- `group network check failed inside the sandbox: …`: the in-guest check after a
  cold start found one of the problems below, and the sandbox is stopped, not
  deleted. Reaching the public internet is not part of the check.
  - `no default route`, or `resolver is […], expected […]`;
  - `resolver … did not answer: …` or `… did not answer the query usefully`:
    the resolver is down, refuses recursion, or (under runc) the container was
    created with a resolver the rules no longer allow;
  - `relay host:port unreachable: …`;
  - `the host at …:9/udp was refused by ECONNREFUSED, not by the network
    rules`, `the metadata address 169.254.169.254:80 answered; the network
    rules are not in this guest's path` (or the same for `the platform
    address 168.63.129.16:80`), or `… was not refused within 2s`: the guest's
    traffic is not passing this deployment's tables;
- `fixed relay joined the chat network without its gateway priority`: the
  Docker daemon ignored `--gw-priority` and needs Docker 28 or newer;
- `Kata guest network sync failed: …`: the guest-root helper could not write
  `/etc/hosts` or `/etc/resolv.conf`;
- `a running retained chat is not on exactly its group bridge`: a running guest
  is never rewired; stop it first.

In the sandbox manager's log, `chat_group_relay_exceptions_left` means a removed bridge's relay
entries could not be withdrawn from the tables. They match nothing once the
bridge is gone, and if the helper still cannot run, the next activation fails.

## Runtime verification

After changing runtime integration code, run the adapter contract tests. They
replay recorded and synthetic events against the normalized mapping, with no
live model or deployment credential:

```bash
uv run pytest tests/unit/test_agent_runtimes.py
```

After changing the MCP path (catalogue, per-user registry, relay, filters, API or
runtime adapter), run at least:

```bash
uv run pytest tests/unit/test_mcp_connection_config.py \
  tests/unit/test_mcp_protocol_and_authorization.py \
  tests/servers/test_mcp_relay.py tests/servers/test_agent_jobs_api.py \
  tests/unit/test_agent_runtimes.py
```

These tests do not run the installed agent binaries. An installed-CLI smoke test
and a live-model matrix belong to the deployment that operates those binaries,
models and credentials, and their configuration belongs in that deployment's
overlay, not in this repository.

## SSH servers

An owner registers their own Linux servers under **Settings → SSH connections**
(`/settings/ssh-connections`), checks each one, and turns servers on per chat from
**+ → SSH servers**. The agent then runs `ssh`, `scp` and `rsync` against them
from the sandbox; the platform never runs a command on a server. The
owner SSH servers entry in
[AGENTS.md](../../AGENTS.md) §7 describes the
accepted risks.

- **Key.** Each server's Ed25519 private key is encrypted with
  `AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` under its own
  `hybridinference/ssh-server-key/v1` domain. Without that key the settings
  section says so, and nothing can be added.
- **Hosts.** The sandbox image ships `openssh-client`; every supported host
  can apply a group's SSH state.
- **What a turn does.** Before setup and the agent start, the runner sends the
  sandbox manager the group's SSH state from the claim. The manager records the
  newest state in the root-owned `/run/agent-members/.ssh-access-state`
  (revisions and digests, no keys) and sets the bridge's `ssh_targets` from it.
  It removes the SSH directories of members the state allows nothing, and writes
  the starting member's servers into that member's private tmpfs (key,
  `known_hosts` and a `Host` block per server), with one `Include` line at the
  top of its `~/.ssh/config`. A group none of whose chats ever selected a server
  gets no state at all.
- **Taking access away is immediate; granting it waits for the next turn.**
  Turning a server on or off, editing, checking, rekeying or deleting it pushes
  the new state to every running group it reaches. A push only removes:
  deleting an element cuts a live SSH session on its next packet, and a
  member's directory for a server it may no longer use, or whose key changed, is
  deleted. A newly enabled server or a new key arrives with the chat's next
  turn, whose runner masks the key. If the newest state fails to apply, the
  manager clears the bridge's SSH elements and the call fails, so the group
  stays closed until a state applies whole. A host the control plane cannot
  reach gets the state with its next turn's claim.
- **Checks dial out from the control plane.** A check resolves the address and
  refuses it if any answer is private, reserved or protected, reads the host
  keys with `ssh-keyscan`, and, after the owner confirms a fingerprint, logs in
  once with the platform key and runs `true`. A stored name that a save would
  now refuse, such as one ending in a number (`8.8`, which a resolver reads as
  8.0.0.8), is refused as unresolvable without being resolved, until its owner
  saves the address again. The control plane needs outbound TCP to owners' SSH
  ports; set `AGENT_EGRESS_PROTECTED_CIDRS` on it to the hosts' value so that
  checks refuse the same blocks. Each owner may run 20 checks an hour, and a
  check reads at most 64 KB of each output stream.
- **Owner firewalls.** A server that limits who may connect must allow the
  control plane (for checks) and every host its chats may run on.

## Owner model connections

An owner adds their own inference endpoint under **Settings → Models**
(`/settings/models`): a name, a Base URL, an API key and up to sixteen model ids.
**Verify and save** verifies every model before anything is stored. The models
then appear in the composer for the agents that can use them, beside any
[provided models](#provided-models), and take precedence over a same-named
provided model for that owner. Turns run on the owner's key and bill. The
owner model connections entry in
[AGENTS.md](../../AGENTS.md) §7 describes the protocol matrix and the
accepted risks.

- **Turning it off.** `AGENT_MODEL_CONNECTIONS_ENABLED` is on unless set to `0`,
  `false` or `no`. Off, it stops new connections and new turns or messages on
  owners' connections and provided models alike; admitted turns still run. Set
  it to `false` to hold new turns during maintenance, then unset it. It does
  not stop running work.
- **Key.** Keys are encrypted with `AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` under
  their own `hybridinference/model-connection-key/v1` domain; without that key
  nothing can be saved. No owner route returns a key, and only the host's
  authorized claim and residency responses carry it.
- **Verification.** Owners do not declare their provider's APIs. Each model
  gets a streaming tool call and its result on OpenAI Chat Completions, OpenAI
  Responses and Anthropic Messages, side by side, and each API's outcome is
  stored: `supported`, `unsupported` or `failed` (undetermined). OpenCode, Kilo
  and pi need Chat Completions, Codex needs Responses, and Claude Code needs
  Anthropic Messages. Codex and Claude Code can also run on a model whose Chat
  Completions is supported, through a translator (below). Nothing falls back to
  another connection, model or API: an unservable pairing is refused at
  submission and at every claim and residency.
- **Saving.** Creating a connection, or an edit that changes its key or Base URL
  or adds models, verifies before writing anything, with the checks reserved
  from the owner's hourly budget first, all or none. An edit that changes the
  Base URL must send the key as well, the saved one or a new one: a saved key
  goes only to the Base URL it was saved with, so without one the edit answers
  `422 model_connection_key_required` before any check. The save commits only if
  every model has an agent that can use it; otherwise it answers
  `422 model_connection_verification_failed` with each model's result and writes
  nothing. An edit that lost a race answers `409 model_connection_changed`.
  Verification has a deadline (`504 model_connection_verification_timeout`): 240
  seconds for an answer that is streamed, which every proxy in front of the API
  must allow. A plain one ends its checks after 75 seconds, as proxies end a
  silent request sooner, and those not finished by then count as failed, because
  the provider was too slow. The re-check and the administrator's save of
  provided models are plain requests; that save needs only one model an agent can
  use. A client that sends `Accept: text/event-stream`, as the web app does, gets an event stream once verification starts: a `progress` event
  with each model's state (`waiting`, `checking` or `checked`) at every change,
  then an `answer` event with the status and body of the plain answer. Leaving
  the stream does not stop the save. Renaming, removing models, enabling and
  disabling make no provider call.
- **Network rules.** Verification runs only on the owner's explicit save, with
  at most six provider requests per model and one of the owner's 20 hourly
  checks. A request the provider rate limits (429) is asked again at most twice. It waits for the `Retry-After` the
  provider sends or a short back-off, at most 10 seconds each time and 12 seconds
  in all for one check, so waiting does not spend the save's deadline. A rate
  limit slows the whole save: it then verifies two models at a time instead of
  four, sends only as many requests at once as the provider was serving, and the
  wait holds the save's other requests too, 30 seconds in all at most. A check
  that is still rate limited is repeated before that result stands, starting with
  one request at a time: at once, or when a `Retry-After` of up to a minute is
  over, and once more after a minute if the save had gone past four models at
  once. Nothing is repeated later than 180 seconds after the start (75 for a
  plain request), nor for a quota that the provider says is used up. It dials
  only public IPv4 HTTPS on port 443, through the MCP
  connection policy and the sandbox's protected ranges (including
  `AGENT_EGRESS_PROTECTED_CIDRS`), pinned to the checked addresses, with no
  redirects or proxy, and never echoes or logs an upstream body or key.
- **Re-check.** A check that could not finish (still rate limited, timed
  out, too slow, a 5xx or another unexpected status, an error or a cut inside the
  stream, or an answer larger than a check reads) says nothing about its API,
  yet keeps the model from the agents that need it. **Re-check** on the
  model's row in **Settings → Models**
  (`POST /v1/agent/model-connections/{id}/recheck` with `{"model": ...}`)
  verifies that one saved model again at the saved Base URL with the saved
  key, for one of the owner's hourly checks. An API whose check still cannot
  finish keeps the result it had; any other result replaces it. A refused
  key, a certificate that does not verify, a redirect or a blocked address
  replaces it too: those are failures of the connection, which an agent
  would meet on every request. It answers
  `422 model_connection_verification_failed` and writes nothing when no agent
  could use the model afterwards, `409 model_connection_changed` when the
  connection changed meanwhile, and closes no process. Nothing re-checks a
  model by itself, since each check spends the owner's quota.
- **Reasoning levels** come only from the provider's model listings, read with
  each verification and on **Refresh reasoning levels**: `GET <Base URL>/models`
  (`reasoning.supported_efforts`, or DeepSeek's `effort.supported_levels`) and
  the Anthropic `GET /v1/models?limit=1000` (`capabilities.effort`). An agent is
  offered the declared levels its CLI can send, plus Auto, which sends nothing
  extra. A provider that declares nothing, as OpenAI's own listing and most
  self-hosted servers do, leaves its models at Auto only. A level not offered
  is refused (`effort_unknown`, `effort_unsupported` or
  `effort_level_unsupported`); see
  [reasoning levels](local-accounts.md#reasoning-levels).
- **The context size** of each model is read at the same times, from the same
  `GET <Base URL>/models` answer: `context_length`, `context_window`,
  `max_model_len` or `max_context_length`. Codex, Pi and Claude Code compact a long chat by it. A new size takes
  effect at the chat's next message, which starts the agent's process again and
  resumes the conversation. When the provider lists none, as OpenAI's own listing
  does, Codex assumes 272,000 tokens for a model it does not know, and Claude Code 200,000. OpenCode and Kilo
  ask for answers of at most 32,000 tokens from a model of 200,000 tokens or more,
  and otherwise of at most 16,384 tokens or a quarter of the size, whichever is less.
- **Where requests go.** The OpenAI CLIs append `/chat/completions` or
  `/responses` to the Base URL as written. Claude Code appends `/v1/messages` to
  `ANTHROPIC_BASE_URL`, so one trailing `/v1` is dropped first: `https://host`,
  `https://host/v1` and `https://host/anthropic/v1` all reach `…/v1/messages`,
  with `x-api-key` and `anthropic-version: 2023-06-01`.
- **Model ID suggestions.** The forms can list the provider's models through
  `POST /v1/agent/model-connections/discover-models`, with the entered key or a
  saved one (only at the Base URL it was saved with; otherwise
  `422 model_connection_key_required`). It spends one hourly check and writes
  nothing.
- **What a turn does.** The claim carries the Base URL, protocol, credential
  revision and key (masked by the runner), and the residency binds the member to
  that revision. The CLI gets the key in its environment and activation tmpfs,
  never in argv. A turn after the key, Base URL or verified path changed starts
  a new process.
- **Translated turns.** For Codex or Claude Code on a Chat-Completions-only
  model, the member runs `python3 -I model-protocol-translator.pyz <CLI argv>`
  (installed digest-checked at `/usr/local/libexec/`), which forks a loopback
  translator as the same member UID and execs the CLI. The translator forwards
  only to the connection's `/chat/completions`, answers only the member's own
  token, refuses a request for what Chat Completions cannot do (hosted tools
  such as web search, `previous_response_id`) and dies with the CLI. Codex
  starts without web search and Claude Code without WebSearch on this path.
  Codex also starts with a model catalog of its own, which the launcher writes
  to the member's Codex home, so that a model it knows by name, such as
  `gpt-5.5`, gets the same function tools as any other: its own forms of a tool
  exist on the Responses API alone.
- **What a translated history leaves out.** A CLI sends the whole conversation
  with every request, so an entry that Chat Completions has no form for is never
  refused. A PDF, a file or a sound recording becomes a note that says it was
  left out, Codex's freeform `apply_patch` becomes a function call, and the
  record of a hosted tool, such as a web search on an earlier connection, is
  dropped. An entry of a kind the translator does not know is named on the CLI's
  stderr when it is dropped.
- **What a translated turn says of a refusal.** The CLI gets the provider's
  status and `Retry-After`, never its text, which may echo the key. A full
  context is recognized (`protocol_compat/refusals.py` lists the phrases). The
  CLI is told so in the words it knows, so Claude Code summarizes the
  conversation and goes on. Codex shows no wait, so it is told of one only
  at a 429 and of no more than 60 seconds until an answer. Claude Code tells the
  chat of each.
- **Pictures and a model that reads none.** Both CLIs let the agent open a
  picture with any model, and it stays in the conversation. When a translated
  turn's provider refuses a request because its model reads no images, the
  translator sends it once more with a note in place of each image. When that
  is answered, it leaves the images out at once until the CLI's process ends.
  On the other connections such a chat goes on only with a model that reads
  images.
- **The longest answer.** Every CLI but Codex names the most tokens its answer
  may have: Claude Code 32,000, the others 16,384 or, with a large window,
  32,000. A model that gives less refuses the request, and OpenAI's reasoning
  models refuse the field's older name, `max_tokens`. Only after such a refusal
  is anything changed. Claude Code is told the limit in Anthropic's words, on a
  Messages connection by the request meter, and asks for that much itself. The
  translator sends the request once more with `max_completion_tokens`. In pi,
  OpenCode and Kilo the script `provider-refusals.ts`, which their wrappers load,
  does both. `protocol_compat/refusals.py` and the script list the sentences.
- **Tools and a reasoning level.** Some OpenAI models refuse tools together with
  a reasoning level on Chat Completions. OpenCode and Kilo send a level for a
  `gpt-5` name at Auto too. After that refusal the same script leaves such a level
  out, and the model reasons at its own. A level that a person chose stays, and the
  refusal is shown. A model that refuses tools there in any case fails its
  Chat Completions check, which then names the Responses API, the one Codex uses.
- **Reasoning that goes back.** DeepSeek and Kimi refuse a tool's result without
  the `reasoning_content` that the call came with, and other providers refuse that
  field. The translator adds it only after such a refusal, and then to every
  earlier answer. Claude Code keeps the text in the conversation. For Codex the
  translator remembers it while its process lives, and sends a space in place of
  what it no longer has. The connection check follows the same rule.
- **Signed tool calls.** Google signs the first tool call of an answer in its
  `extra_content`, and Gemini 3 and later refuse the call's result without it. The
  CLIs leave it out, so the translator and `provider-refusals.ts` remember it by the
  call and put it back. After a restart they no longer have it. Google then refuses
  once and gets the placeholder that it documents. A provider that never sent the
  field never gets it.
- **Changes take effect at once.** A verified new key or Base URL, disabling or
  deleting closes every process on the old state; renaming or removing models
  closes nothing. A turn that is running on such a process is stopped first, as by
  its owner's Stop, and says why. Its process closes when the turn has ended, so
  the chat takes the next message. A turn that has not ended after 30 seconds loses
  its process, as an [interrupted run](#interrupted-runs) does. The same holds when an account's Agent access
  ends, and for a chat deleted during a turn.
- **Deleted connections.** Deleting a connection erases its key from the
  database, but does not revoke it at the provider.

### The request meter

Every model request carries a system prompt and tool schemas ahead of the
conversation. No CLI reports their size and the platform stores neither, so the
member's loopback service measures each request as it passes and writes the
sizes, never the text, on the CLI's stderr. The conversation's **Context** tab
shows them as estimates in Token stats, the window card and the Context browser,
and as not recorded until one of the conversation's turns is measured. As each
request ends, the service also writes how it went. That is stored with the turn, is
in its downloaded log and is not shown in the web app. A CLI or a sibling member can
forge a record, so nothing acts on them; the request meter entry in
[AGENTS.md](../../AGENTS.md) §7 describes the boundary.

- **Where it runs.** On a translated turn, the translator measures. Every other
  turn, on an owner's connection or a provided one, starts its CLI behind the
  same launcher (`model-protocol-translator.pyz`) with the service in
  passthrough: bound to one upstream origin (for a provided model, the host's
  `model-tunnel`), it holds no key and forwards requests and answers unchanged,
  with four exceptions: the refusal described under **The longest answer**, the
  `Retry-After` that Codex gets at a 429, and on Chat Completions two for pi. A
  status from 520 to 524 becomes a 502 or a 504, at which it tries again, and a
  refusal with a `Retry-After` of more than a minute gets `x-should-retry: false`,
  without which its library waits that long in silence.
  The CLI is told `http://127.0.0.1:<port>/<authority><path>`, which keeps the
  provider's host in the URL for CLIs that recognize a provider by it. Claude
  Code on `api.anthropic.com` is not metered, because it decides features such
  as MCP tool search from the host it is pointed at.
- **It never holds up a turn.** If the service cannot start, or does not report
  ready within 10 seconds, the launcher points the CLI at the provider directly
  and says so on the CLI's stderr. A request body over 16 MiB, or one the meter
  cannot parse, is forwarded unmeasured, and a record that finds the CLI's
  stderr backed up is dropped. No setting turns the meter off.
- **Records and events.** A record is a stderr line starting with
  `\x1emodel-request-prefix`, holding the character counts of the system prompt
  and of each tool (the largest 200) and a fingerprint of the exact prefix. The
  host takes these lines out of the stderr it keeps for diagnostics and reports
  each distinct prefix once per turn, up to 20, as a `lifecycle` event with
  `phase: "request_prefix"`. A conversation's own prefix is the first with tools
  in an attempt (a title or summary request offers none, and a subagent's comes
  later): Token stats shows the latest measured turn's, and the Context browser
  shows each request's attempt's, with its tools by size.
- **How each request went.** A second record, starting with
  `\x1emodel-request-end`, becomes an event of the type `model_request`. Its
  `occurred_at` is when the request ended, so it began `duration_ms` earlier. Every
  request sent is one event, each try of a repeated one included. Sending again at
  once because a kept connection had closed is the same try:

  | Field | Meaning |
  |---|---|
  | `seq` | The request's number, in the order they ended, from 1 for each CLI process. A gap is a record that was lost. A request that was still running when the CLI process ended leaves neither a record nor a gap |
  | `outcome` | `completed` (the whole answer arrived), `failed` (no answer, an error status, an error in the answer, or one that broke off) or `cancelled` (the CLI hung up) |
  | `status_code` | The provider's HTTP status |
  | `duration_ms`, `first_byte_ms` | From the send to the end, and to the first byte of the answer's body |
  | `mode`, `protocol`, `model` | `passthrough` or `translated`, the API spoken with the provider, and the model named |
  | `request_bytes`, `response_bytes` | The sizes of the two bodies, as sent |
  | `response_id`, `provider_request_id` | The provider's id of its answer, and of the request (from its response header) |

  An empty field is not known. A turn keeps 2,000 of them, and then one `lifecycle`
  event with `phase: "model_requests_cut"`. Requests that are not metered have none:
  those of Claude Code on `api.anthropic.com`, and any over a WebSocket. Tokens and
  cost stay with the `usage` events.

### Signing in at a provider for a key

A deployment can name one model provider where an owner creates an account, or
signs in to the one they have, and comes back with a key of their own. The
owner never copies a key: the composer's set-up notice and **Settings →
Models** show **Create or link an account at *provider*** while the owner has no
connection with that provider's Base URL. The flow follows OpenRouter's PKCE
key flow
([design](../agents/specs/2026-11-28-model-provider-sign-in.md)).

1. The browser asks `POST /v1/agent/model-sign-in`. The control plane stores a
   single-use state for the owner, with a PKCE verifier only it holds
   (encrypted, ten minutes), and answers the provider's authorization page with
   `callback_url`, `code_challenge` and `code_challenge_method=S256` added. The
   callback is `<web address>/settings/models/connected?state=…`.
2. At the provider, the owner signs up or signs in, and approves a key. The
   provider sends the browser back to the callback with a one-time `code`
   added, or with `error` if the owner declined.
3. The callback page sends the code and the state to
   `POST /v1/agent/model-sign-in/finish`. The control plane consumes the
   state for that owner and re-checks the setting and the owner's connections.
   It reserves the hourly checks for the configured models; models already on
   another of the owner's connections are skipped. Only then does it exchange
   the code and the verifier at the key exchange address: a JSON POST of `code`,
   `code_verifier` and `code_challenge_method`, answered with `{"key": "…"}`.
   That call follows the same address rules as verification.
4. The key is verified on each configured model. A connection named after the
   provider is saved as soon as one model can be used by an agent, and each
   other usable model joins it once its own checks pass. It is an ordinary
   connection from then on, and changes the owner makes meanwhile are kept.
   The web app shows the step being done and which models are checked.

Anything refused before step 3 issues no key. If the provider issues a key and
no model verifies before verification ends or times out, nothing is saved here,
and the message says the key can be deleted at the provider. If verification
times out after a model was saved, the connection keeps the models it has.

An owner may start five sign-ins an hour, finished or not; the sixth gets 429
`model_sign_in_rate_limited`. Every sign-in that comes back makes the control
plane exchange a code. A provider that limits failed exchanges per client
address counts all of them against the control plane's one address, so
without this cap one account sending back made-up codes could use up that
allowance for every owner.

Configure it under **Admin → Settings → Models → Sign in with a
model provider**. Fill in
the provider's name, its authorization page, its key exchange address, the
Base URL the connection uses, and up to sixteen model ids.
Then register `<web address>/settings/models/connected` as an allowed callback
with the provider. The web address (`AGENT_WEB_BASE_URL`) must be set, to the
address people use: the owner always comes back to it, so a sign-in started at
another address the deployment answers on first moves the browser to the same
page there, where the owner signs in to Cloud Agent again. With any of these
empty, nothing is offered and both routes refuse. None of these
settings has an environment variable. This obtains the owner's own key and
nothing else: it signs no one in to Cloud Agent, decides no admission, and
never runs during a turn ([AGENTS.md](../../AGENTS.md) §5).

#### Models the provider keeps for this deployment

A provider may serve some models to this deployment's tasks only. An owner's
key cannot prove a request is one of them: the owner can read their key at the
provider, and a sandbox holds it. The provider therefore issues the deployment
a secret and asks for it with each request, in the `X-Application-Secret`
header
([AGENTS.md §7](../../AGENTS.md#owner-model-connections)).

Save it as **Application secret** in the same section. It is optional, takes
at least 32 printable characters without spaces, and has no environment
variable. While it is set, for every connection whose Base URL is on the
inference Base URL's host, whether sign-in made it or its owner typed it:

- Verification, the model listing and the reasoning-level read send the
  secret.
- A task on the connection reaches the provider through the model relay, as a
  task on a [provided model](#provided-models) does. The agent holds a
  placeholder, and the relay adds the owner's key and the secret. Neither
  enters the sandbox. The relay records no use for these requests, since the
  owner's provider bills the owner, and passes the provider's answer through
  unchanged.

The secret is sent to that host and to no other. Changing the inference
Base URL while it is saved needs it entered again, or cleared, in the same save.

Before you set it:

1. Make sure a server has the model relay. Only a server advertising
   `model-relay-v1` runs such a task, and a task waits until one is free. A
   deployment with no model relay should leave the secret empty.
2. Register the same secret with the provider for this deployment. On the
   HybridInference Gateway, add `<web app host>=<secret>` to
   `API_KEY_AUTHORIZATION_APPLICATION_SECRETS`, and list the models in
   `API_KEY_AUTHORIZATION_RESERVED_MODELS`.
3. Add the model ids to the **Models** setting, so new sign-ins list them. An
   owner who already has the connection is offered them, as described below.

While the secret is set, **Settings → Models** offers each owner the models
the provider keeps for this deployment. These are the models the provider
lists for a connection's saved key with the secret and not without it, except
those one of the owner's connections already lists. Each appears on the
connection that can add it, with an **Add** button. Adding one verifies that
model with the connection's saved key, as saving the connection does. It uses
one of the owner's hourly checks, and the provider may bill the few requests.
Nothing is added, and no model runs, until the owner clicks. In the new-task
composer, a dot on the run settings chip says that some of these models are
new, and its panel lists them under the models, each with an **Add**, and a
link to **Settings → Models**, where they are marked **New** until the owner
has seen them in the panel. Neither place says what adding a model costs.

Reading the offer runs no model, spends no check and writes nothing. It lists
the provider's models twice with the saved key, with and without the secret,
for at most four of the owner's enabled connections on that host. Each
connection's answer is kept for 15 minutes in each control-plane process, so a
model the provider starts keeping is offered within about that time. Once the
owner has seen a model in the composer's panel, that browser no longer marks it
new. **Settings → Models** still offers it.

Setting or clearing the secret starts a new agent process on each
connection's next task; a task already running keeps the way it started.
The model requests of these tasks pass through the control plane, so allow
for that traffic. What an owner runs in their own sandbox during a running
task can reach the provider through the relay too.

#### One click, where the provider makes the account

A provider may instead make the owner's account itself, so that setting up
models takes one click and the owner never leaves Cloud Agent
([design](../agents/specs/2026-12-07-model-provider-accounts.md)). The
composer's set-up notice and **Settings → Models** then show **Set up
models**. The button and its text do not name the provider. The connection it
saves is named after the provider, as a sign-in's is.

1. The browser asks `POST /v1/agent/model-sign-in/account`. The control plane
   takes the owner's setup claim, so a second setup by the same owner in the
   meantime gets 409 `model_sign_in_in_progress`. It re-checks the owner's
   connections and reserves the hourly checks, as a sign-in does before its
   exchange.
2. It asks the account creation address for a key: a JSON POST of `application`,
   the web address's host, and `handle`, with the application secret in
   `X-Application-Secret`, answered with `{"key": "…"}`. The handle is a random
   value made for the owner on their first setup and sent unchanged after, so
   the provider comes back to the account it made. Nothing else about the
   owner is sent: no email, name or account id. The call follows the same
   address rules as verification.
3. The key is verified and the connection saved, as in step 4 above. If no
   model verifies before verification ends or times out, nothing is saved. The
   whole setup ends within seven minutes, inside its claim. The claim is given back
   however the setup ends, only by the setup that holds it, and lapses after
   ten minutes if the control plane stopped in the middle.

Where the [sign-in provider](local-accounts.md#signing-in-with-another-service)
is the same service, its token address on the Base URL's origin, the owner's account
there is also their linked one
([design](../agents/specs/2026-12-29-separate-linked-accounts.md)). The
provider's answer then names the account in an `identity_token`, and the setup
links it. An owner who linked an account of their own is set up on that one. If
they have not allowed it a key, the setup answers 409
`model_account_permission_needed`, and they allow it in **Account settings**.
Two more requests go to the provider, under the account creation address: `/link`
binds the owner's handle to the account they just signed in to, and `/open`
answers where they open an account a setup made. Usage before a link stays on
the account it was made on.

To turn it on, set **Account creation address** in the same section, and the
**Application secret**. The URL must be on the inference Base URL's origin,
the only place the secret goes. With the secret unset or the URL elsewhere,
nothing is offered. The authorization page and key exchange URLs are not used
while the URL is set, and the sign-in routes refuse. On the HybridInference
Gateway, the URL is `<gateway origin>/v1/auth/application-accounts`, and the
web app host must be listed in `API_KEY_AUTHORIZATION_ACCOUNT_APPLICATIONS`
beside its secret in `API_KEY_AUTHORIZATION_APPLICATION_SECRETS`.

The owner is not shown the provider's page, so say in the **Terms** (**Admin →
Settings → Sign-in**) that setting up models makes them an account at the
provider. Anyone holding the application secret can have the provider make
accounts and issue keys, so keep it as close as the credential encryption key.
Erasing a Cloud Agent account erases its handle. The provider's account stays,
and the provider knows it only by that handle.

## Bring your own subscription

An administrator can let owners run an agent on their own subscription with
that agent's vendor, instead of on a model connection: Claude Code on a Claude
plan, Codex on a ChatGPT plan, Grok Build on a Grok plan, Muse Code on a Meta
account, and Antigravity on a Google account. Grok Build, Muse Code and
Antigravity run on nothing else. Each agent is switched on by itself under
**Admin → Settings → Models → Own subscriptions**, off by
default. No setting lists the models. Once an owner has signed in, the agent's
own CLI lists the models the owner's plan offers each time it starts (Claude
Code in its `initialize` answer, Codex in `model/list`, the others in their ACP
session's model option), and from then on the composer offers that owner
that list. Until an owner's first turn on a sign-in has listed them, it offers
each vendor's newest models as of December 2026: Claude Code's own aliases `opus`, `fable`, `sonnet` and `haiku`; Codex's
`gpt-6.2-sol`, `gpt-6.2-astra`, `gpt-6.1-terra` and `gpt-6-luna`; `grok-4.7`,
`grok-4.6` and `grok-4.5`; `muse-wonder-1.0`, `muse-wonder-full-1.0`,
`muse-spark-1.3` and `muse-ember-1.0`; and Antigravity's `gemini-4-neon`,
`gemini-4-carbon` and `gemini-4-hydrogen`, by their own ids: an owner chooses
Antigravity's thinking level apart from the model (see below). Antigravity
offers its Claude models only to the editors Google names, so none is among
those. Not every plan includes every one: a model the owner's plan does not
include fails in the turn with the vendor's answer.
Turning one off stops new turns on it; a running turn finishes
([design](../agents/specs/2026-12-05-subscription-sign-in.md)).

The image's Codex 0.174.0 runs Codex's GPT-6 models, which need 0.166.0 or
later, and on the image's Claude Code 2.1.337 the aliases reach Opus 5.5,
Fable 5.2, Sonnet 5.5 and Haiku 5.5, which need 2.1.321 or later.
No image carries Muse Code or Antigravity: an administrator installs each first
([Installing Muse Code and Antigravity](#installing-muse-code-and-antigravity)).

**Read the vendor's terms before you turn one on.** Whether a hosted service
may offer this is the vendor's decision, not this setting's. As read on
2026-12-05:

- Anthropic's [legal and compliance page for Claude
  Code](https://code.claude.com/docs/en/legal-and-compliance) allows an end
  user to sign in to the unmodified Claude Code binary with their own Claude
  subscription, including where a platform hosts Claude Code. It forbids a
  third party to route requests through Free, Pro, Max or Ultra plan
  credentials on its users' behalf, or to collect, store or intermediate
  Claude.ai credentials or session tokens. Running Claude Code in hosted
  sandboxes or other agent infrastructure requires accepting Anthropic's
  Commercial Terms, and the host may not remove, disable or restrict Claude
  Code's sign-in methods. Ask Anthropic sales if any of this is unclear for
  your deployment.
- OpenAI's [app-server documentation](https://learn.chatgpt.com/docs/app-server)
  says that app-server authentication "has never been permitted for commercial
  or hosted services", and its [Sign in with
  ChatGPT](https://developers.openai.com/siwc/quickstart) pages ask a paid or
  remotely hosted app to complete an interest form. Do not offer Codex on
  ChatGPT plans from a hosted deployment until OpenAI has approved it. An owner
  must also allow device code sign-in in ChatGPT's security settings.
- xAI publishes no rule for or against a service hosting Grok Build on its
  users' own Grok sign-ins, as searched on 2026-12-06: check xAI's own terms of
  service for your deployment. Grok Build itself is open source (Apache 2.0),
  which is what lets the sandbox image carry it.
- Meta's [terms of service](https://dev.meta.ai/legal/terms-of-service) for
  Muse Code, as updated on 2026-12-02, grant a personal, non-transferable
  license, keep the subscription credential for use with Muse Code alone, and
  forbid granting a third party access to the services or making the
  downloaded software available to one. They say nothing of a service that
  hosts Muse Code for others, as this one does: each owner's sandbox gets its
  own copy of Meta's release, and its own login. Get Meta's written
  permission before installing it on a deployment that serves anyone else.
  Muse Code's own installer, when Meta refuses a download, says Muse is
  available to Meta employees: check that your owners' Meta accounts can
  sign in to it.
- Google's [Antigravity terms](https://antigravity.google/terms), as read on
  2026-12-06, permit running the unmodified Antigravity through its supported
  interfaces, such as wrapping it with a third-party interface or running its
  CLI headless, as this service does. They forbid using its credentials (such
  as OAuth tokens) directly in software outside the Antigravity runtime, and
  sharing, pooling or reselling one user's entitlements across several users,
  and say a violation may suspend the account's Antigravity access. From
  February 2026, Google suspended the Antigravity access of accounts whose
  sign-in a third-party tool used directly, and lifted those suspensions in
  March. Google's [terms of service](https://policies.google.com/terms) forbid
  distributing its software, so no image carries Antigravity.

A deployment never pays for an owner's subscription use: never list a model it
pays for as a subscription, and never share one owner's login with another.

**How an owner signs in.** In New task, the Model menu lists the agent's
plan models in a section of their own, under **Your Claude plan**, **Your
ChatGPT plan**, **Your Grok plan**, **Your Meta plan** or **Your Google
plan**, which says whether the owner is signed in before the task starts:
*Signed in* where the deployment keeps the sign-in to that agent, an
interactive *Sign in* action where the deployment keeps sign-ins for that
agent (Codex, Grok Build or Muse Code) and the owner has not signed in yet, and
*Per-task sign-in* for Claude Code and Antigravity (whose credentials stay only
in each task's sandbox memory). For kept-login agents, clicking **Sign in** in
the Model menu, the composer hint line, or **Settings → Models → Your
subscriptions** starts a disposable sandbox container on an online host under
the same network guard (`POST /v1/agent/subscription-logins/{runtime}/sign-in`)
running the unmodified official CLI, guides the owner through the vendor device
code, encrypts and stores the resulting login file, and immediately destroys
the disposable container. For per-task agents (and whenever an owner sends
without pre-signing in), the sign-in runs inside the task's own sandbox once
its first turn creates it, with guided copy/paste controls above the Terminal
tab. Choosing a plan model is what runs the agent on the plan. The Agent menu
lists every agent, and marks each one only a plan runs (Grok Build, Muse Code
and Antigravity) with *Runs only on your own … plan* and the same short state:
choosing it runs on that plan. While the agent runs on a plan, a badge beside
the run settings chip names the plan, and a line under the controls says how
the owner signs in, or that they are signed in; the (i) beside it says whether
later tasks start signed in. The badge's close button, **Use *name* instead**,
goes back to the model connection, the agent and the model the composer showed
before; choosing a connection's model in the Model menu does the same. *name*
is the one name the owner's enabled connections and the provided ones all go by
or, for an owner with no connection at all, the provider the deployment offers a
key at; where several names or none cover it, the composer says **a model
connection** instead. On a connection, the composer still asks an owner with no
model connection to set one up. New task opens in the mode the owner's default
model runs in, or the one its kept draft was in, with the badge showing, on the
first agent that runs that model unless the draft keeps another that does or a
model of its own, and a follow-up offers only models of the kind its chat runs
on, which names them *model · your Claude plan* and so on. Plan models run at Auto reasoning only,
the agent choosing its own level, and the composer's **Reasoning** control says
so instead of offering levels, except for Antigravity's Gemini models: for
those it offers the thinking levels Google documents, `low`, `medium` and
`high` on each, and `xhigh` (Google's Extra) on Neon and Hydrogen.
Antigravity's session takes the level apart from the model, as its own thinking
level, and a level the signed-in session does not offer for the model fails the
turn rather than run at another. A turn on one runs only its own agent, and
nothing verifies the models: one the owner's plan does not include fails in the
turn with the vendor's answer. Prompt rewriting is not offered on a
subscription.

The sandbox of a sign-in made before a task lives for at most 16 minutes, longer
than any vendor's code is valid, and holds one slot of its host until it is
removed. Only a host that takes new sandboxes and has a slot free is given one;
with none, the owner is asked to try again in a few minutes. An owner has at most
two such sign-ins at a time, and the deployment sixteen. At a limit, starting
another ends one of the owner's own: the one whose page has been gone the
longest, or, at the owner's limit, the older one when a page follows both, and
that page says why. One whose sandbox could not be removed counts until it
expires. A page that is closed cancels its sign-in. The sandbox keeps a finished
sign-in until the control plane has stored it. When its sandbox manager starts,
the host removes any that a crash left behind, and it
tries again every minute until each is gone.

1. The chat's first turn gives its agent a place in the sandbox. Before the
   CLI starts, the host runs the CLI's own status command (`claude auth
   status`, `codex login status`) as the chat's member and reads only its exit
   status. Without a login the turn waits for one, for up to 15 minutes. Grok
   Build, Muse Code and Antigravity have no status command: each one's own
   session refuses to open without a login (`Authentication required`, or Muse
   Code's `log in to Muse before opening a session`), and the turn waits the
   same way. Grok Build's turn waits before its CLI starts when its login file
   is missing or empty: the host checks only that the file is there, never what
   it holds.
2. In the chat's **Terminal** tab, the owner chooses **Sign in to Claude**,
   **Sign in to ChatGPT**, **Sign in to Grok**, **Sign in to Meta** or **Sign
   in to Google**. The waiting turn shows a card, **Sign in to ChatGPT to start
   Codex**, whose button opens that tab with the sign-in started, and the
   header and the task list show **Waiting for sign-in**. The page opens the
   sign-in by itself, once, when it watched the turn come to wait; a page opened
   during the wait leaves it to the button. The new-task composer says that
   signing in comes first, unless the owner's sign-in to that agent is kept. A
   terminal opens
   that runs the CLI's own login command (`claude auth login --claudeai`,
   `codex login --device-auth`, `grok login --device-auth`, `muse login`, `agy
   acp --login`) as the chat's member, with the member's own home: no shell, no
   environment and no credential of the platform's. Claude Code prints a link
   and asks for the code claude.ai shows, and Antigravity for the code Google
   shows; Codex, Grok Build and Muse Code print a link and a one-time code.
3. Once the login exits successfully, the turn goes on by itself, with its
   message, files and goal. If the agent is still signed out, the turn waits
   again. **Stop** ends the wait at once. Fifteen minutes after the turn began
   to wait, it fails, with a message that says how to sign in
   (`subscription_sign_in_required`), and the failed turn offers the same
   button. So does a turn that its agent ends because the vendor did not accept
   the login. The agent itself names that kind of error: a tool, an MCP server or
   a command that is refused never counts as one, and neither does a 403 about
   the account, its plan or its region. The failed turn quotes what the agent
   said. The login may be good and the vendor in trouble, so its card also has
   **Send again**, and the page leaves this sign-in to its button, unless Claude
   Code says that the login was revoked or that its vendor refused to renew it.
   After a sign-in started from there, the page sends the message again as the
   chat's next turn, with the model, effort and skills the failed one
   had, and only while the failed turn is still the chat's latest with nothing
   waiting behind it. It leaves a goal round to its goal, and a message that
   carried files to its owner, since each upload goes with one message only.
   While a turn waits it keeps its place on the host and its sandbox, and its
   agent's time limit has not begun. The turn starts the CLI with no key, Base URL, relay, meter or translator, and without any
   variable that would outrank the login (an API key, a token, a cloud
   provider). The CLI reaches its vendor with the login it holds. Grok Build
   also starts with its own lock, `GROK_DISABLE_API_KEY_AUTH=1`, which refuses
   an API key whatever its configuration says, and Muse Code with `--provider
   meta`, which keeps it on Meta whatever its settings name.

**Where the login is kept.** On the member's own tmpfs,
`/run/agent-members/<slot>/logins/<sha256(chat)>`, which only the member's UID
can open and which is not part of the sandbox's disk. No checkpoint, lifecycle
archive, deletion backup or Fork copy carries it out of the sandbox, and the
control plane never sees it unless the deployment keeps it (below): the
terminal relays keystrokes and output, which
it keeps in memory for replay and does not log. Claude Code is pointed there
with `CLAUDE_SECURESTORAGE_CONFIG_DIR`; Codex's `$CODEX_HOME/auth.json` is a
link there, and `codex login`, which first deletes the login it finds and
revokes it, runs in an empty home there, so its new login replaces the old one
only once it succeeds; Grok Build is given its login file there with `GROK_AUTH_PATH`, and
keeps the rest of its home (`GROK_HOME`) per chat under the member's home.
Muse Code keeps all of its configuration, its login included, under
`XDG_CONFIG_HOME`, which names that directory itself, and keeps its sessions
(`XDG_DATA_HOME`) per chat under the member's home. Antigravity keeps its Google
token beside its settings and its index of conversations, in the directory its
own `--gemini-dir` names, which is that directory itself, as `XDG_CONFIG_HOME`
is for its secret store. Its conversations are links from there to a directory
per chat under the member's home (`XDG_DATA_HOME`), so they outlive the sandbox
and its token does not.
Before every status check and every sign-in, a step run as the
member creates the directory, removes the logins of chats its slot held
before, removes any login file found in the member's home on the disk, and
links Antigravity's conversations into that home.
Every launch in a slot, on a subscription or not, also removes those earlier
logins first, before any plugin installer or CLI runs as the member: a slot a
deleted chat held may next run another chat, under the same UID. Account
details the CLI keeps beside its settings (such as the account's email) stay
in that home.

So, for an agent whose sign-ins are not kept (below), a sign-in lasts
while the chat's sandbox runs, and each chat signs in for itself. After the
sandbox stops (by default after 30 idle minutes) or moves to another host, the
next turn asks the owner to sign in again. A turn on a subscription
cannot be forked yet, so it offers no Fork and no side chat: a Fork child is a
new chat, which needs its own sign-in before its CLI can start, and a Fork
starts the child's CLI at once.

**Keeping a sign-in across an owner's chats.** For Codex, Grok Build and Muse
Code, Cloud Agent keeps each owner's sign-in across their chats wherever the
deployment offers the agent on owners' own subscriptions, with no switch of
its own. An owner signs in once, in any chat on the agent, and their other
chats on it start signed in
([design](../agents/specs/2026-12-09-kept-subscription-sign-in.md)). Claude
Code and Antigravity never keep a sign-in: Anthropic forbids a third party to
store Claude.ai credentials or session tokens, and Google forbids using
Antigravity's credentials outside the Antigravity runtime. Keeping a sign-in
means that this service stores the owner's vendor credential and writes it into
other sandboxes, so read the vendor's terms for that before offering the agent:
OpenAI's approval of a hosted service has to cover it, xAI publishes nothing on
it, and Meta's written permission comes first.

1. The owner signs in from a chat's **Terminal** tab, which says that this
   service keeps the sign-in for their other chats. As soon as the login
   command succeeds, the web app asks the control plane to keep it
   (`POST /v1/agent/jobs/{job_id}/kept-sign-in`), and the control plane asks
   the chat's sandbox manager for it: the host reads the login file as the
   chat's member, only while the chat's marker says it is a new sign-in:
   Codex's and Grok Build's `auth.json`, or Muse Code's `muse/auth.json`, in
   the chat's login directory, as a regular file of at most 64 KiB, and nothing
   else there. The host marks the chat with the file's SHA-256 as it hands it
   over, and the control plane keeps one copy per owner and agent, encrypted
   with `AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` under its own domain. A sign-in
   this does not reach (the page was closed, or the host did not answer), or
   that is not known to be stored, is sent at the end of the chat's next turn,
   while the turn still holds its lease. It carries the time it was made, so one
   that arrives late never replaces a later sign-in or undoes a later
   **Forget**.
2. A later turn of any of the owner's chats on the agent carries the copy to
   its host, which writes it into that chat's login directory, as the chat's
   member, before the status check and the CLI start. The chat starts signed
   in.
3. When the CLI refreshes its sign-in, the end of the turn sends the refreshed
   file, and the control plane takes it in place of the copy the chat started
   from. A turn that was stopped, timed out or failed sends it too, unless its
   sandbox no longer answers or the agent did not end. Sending it has 2 seconds
   after a Stop, 5 when the agent did not end the turn itself, and up to a
   minute otherwise. Where another chat's refresh or sign-in came first, the
   other chat's copy stands. A sign-in made in any chat's **Terminal** tab
   replaces the copy, whatever the other chats hold.
4. A chat whose agent is still running takes a newer copy with its next message:
   the host closes the agent's process and resumes the session in a new one. It
   does the same after a sign-in in the chat's own **Terminal** tab. The chat's
   own refresh restarts nothing, and neither does a sign-in to Claude Code, which
   reads its new login by itself. A claim names the copies that came before its
   own, by SHA-256, and the host replaces only one of those, or a sign-in made
   before the owner's last one, so a claim made before the chat signed in or
   refreshed never puts an older login back. While a sign-in is open in the
   chat's **Terminal** tab the agent keeps its process, since the new login would
   need another one. The end of a turn and a new process of the agent leave the
   sign-in open. A shell in the tab runs as another user, and both leave it and
   its commands running.

A sign-in made where nothing was kept, before kept sign-ins existed, was
made when the tab said that this service never receives it, and it never does:
the host does not read it for keeping, and a kept copy never replaces it.

**Settings → Models** lists each agent whose sign-in is kept for the owner, by
the account it signs in to, with **Forget**, which deletes the copy. Each chat
that still holds the copy drops it when its agent next starts, and the owner
signs in there again. Pausing the agent's subscription deletes nothing;
meanwhile each chat that holds a copy drops it when its agent next starts. No route
returns a copy. A new encryption key leaves the stored copies unreadable, so an
owner's new chats ask for a sign-in until a chat that still holds its copy
gives it again at the end of a turn.

An owner also accepts that anything that runs as the member of
any one of their chats on the agent can change the sign-in that all their other
chats start with. Two chats that refresh the same copy may sign one of them out
until its next message, where the vendor accepts each refresh token only once.
Muse Code's `muse/auth.json` alone has not been checked with a signed-in Meta
account: if Muse Code keeps more of its sign-in elsewhere in its configuration
directory, a chat that takes the copy still asks for a sign-in. On every
upgrade of an agent whose sign-ins are kept, check that its sign-in is still
that one file.

**What an owner accepts.** The CLI holds the login while it runs, so anything
that runs as the chat's member during a turn (the agent's own commands, or code
and instructions it meets) can read it and send it out, as with an owner's own
key ([accepted owner key exposure](#mcp-prerequisite-and-accepted-owner-key-exposure)).
A sign-in terminal and a turn of the same chat share the member, so what runs
during a turn can also reach a sign-in in progress.

**Upgrading an agent on a subscription.** Check that the new version still
keeps its login where it is pointed: Claude Code in the directory
`CLAUDE_SECURESTORAGE_CONFIG_DIR` names, Codex by writing `auth.json` where
the link leads when it refreshes its login, and in `CODEX_HOME` when
`codex login` succeeds, Grok Build in the file
`GROK_AUTH_PATH` names, refusing a key under `GROK_DISABLE_API_KEY_AUTH`,
Muse Code under `XDG_CONFIG_HOME`, staying on Meta under `--provider meta`, and
Antigravity in the directory `--gemini-dir` names, with its conversations
nowhere but its `antigravity-cli/conversations`, `brain` and `implicit` there.
A version that does none of this would put the login on the sandbox's disk, or
run on something other than the owner's sign-in, which this feature does not
allow. Grok Build is not updated from Admin: the image pins one release by the
SHA-256 of each architecture's binary (`deploy/sandbox/install-runtimes.sh`),
and a new release needs its digests recorded there, with the image's default
and `SHARED_SANDBOX_RUNTIME_PINS`, in one reviewed change. **Admin → Agents**
offers only the Muse Code and Antigravity releases this deployment pins, each
by the SHA-256 and size of each architecture's file (`MUSE` and `ANTIGRAVITY`
in `apps/backend/cloud_agent_shared/runtime_catalog.py`): a new one is a
reviewed change there.

**What Grok Build, Muse Code and Antigravity do not do yet.** They speak the
Agent Client Protocol, which has no fork: a chat on any of them offers no Fork,
no fork from an earlier turn and no side chat, and the control plane refuses a
Fork asked for anyway. They take no MCP servers or plugins, Grok Build and
Muse Code no reasoning setting either, and a message sent during a turn waits
for the turn to end. The platform's
instructions reach Grok Build when the chat's session is created, Muse Code
ahead of the session's first message, and stay with that session; Antigravity
adds them to its system prompt each time its process opens the chat's session.
Neither Grok Build nor Muse Code starts trusting the workspace folder, so
neither reads the repository's own `.grok` or Muse settings, rules, skills or
MCP servers, or its `AGENTS.md`, at startup: trusted, a repository's settings
could send its requests, and the owner's login, elsewhere. The agent still
reads `AGENTS.md` like any other file when the task calls for it. Antigravity
is given no flag that trusts the workspace either. Signed out, it opened none
of a repository's `.agents` settings, its `AGENTS.md` or its `GEMINI.md` before
refusing to open a session, only its version control markers and a
`codeium.yaml`; what it reads once signed in has not been checked. Muse Code's
own sandbox is off: the chat's sandbox is what isolates it, as it does every
agent.

After the sandbox stops, Antigravity's conversations are still in the member's
home, but its index of them, kept with its token on the tmpfs, is not. Whether
it resumes a chat's conversation then has not been checked with a signed-in
account: if it refuses, the turn fails with Antigravity's answer, and the chat
cannot continue.

### Installing Muse Code and Antigravity

No image carries Muse Code or Antigravity, because neither Meta's terms nor
Google's let one. Under **Admin → Agents**, each one's row
offers **Install** with the release this deployment pins. Every online server
then downloads the vendor's file for its architecture over HTTPS (Meta's
binary, or Google's tarball, of which it keeps only the `antigravity` binary,
as `agy`), keeps it only if its SHA-256 matches the pin, runs only its
`--version` with no network, and checks that it refuses to open a session with
nobody signed in. New chats run it once every online server holds it; until a
version is installed, a turn on that agent fails with a message that names this
page. **Not installed**, each row's default, stops new chats from running it
again; a chat that already ran a version keeps it.

Each chat gets its own copy of the binary in its sandbox's disk: about 470 MB
on amd64 and 420 MB on arm64 for Muse Code, and 320 MB and 300 MB for
Antigravity. Every checkpoint and deletion backup of a chat on either carries
that copy into the deployment's object storage, so budget for it before you
turn one on. Lifecycle archives do not: they keep only the chat's workspace and
agent state.

## Provided models

A deployment can offer models of its own. An administrator saves a provider's
Base URL and the deployment's key under **Admin → Models**; the connection
offers every model the provider lists for that key, and every admitted owner
finds them in the composer with nothing to set up. The provided models entry in
[AGENTS.md](../../AGENTS.md) §7 describes the
boundaries.

**Where the key is.** Only in the control plane, encrypted under the settings
root key. A member's CLI on a provided model points at the host's `model-tunnel`
and holds a residency placeholder (`amd.`) as its API key. The tunnel ends at the
control plane's model relay (`create_model_relay_app`, port 8002), which
resolves the placeholder to the running turn, checks that the turn runs on that
connection, forwards only the inference and model-listing paths an agent CLI
calls to the connection's Base URL with the deployment's key, and records what
the answer says it used. A request that names a model, a token count as well as
an inference call, goes on only for a listed model an agent can use, and is
otherwise answered `403 model_not_allowed`, as is one with a tool or plugin that
names another model for the provider to run, at any depth, or with a field that
has a gateway choose one, such as LiteLLM's `fallbacks` or `extra_body`. Of a
request's query it forwards only what the CLIs send there (`beta=true`, and a
listing's `limit`, `after_id` and `before_id`), written out again from the values
it checked, and answers any other parameter with `400 query_not_allowed`: a gateway may read a
`model` there over the body's. A request body goes on only as JSON: sent as
`application/json`, with any parameters, or with no type, it reaches the
provider typed `application/json` whatever the CLI said, and sent as any other
type it is answered `415 unsupported_media_type`, since a gateway may read a
form's `model` where the relay read the JSON's. The key goes as the connection's check sent it,
`x-api-key` to Anthropic's API and a bearer token to everything else,
whichever header the CLI used. The one exception is the model listing when the
Base URL ends in `/v1`, where both APIs list at the same path: there the key
goes in the header the CLI used, `x-api-key` from Claude Code and a bearer
token from an OpenAI client, as the connection's check asks that listing both
ways. Of the provider's answer the relay passes back only the headers the CLIs
read (content type, length and encoding, request
ids, `retry-after`, `retry-after-ms`, `x-should-retry`, `anthropic-ratelimit-*`,
`x-ratelimit-*`, and Codex's `openai-model`, `x-reasoning-included` and
`x-models-etag`), so no cookie, organization or project id, or gateway detail
reaches a sandbox. Stop, a finished turn, a rotated residency or a removed host
takes effect on the next request.

**Models and prices.** The save reads the provider's listing (`GET …/models`) and
offers what it lists, so limit the key at the provider to the models you want to
provide. An unreadable or empty listing, or one with more than 16 models, is
refused. Every model is verified like an owner's, and one that no agent can use
is offered to nobody. **Read models again** picks up a changed listing,
and checks again each model with a check that could not finish, as at a slow or
rate-limited provider; an API that worked before stays. Each refresh pays for
those checks, so a model with an API that always answers 5xx costs up to six
requests every time. Prices
come from the listing's `pricing` object (`prompt`, `completion`, and optionally
`input_cache_reads` and `input_cache_writes`, in US dollars per million tokens);
a model without one is recorded by tokens alone. Dollars per million tokens is
the only unit supported, and a listing in another, such as dollars per token, is
not converted: its prices are read as far too low. A price above zero too small
to keep (under half a millionth of a dollar) counts as not listed, and while
either price of a model is above zero and under $0.001, owners are shown neither.
A model's context size is the
listing's `context_length`, `context_window`, `max_model_len` or
`max_context_length`, a positive whole number of tokens; anything else is
kept as none. A connection saved before context sizes were kept has none until
its listing is read again, by **Read models again** or by saving a new key or
Base URL. Pi and Codex are told this size and compact by it: Pi from 40,000
tokens up, and Codex from 16,000 up to the 272,000 it assumes for a model it does
not know. A larger size changes nothing in Codex, which keeps the windows it has
for its own models. Without a size, Pi assumes 128,000 tokens. Claude Code
is told a size from 100,000 up to the 200,000 it assumes, and compacts about 33,000
tokens before it is full. On a smaller model it compacts when the provider refuses a
request, and the chat still shows the listed size from 32,000 tokens up. A larger size
changes nothing in Claude Code. OpenCode and Kilo
are told it too: it sets how long an answer they ask for, and Kilo plans the
summary of a full chat by it from 32,768 tokens up. They take a size under 16,000
for none. A model ID can come from at most one provided connection, and an owner's
own enabled connection offering the same model takes precedence for that owner.

**What owners read about a model.** The composer's Model menu lists a
connection's models under **Included · *name***, by their IDs. Under
**Notes for users** in the connection's menu, give a model a
description of at most 60 characters, such as *Fast* or *Strongest*, and switch
**Recommended** on in the table for the ones to suggest: owners see the
description under the model and a **Recommended** tag beside it. Each save
(`PUT /admin/agent/operator-model-connections/{id}/model-notes`) replaces every
note of the connection at once, calls no provider, and is audited as a change
to the connection. A model the listing stops offering loses its note.

Under the description, every owner also reads the context size and the input and
output prices the provider lists for the model. Hovering over the group's heading
says that the deployment pays and that the figures are the provider's listed
values. An agent may use a smaller window: Claude Code uses at most 200k on a
model connection. `GET /v1/agent/config` carries them as
`model_context_lengths` and `model_prices`; the cache prices and the Base URL stay on the admin page. A part
the listing does not give is left out, and a model with no description and
nothing listed is shown by its ID alone.

**What a request records.** When an answer ends, the relay adds its reported
tokens, and their cost at the listed prices (rounded half up to a millionth of a
dollar per request, as the inference gateway computes it), to the owner's use for
the day. An answer with no usage, or one cut short, is recorded by estimate (one
token per four bytes of text; 85, 200 or 1,000 tokens per image, audio clip or
video), and the usage table counts those separately. A request the provider did
not serve records nothing, also when it answers 200 and sends only its error.

**Nothing limits use here.** There is no budget, quota or cap on spending, per
owner or per model. The provider's own budget and limits on the key bound
spending, so set them there, knowing that one owner's heavy use spends them for
everyone. The recorded cost is arithmetic on listed prices, not a bill. Admin →
Usage shows it as an estimated cost
([The admin Usage page](#the-admin-usage-page)).

**What the relay holds at once is bounded.** Every turn's requests pass through
the one `model-relay` process, so what a single sandbox can make it hold is
capped (`relays/limits.py` and `relays/model/limits.py`):

- A request's placeholder is checked against its turn before any of its body is
  read. A placeholder never expires, but one from a turn that is over costs a
  lookup and nothing more. If reading the body takes more than a second, the turn
  and its connection are checked again before the request goes on.
- At most 32 requests are in flight per residency, and 1,000 in all, as many as
  the relay keeps connections to providers. Each counts until its answer has
  been relayed.
- A body is at most 32 MB and is held only until it has been handed to the
  provider: at most 64 MB per residency and 1 GB in all at once. It must arrive
  within two minutes.

A request past an in-flight cap is answered 429 with `Retry-After: 5` at once,
before its body is read; a body past a byte cap is refused the same way as it
arrives, and one that does not arrive in time is answered 408. The agent CLIs
retry both. A body larger than 16 KB is decoded in a
process of the relay's own, one body at a time and one per residency at a time,
so a large or deliberately costly body never pauses the relay's other answers,
and one that exhausts memory ends that process, not the relay. Bodies larger
than 4 MB have a second such process, so that another task's usual ones never
wait for them. The caps are per process: run one `model-relay` replica, or
expect each replica to keep its own.

**Setting it up.** The control plane always runs the `model-relay` service on
`127.0.0.1:8002` (`AGENT_MODEL_RELAY_BIND` / `AGENT_MODEL_RELAY_PORT`; keep it off
the public edge), refusing every request until a provided connection is enabled.
Every host has a `model-tunnel` service, idle until **Add server** gives it a
destination: its own SSH key and account on the control-plane machine, allowed
only that forward, plus `AGENT_SANDBOX_MODEL_RELAY_URL` and
`AGENT_MODEL_TUNNEL_*` in the host's configuration. Such a host advertises
`model-relay-v1`; only those hosts get turns on provided models, and the admin
page warns while there are none.

1. Make sure at least one host advertises the model relay. A host that
   **Add server** did not set up needs
   `AGENT_SANDBOX_MODEL_RELAY_URL=http://agent-models:8000` and a `model-tunnel`
   key of its own (`AGENT_MODEL_TUNNEL_*`) on its own account, allowed that one
   forward by this line and the model relay's `Match User` block in
   [`deploy/host/sshd-tunnels.conf.example`](../../deploy/host/sshd-tunnels.conf.example):

   ```text
   command="",restrict,port-forwarding,permitopen="127.0.0.1:8002" ssh-ed25519 AAAA... models
   ```

2. In **Admin → Models**, add the connection (a name, the Base URL and
   the key), let the save verify it, then turn it on from its menu.

### A provider on the same machine

When the provider runs beside the control plane, its public address sends every
model request out of the machine and back in, through whatever stands in front
of the provider. A proxy there may count all of them as one client and refuse
some. The model relay can send them to the provider inside instead. Leave the
connection's Base URL as it is, and join the relay to the provider's network in
a private Compose override:

```yaml
services:
  model-relay:
    networks: [control-plane, provider]
networks:
  provider:
    external: true
    name: gateway-model-relay
```

Name the file and the route in the deployment root's `.env`, and deploy:

```bash
AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE=/etc/cloud-agent/control-plane.override.yml
AGENT_MODEL_RELAY_DIRECT_ROUTE=https://models.example=http://gateway:3001
```

Before the second `=` is the origin of the Base URL, and after it the provider's
address on the shared network. The address is reached from inside the relay's
container, where `127.0.0.1` is the container itself: name the provider's
container, not a port published on the machine's loopback.

- Requests to that one origin take the route, for provided connections and for
  relayed connections of owners. They carry the provider's public host name in
  `Host`. Every other Base URL must still be public.
- The provider's key crosses that network in plain HTTP, and whatever is on it
  can reach the relay. Use a network that holds the provider alone.
- The address inside must be an `http://` one, private, and outside
  `AGENT_EGRESS_PROTECTED_CIDRS`. The relay does not start on a route written
  another way, and refuses requests while the name leads anywhere else.
- The control plane's own connection checks and listings, and the check of a
  refused key, keep using the public address, so it must go on working.
- When the address inside does not answer, requests fail with
  `502 provider_unreachable`. They do not fall back to the public address.

### Operating provided models

- **A new key closes nothing**, because no process holds it. A new Base URL,
  disabling and deleting close every member process on the connection, and
  [stop the turns running on them](#owner-model-connections) first.
- **A new Base URL needs the key again.** The saved key goes only to the Base
  URL it was saved with, so an edit that changes the Base URL without the key
  is refused (`422 operator_model_connection_key_required`) before any provider
  is called, and the edit form asks for the key once the Base URL differs.
  Enter the same key again to move a connection without rotating its key.
- **The relay is on the path.** Requests and answers pass through the control
  plane, which stores and logs none of their content: one log line per request
  (job, account id, model, status, duration) and `agent_model_relay_charged` for
  its recorded use. A `model-relay` restart, as in a control-plane release,
  takes no new requests and gives the answers in flight ten seconds. One still
  running then is cut and recorded by what it had named or by estimate, and the
  agent's CLI sends its request again for as long as it retries
  ([Runtime boundaries](#runtime-boundaries)).
- **Use that could not be written** is retried after 1, 2, 5, 10, 30, 60 and 120
  seconds, then every 5 minutes (`agent_model_relay_charge_retry`,
  `agent_model_relay_charged_late`). A stopping relay logs
  `agent_model_relay_charge_lost` for records it could not write, and
  `agent_model_relay_charge_unknown` for one that may have landed.
- **A refused key.** If the provider answers `401`, the relay answers `502`
  and lists the provider's models with the key itself, the way a connection
  check does, with nothing from the request. One listing at a time answers
  every `401` on that connection's key, and its answer stands for a minute, so
  a burst of `401`s costs the provider one listing. Only if that listing is
  refused with `401` too does it log `agent_model_relay_key_refused` and answer
  `provider_refused_credential`, with `x-should-retry: false` so that Claude Code
  does not try again, and the admin page shows since when, until a
  request succeeds or the key is replaced. Otherwise the request, not the key,
  was refused (`provider_refused_request`), and nothing is marked.
- **Nothing falls back** between a provided connection and an owner's own.
  `AGENT_MODEL_CONNECTIONS_ENABLED` switches both off.
- **Claude Code** decides some features from the host name it is pointed at, so
  a provided connection to its vendor's own API behaves like any third-party
  endpoint.

## Reusable cloud environments

Environments are always available: Settings, task selection and the Environment
tab always show them, and `/config` always returns environment limits. A task without an
environment keeps the base environment and runs no preparation.

Environment variables and Secrets are encrypted with
`AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` under a separate
`hybridinference/environment-variable/v1` domain. Back up this key with the
credential store; changing it without re-encryption makes old bindings
unreadable. Owner read and history APIs never return Secrets.

**Environment tests** obey the deployment pin, compute admission, replica
attestation and host slot limits. Each reserves one local slot on a background
worker, so other slots keep claiming coding tasks, and gets read-only source
credentials with no inference, MCP or repository write grants. Cancelling fences
the result at once, but the slot stays leased until cleanup is confirmed or the
lease expires; the reaper expires leases and 30-minute executions. A host that
returns with expired tests removes their labelled containers before it
acknowledges cleanup, and claims nothing new until then. Do not delete unrelated
groups, or bypass lease and container identity checks, to free capacity.

**Host state.** The sandbox manager keeps two directories of receipts under its
`/var/lib/hybridinference`:

- `environment-preparation` holds preparation receipts: binding, container and
  boot identities and masked steps, never values. Installation succeeds once per
  fixed workspace, and startup runs once per boot. A failed step stays visible
  in the Environment tab and can be retried against the original binding. An
  update of the host starts with an empty directory: the
  [preparation marker](#environment-installation-snapshots) in each sandbox then
  says that its installation is done, and the start script runs again in the
  chat's next turn.
- `environment-actions` holds manual-action receipts. Each reserves its run
  before launching the command and keeps the masked result after the terminal is
  gone, until the sandbox is deleted. Host Compose mounts the directory from
  `AGENT_HOST_STATE_ROOT`, so that it outlives an update. Deleting it removes the
  host's replay fence for requests whose acknowledgement was lost. An interrupted
  launch without a recoverable result is reported as `unknown` and never replayed
  automatically; check its external effects before starting a new run with a
  different idempotency key.

**A failed script.** When an environment's setup, update or start script fails
or runs out of time, the run's recorded reason is
`Environment <phase> failed (<exit code>):` and the last 800 characters of the
script's output, as plain text with known Secrets masked. A script out of time
has exit code 124. Chat and the run's details in the Trajectory show it; admin
pages show only that the script failed, and its exit code. Any other failure of
a preparation, such as one of Docker's, is recorded as the next paragraph says.

When a sandbox or the start of its agent fails for another reason, the error's
text may quote Docker, the host or the agent's CLI, so the run does not record
it. Before the agent has the message, such a failure is recorded as
`sandbox could not be prepared for this message` or
`agent could not be started for this message`. Later ones are recorded as
`sandbox failed: the response could not be finished`,
`sandbox service stopped responding before the response finished` or
`shared live chat failed unexpectedly`. The second of these three means that the
runner lost its connection to the sandbox manager, for example because that was
restarted, or got no answer. Admin pages name each kind. The host logs the cause
as `run failed`, with the stage, the job's ID and known Secrets masked. Reasons
written for the owner keep their text, such as a sign-in the agent needs or a
repository over the import limit.

A sandbox that did not start, or that ended before the agent had the message,
fails the message only on the third attempt. Until then the message returns to
the queue (`sandbox_stopped`), and the next attempt starts the sandbox again.

A new chat whose server never made a container for it may start on another one: the
control plane then removes the sandbox's record (`unused_sandbox_forgotten`). The
chat stays with its server if the server made the container, even one that did not
start, or may still be making it.

Two causes have a reason of their own. After a failed start the runner asks the
sandbox what it has left. If the limit of 512 processes and threads leaves no
room for the agent's CLI, the message returns to the queue
(`sandbox_out_of_processes`). That ends the chat's CLI and its background
commands. If there is still no room, the sandbox is stopped, which also ends its
terminals and the background commands of other chats in it. It stays up while
another chat's turn or a file operation uses it. From the fifth attempt on the
message fails with `sandbox has no process left for this message`, and the owner
can send it again. A command that found the disk full in a sandbox at its own
disk limit is recorded as `sandbox has no disk space left for this message`. The
terminal still opens, so the owner can delete files there. On a host without
sandbox disk limits, a full disk is recorded as any other failure.

A terminal's owner sees the same script message when the script runs because
they opened a terminal, and never the text of a Docker or host error. When the
workspace cannot be reached or started for a terminal, the owner sees only
`terminal is unavailable`. The sandbox manager logs the cause as
`terminal request failed`, with the environment's Secrets masked.

The Files and Git views and the workspace download never show an owner the text
of a Docker or host error either. A failure whose text could quote one is
answered with `workspace is unavailable`, `retained workspace operation failed`
or `git workspace inspection failed`, and the sandbox manager logs the cause as
`workspace request failed`. A terminal request can also be answered with
`workspace is unavailable`, because the control plane registers the chat with
its host first.

When the host cannot copy the chat for a Fork, a failure whose text could quote
Docker, the host or the agent's CLI is answered with `chat could not be forked`.
The sandbox manager logs the cause as `fork request failed`, with the
credentials and Secrets of both chats masked.

The output of tests, preparation and actions is stored masked and bounded, with
each NUL and unpaired surrogate replaced by U+FFFD, because Postgres stores
neither. Archived, unreferenced environment versions are collected after 30
days; existing workspace and test bindings keep their encrypted values for
redaction.

Setup, startup and actions share executable package data in
`/workspace/.cloud-agent-tools`, excluded through Git's local exclude file, and
member credential homes stay private. A runtime refresh applies from the next
turn, and running services keep their old values. Startup recovery allows one
further human turn; it is never a permanent success.

Owner-provided credentials can be read and sent outside by user code over the
normal network. Masking known values does not cover encoded secrets, raw owner
terminals or files, or Git pushes, and nothing on the platform scans a push.
Platform-held long-lived credentials, reserved variable names and the fixed
network stay protected.

### Team environments

A team's owner and admins can create environments for the team: in
**Settings → Environments**, **New environment** or **Copy** offers the teams they
own or administer. Every active member sees them there and in the new-task
picker, marked with the team's name, and can view, test, copy and choose them.
Only the owner and admins can edit, restore, remove, rebuild or delete snapshots
(anyone else gets 403), and creating, editing and removing a team environment is
recorded in the team's audit log.

- **Each member's own container.** A team environment is shared configuration,
  not a shared workspace. A member's task runs in that member's own container,
  with the team's variables and scripts, the member's own model and MCP
  connections, and the member's personal global variables at run time only
  (install-only ones are left out, and the team's definition of a name wins).
  The installation is therefore the same for every member, which lets the team
  share snapshots.
- **Secrets are shared.** Every member who can run a task with a team
  environment can read its Secrets from inside that task, as the dialog says.
  Treat them as known to the whole team, and rotate one after a member who
  should not keep it leaves.
- **Leaving.** A binding records the team and the member's access generation.
  When a member leaves or is removed, or the team is deleted, each of their
  conversations on a team environment fails its next turn at claim with
  `team_environment_revoked` (403, logged as
  `agent_job_team_environment_revoked`); a running turn finishes. Opening a
  terminal, an open terminal's input, resize, list and stream, actions, Fork,
  preparation and runtime refresh on such a conversation return 409; the
  member can still close a terminal they had open, and its shell keeps what it
  already read until then. Rejoining does not revive old conversations, and a repository default
  naming a team environment the member can no longer use is cleared at their
  next task, or when they create an environment of their own there, which then
  becomes the default.
- **Removal.** Removing a team environment clears every member's default that
  names it; conversations already bound keep their fixed configuration.
