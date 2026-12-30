# Accounts and the waiting list

Cloud Agent has one account system, its own. People sign up with an email
address and password, or a phone number and code, verify it, sign in, and
apply for Agent use through a waiting list that administrators review. A
deployment may also name one other service whose people sign in here with
their account there ([below](#signing-in-with-another-service)); what they get
is an account of this system all the same. There is no mode to choose.

Administrators work in **Admin → Users**. **People** lists every account with
its access, account state, first team, last activity and the day it joined.
Ordered by _Recently signed in_, it shows the last sign-in in place of that day.
A row opens the account's own page, `/admin/users/<account id>`, with its facts,
notes, [limit on running turns](operations.md#running-turns-per-user), its turns
and tokens of the last 7 days, what it has connected
([below](#what-an-account-has-connected)), and its history: the decision about
its access, its application and, on request, its sign-ins. **Change access**
holds every action that the service would take: not what ends an administrator's
own access, nor what the **Always administrators** list
[gives back](#the-first-administrator). The (i) beside the state then says why.
Each asks first, naming the account, with Cancel focused. All but erasing carry
the version of the account that was asked about, and the service refuses them if
that has changed.

The page of an application waiting for review has **Decline** and **Approve
access** in place of that menu, and what to decide by: when it was sent, whether
the address is verified, the reason given, whether the address's domain is on
the [sign-up list](#identity-and-admission), and the other accounts that already
have the name it gave, compared without case or extra spaces, administrators
first, by the email, login name or phone each signs in with: a name is chosen
freely at sign-up. For somebody who applies again it also names who decided the
last time, and the Audit log has when, what and why. The arrows go to the
application before and after it, in the order of the view it was opened from and
within the first 50. Once one is decided, the next one opens, unless a note, the
suspension message or the limit has been changed and not saved: leaving the page
then asks first.

The limit on running turns, the note for administrators and the suspension
message are changed where they stand, as [a setting is](operations.md#editing-settings):
**Review** lists what was changed, **Save** saves all of it in one request, and
**Undo** puts it back. A change that somebody else made to the account meanwhile
does not hold up the save, unless it is of the same value: the review then asks
which one to keep.

If the answer to an action is lost, or does not come within 30 seconds, the
account is read again and the question says what it is now. The action may have
been done all the same. Once the page has been left, a message says how the
action ended; the one of an erasure leads to the account's entries in the Audit
log, which have the keys of what was kept in storage.

Under **Waiting**, applications can be ticked and approved or declined together.
The question names each account ticked with the reason it gave, the accounts with
the same name, and those left out, each with the reason: a suspended or closed
account, or an email that is not verified. Each
account is decided as it was when it was ticked: the service refuses one that has
changed since, and the dialog says which and why. Another view, search or filter
starts with none ticked, and an account that has left the list is no longer
ticked, which the bar says.

The accounts are decided one after another. The rest are not tried once one goes
30 seconds without an answer, administrator access is refused or the session
ends; the dialog lists what was done, what was not and why. Leaving the page
stops after the request that is out, and a message says how many were done,
failed and not tried. Closing the tab asks first.

**Withdrawn** lists the active
accounts whose access was withdrawn; suspending and closing an account
withdraw access too, and those accounts are under **Suspended** and
**Closed**, with **None** for their access. **Last
active** is the latest of the account's last sign-in, the last turn it started
(a goal's automatic rounds excluded) and the last change the audit log records
it making, as an administrator or to its own account. A session lasts 30 days
by default, so the last sign-in alone can be weeks older than what the account
did since.
**Teams** lists every team ([Teams](operations.md#teams)). The account pages
follow the administrator's language (English or Simplified Chinese); most
other admin pages are English only.

In **People**, an account without a name of its own is **Unnamed user**,
shown with its email, login name or phone; without any of them, with the email
its sign-in provider names, marked as such, or else with its account ID. The
audit log names an account it recorded without a name by the first three, beside
its short ID.

Every other admin page, **Teams** included, names an account one way: its
initial, its name, then its email (or login name or phone), linking to the
account's page. Where only a few letters of the email would fit, the page leaves
it out. A card shows the email in full, and the full ID with a Copy button. The
card opens when the pointer rests on the name, when the name has keyboard focus,
and on a click or tap on the initial, which is how a touch screen opens it; Escape or a press
elsewhere closes it. People's rows keep their own columns, with the same
initial, card and same-name mark; there the name opens the account, and only the
pointer or the initial opens the card. Where an ID is shortened, for an account
without a name or one that no longer exists, the page keeps its last six
characters, as `…K8W9YZ`: an account ID begins with the time the account was
made, so accounts imported together share its start. A mark beside a name says
that another account the page shows has the same name, compared as a review
compares names, and the card names that account. An application waiting for
review is compared with every account; any other account only with those the
page has read, so no page reads every account.

## How a request is admitted

Every protected owner or administration request, and `/v1/session/me`, reads
the account's current state from this database: an owner request with its
session, any other through the account directory
(`cloud_agent/accounts/directory.py`). A request whose large body is read after
its first check reads the session and the account again once the body is in.
Nothing is cached between requests, no other service is asked, and no account ID
leaves the service.

| Permission | Granted when | Allows |
| --- | --- | --- |
| `agent.use` | The waiting-list application is approved | Owner APIs, subject to per-resource ownership checks |
| `agent.admin` | The account is approved and marked administrator | Administration, including runner-host APIs; requires `agent.use` |

`ADMIN_TOKEN` also authorizes administration and the recovery settings page,
even before any administrator account exists. A named admin token authorizes
the admin routes its scope allows ([Admin tokens](#admin-tokens)). Host and
worker credentials, attempt lease fences and ownership checks are separate
controls.

A decision grants access only when it is well formed: its permissions are
unique and recognized, and `agent.admin` comes with `agent.use`. Account roles
and profile fields are not authorization inputs. The session response carries
`agent_access: {allowed, permissions}`, and the web app denies access when that
field is missing.

| Condition | Result |
| --- | --- |
| No session, or a revoked or expired one | 401; the web app returns to sign-in |
| Signed in without `agent.use` | 403; the web app shows the waiting list |
| Account unknown, unverified, suspended or closed | No permission at all: sign-in is refused and existing sessions get a denial |
| The account store cannot be read | 503; the web app hides protected content and offers a retry |
| `AGENT_LOCAL_SESSION_SECRET` or `AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` missing, or a retired Gateway variable set | The control plane does not start, and names what to set or remove |

When the session cannot be read, an admin page keeps the admin sections and
says why it waits. A request that got no answer, timed out, or was answered
with 429 or a 5xx status means the service cannot be reached: the page reads
the session again after 2, 4, 8 and 15 seconds, then every 30 seconds, and
opens as soon as the service answers. **Try again** reads it at once. Any other
status, such as 403, means the service refused the session: the page offers
**Sign in again** and does not read again by itself. Where the deployment has a
status page (`site.status_url`), the notice links to it. The rest of the app
shows one notice with **Try again**.

Owner streams (job events, the change feed, terminal output) re-read the
session and the admission every 30 seconds between frames, and end on a
refusal. Every stream also ends within 15 minutes, at a random point in the
last 135 seconds, so streams opened together do not end together; the client
reconnects and is admitted again. An MCP OAuth callback that returns after the
account lost `agent.use` is refused without consuming the authorization.

Work with no request behind it reads the account directory too
(`application/conversation_access.py`): a goal's automatic round, a waiting message
sent when the turn ahead of it ends, and every turn when a host claims it. A
refusal pauses the goal, holds the message or ends the turn, each with a reason
the owner can read. When the account store cannot answer, none of them goes
ahead: the goal and the message wait for the next check, and the claim returns
to the queue without spending an attempt.

Code: [`domain/agent_access.py`](../../apps/backend/cloud_agent/domain/agent_access.py),
[`accounts/directory.py`](../../apps/backend/cloud_agent/accounts/directory.py),
[`api/deps.py`](../../apps/backend/cloud_agent/api/deps.py) and
[`api/session.py`](../../apps/backend/cloud_agent/api/session.py).

## Admin tokens

The admin API (`/v1/admin/*`) admits three credentials:

- **An administrator's session.** The Audit log names the administrator.
- **A named admin token**, for automation such as a deployment holding the host
  fence, a job that adds and removes servers, or a monitor that reads the pool.
  The Audit log gives its name, with **Admin token, owned by** its owner under
  it, and links to the owner.
- **The deployment's `ADMIN_TOKEN`**, the operator's recovery access. It
  belongs to no person: the Audit log names it **Shared recovery token**, with
  the warning **No person attached**.

### Named tokens

An administrator creates one in **Admin → Security** with a
name, a purpose, a scope and an expiry, and owns it. The secret is shown once,
with a copy button; the database keeps only its HMAC, keyed from
`AGENT_LOCAL_SESSION_SECRET` as sessions are, so rotating that secret ends
every named token as it ends every session. A token is `caat1.` followed by 43
URL-safe characters (256 random bits), and the committed-credentials test and
memory redaction recognize the prefix.

- **Name**: up to 64 letters, digits, `.`, `_` and `-`, starting with a letter
  or digit, so the Audit log can show it as it is. Unique among unrevoked
  tokens, ignoring case: an expired token keeps its name until it is revoked.
- **Expiry**: required. 90 days unless the creator chooses (7, 30, 180 days or
  a year); at most 365 days, which the database also enforces.
- **Owner**: the administrator who created it. With `ADMIN_TOKEN`, which
  belongs to no account, the request names the owner
  (`owner_account_id`), who must be an administrator.

A token is refused, with a typed error, when it is revoked (401
`admin_token_revoked`), expired (401 `admin_token_expired`), outside its scope
(403 `admin_token_scope`), or while its owner is not an administrator (403
`admin_token_owner_not_admin`; a suspended, deleted or erased owner counts).
Revoking is immediate and final, and is recorded. Revoked and expired tokens
stay listed, marked, so a name in the Audit log can always be looked up. Each
token records when and from which address it was last used, written at most
once a minute per address.

After `AGENT_LOCAL_SESSION_SECRET` is rotated, a token made before no longer
matches its stored hash, so its requests are refused as an unknown token (401).
Each token also keeps a fingerprint of the key its hash was made with: 8 bytes
of an HMAC of a fixed label under that key, which reveals nothing of the key.
The list compares it with the current key and reports a token made under
another one as `key_rotated`, which Settings shows as **Ended: the session
secret was rotated**, with Revoke as its only action. Revoking it frees its
name for a new token.

What a named token does is recorded with the actor `token:<token id>`
(`actor_type` `named_token`), and the row's actor name is the owner's.
Creating and revoking a token are recorded as `agent.admin_token.create` and
`agent.admin_token.revoke`, under the **Admin access** filter. A named token's
reads are not recorded, as no administrator's reads are; its last use is.

Each of those two rows is written in the same transaction as the change. Most
audited actions commit without their row when it cannot be written and count
the failure; these do not. When the row cannot be written, the token is not
created or not revoked, and the request fails with 500
`admin_token_audit_failed`.

### Scopes

The rule is in one place, [`domain/admin_tokens.py`](../../apps/backend/cloud_agent/domain/admin_tokens.py),
and names routes by method and path template;
`tests/unit/test_admin_token_scopes.py` checks that every route it names is
served behind the admin gate.

Every scope reads (`GET`, `HEAD`) any admin route except these families, which
no named token reaches with any method:

| Path prefix | Why |
| --- | --- |
| `/v1/admin/accounts` | Account administration: approve, reject, revoke, suspend, restore, close, erase, administrator and team changes, notes, sign-in events, sign-up domains, what an action would reach and the accounts linked at an issuer |
| `/v1/admin/account-mail` | Mail to accounts |
| `/v1/admin/teams` | Each team's people, by name and email |
| `/v1/admin/operator-model-connections/{connection_id}/usage` | Who used a provided model, by email |
| `/v1/admin/admin-tokens` | The tokens themselves |
| `/v1/admin/pgadmin` | pgAdmin opens the database as its owner |
| `/v1/admin/tasks`, `/v1/admin/sandboxes/{sandbox_id}/history` | What people wrote |

Three reads that stay open name accounts as the audit trail recorded them: the
Audit log, the Overview's recent actions, and who added each cloud account and
SSH key. The Overview gives a named token how many people wait for approval,
without their names.

The writes each scope allows:

| Scope | Writes |
| --- | --- |
| `read` | None |
| `deploy` | `POST /v1/admin/hosts/{host}/drain` and `/undrain`: the [deployment fence](deployment-reliability.md) |
| `servers` | Those two, and `POST /v1/admin/hosts/enroll-token`, `PUT /v1/admin/hosts/active`, `PUT /v1/admin/hosts/{host}/slots`, `POST /v1/admin/hosts/{host}/remove`, `DELETE /v1/admin/hosts/{host}`, `POST /v1/admin/servers`, `POST /v1/admin/servers/check`, `DELETE /v1/admin/servers/{allocation_id}`, `POST /v1/admin/compute-allocations/import`, `POST /v1/admin/compute-allocations/{allocation_id}/extend`, `/rotate` and `/retire`, `PATCH /v1/admin/compute-allocations/{allocation_id}/policy`, and `POST /v1/admin/compute-operations/{operation_id}/retry`, `/cancel`, `/resolve` and `/confirm-absent` |

Every other write needs an administrator's session or `ADMIN_TOKEN`: settings,
server and sandbox settings, cloud accounts and SSH keys, sandboxes,
measurements, provided models, the GitHub App, agent versions, the database
browser's queries and backups.

### The shared recovery token

`ADMIN_TOKEN` keeps working everywhere it did. Each write it makes records its
own audit row, as before, with the actor `admin-token`. Each use of it is also
recorded as `agent.admin_token.shared_use`, with the method and route of the
first request: at most one row per client per hour, so a script that polls
cannot flood the trail. The check and the write hold a lock on the client in
the database, so two control planes record one row; each process also
remembers the clients it recorded, so a polling script does not reach the
database on every request. A use that cannot be recorded never fails its
request: it is logged as `admin_token_shared_use_unrecorded` with its address,
method and route, and the next request tries again.

A client is the address the control plane trusts for the request: the
`X-Forwarded-For` the shipped edge wrote, or any proxy's with
`AGENT_TRUST_PROXY_HEADERS` on, and otherwise the socket peer. A loopback,
private or link-local address, such as a proxy's or a tunnel's, is no one
client's own, and neither is a request without an address. There the client
is the address and a hash of the request's `User-Agent`, which the row's
details carry as `user_agent_hash`, so a second holder of the token behind the
same proxy is recorded when it sends another `User-Agent`. Clients behind one
proxy that send the same `User-Agent` share one row an hour. Only reads are
coalesced: each write still records its own row and is alerted.

Each such row, and each write made with the token, is logged as
`admin_token_shared_use` and sent to the alert webhook
(`AGENT_ALERT_WEBHOOK_URL`) when one is set, as the event
`admin_token_shared_use` with the address, method and route. Delivery runs in
the background, and a failed delivery is logged as
`admin_token_alert_delivery_failed` without the webhook's own words.

Code: [`api/admin_token_access.py`](../../apps/backend/cloud_agent/api/admin_token_access.py),
[`api/admin_tokens.py`](../../apps/backend/cloud_agent/api/admin_tokens.py) and
[`storage/repositories/admin_tokens.py`](../../apps/backend/cloud_agent/storage/repositories/admin_tokens.py).

## Enabling it

A deployment needs its own database, and every owner in it is one of its
accounts.

| Value | Purpose |
| --- | --- |
| `AGENT_LOCAL_SESSION_SECRET` | At least 32 random bytes. Keys the stored hashes of sessions, emailed tokens and abuse counters. The `keys` service generates it on a new installation with the bundled database. |
| `AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` | Required at startup. Encrypts personal model keys and other stored credentials, each in its own domain. A new deployment generates it into its settings. |
| `AGENT_MODEL_CONNECTIONS_ENABLED` | On unless `0`, `false` or `no`. When off, no model can be set up and no new turn starts, on any connection. |
| `AGENT_WEB_BASE_URL` | Seeds the **Web address** setting (Admin → Settings → General), which first-run setup also asks for. It is the only base for emailed links; a request's `Host` is never used. |
| `AGENT_PUBLIC_API_URL` | Seeds the **API address** setting, beside it: this API's public address, which OAuth callbacks name. |

Everything else is under **Sign-in** and **Email and SMS** in **Admin → Settings**, imported once from
its variable ([ENVIRONMENT.md](../../ENVIRONMENT.md)): public sign-up and
email verification, the approval policy (`manual`, or `domains` with the
**Domains that need no approval**), administrator notices and email addresses, the Terms of
Service, the session lifetime, the sign-in and sign-up limits, the email
transport (SMTP or Tencent SES), phone sign-in with Tencent
SMS, and Turnstile. Secrets are encrypted and never shown again. While
verification is required and no mail transport is set, email sign-up is
closed and account recovery answers 503; with verification off, sign-up works
without mail.

The web server must reach the same control plane (`AGENT_CONTROL_PLANE_URL`);
it reads `GET /v1/auth/config` and `GET /v1/auth/options` to learn what its
sign-in pages offer, and `GET /v1/session/me` to render a page for the reader
who asked for it. Hosts need nothing for accounts beyond their
control-plane, MCP and model-relay tunnels. In **Admin → Settings → Servers →
Server setup**, administrators select only the control-plane machine.

### The first administrator

Signing up first grants nothing. While no administrator exists, every
control-plane process logs a one-time setup code at startup
(`agent_local_setup_pending`, at WARNING). Exchange it at
`/setup/administrator` for an administrator that signs in with a login name
and needs no email. Wrong codes are limited to 10 per address in 15 minutes.
Creating an administrator any other way also closes setup.

With the deployment's database credential and local secret, you can do the
same from the command line. The password is read from standard input or a
prompt, never from the arguments:

```bash
python -m cloud_agent.deployment.bootstrap_admin --create-login-name ops < password.txt
python -m cloud_agent.deployment.bootstrap_admin --create-email a@lab.edu --member
python -m cloud_agent.deployment.bootstrap_admin --find-email admin@example.org
python -m cloud_agent.deployment.bootstrap_admin --account-id <id> --approve
```

`--create-*` makes a verified, approved account, which is an administrator
unless you pass `--member`. `--account-id` makes an existing verified account
an administrator; add `--approve` to approve its application first, since
only an approved account can administer. Each step is the audited action the
administration API uses, with the actor `deployment-bootstrap`.

An account whose proven email is listed in the **Always administrators**
setting (seeded by `AGENT_LOCAL_ADMIN_EMAILS`) is approved and made an
administrator when it signs in. Proven means that a link sent to the address
was followed (verification, an address change or a password reset), or that
the operator created the account. An address accepted while verification is
off is not proven, so listing it does not hand the console to whoever signs
up with it first; its holder proves it with a password reset, which also
removes any phone number or provider link the first sign-up added
([below](#identity-and-admission)). The list stays in charge: withdrawing a
listed account's administration or access, or declining it, is refused with
409 `listed_admin_address` until the address is off the list or the account
is suspended, because the next sign-in would grant it back.

### Importing accounts from FreeInference

A deployment can be seeded once with FreeInference's active users. Each
becomes an approved account that signs in with the same email, login name or
phone and the same password: both services use the same Argon2id parameters,
so the hash verifies unchanged. Nothing links the two accounts afterwards.

Export from the FreeInference database, read-only. Users pending approval,
rejected, suspended or deleted there are left out:

```bash
(umask 077; psql "$FREEINFERENCE_DATABASE_URL" -At -c "
  SELECT json_build_object(
    'email', email, 'email_verified', coalesce(email_verified, false),
    'login_name', login_name, 'phone', phone, 'phone_verified', phone_verified,
    'user_name', user_name, 'password_hash', password_hash)
  FROM users WHERE status = 'active' AND NOT hard_delete_pending
  ORDER BY created_at, id" > users.jsonl)
```

The file holds password hashes: keep it readable by its owner only, copy it
over SSH, and delete it after the import. Then, on the control plane:

```bash
python -m cloud_agent.deployment.import_accounts users.jsonl          # dry run
python -m cloud_agent.deployment.import_accounts users.jsonl --apply
```

Without `--apply` nothing is written. Both report how many accounts are (or
would be) imported, which lines were skipped and why, and what was dropped,
by line number only.

- An account any of whose identifiers already exists here is skipped whole,
  so a second run imports nothing twice.
- An email FreeInference verified counts as proven; an unverified one is
  imported unverified. A phone is imported only if verified, and a login name
  only with a password. A hash in another format is dropped, and its holder
  resets the password by email.
- Each account is created and approved in one transaction, audited as
  `agent.local_account.import` by `operator:account-import`. No mail is sent,
  no model connection is created, and the Terms are not recorded as accepted.

### Signing in with another service

A deployment can name one sign-in provider: another service whose people get
an account here with one click instead of registering again. The sign-in and
sign-up pages then offer **Continue with *Provider*** as an underlined link
under their own form, which stays the main way in, and the sign-in page shows
it with the form rather than a moment later; where email and phone sign-up are
both closed, it is the sign-up page's only button. The browser goes to the
provider's authorization page, where the person signs in there and continues.
The provider sends the browser back to `<web address>/sign-in/provider` with a
one-time code, which the control plane exchanges for a signed token naming the
person's account at the provider (its subject). It is the authorization code
flow with PKCE ([design](../agents/specs/2026-12-06-provider-sign-in.md)).

- **The first time**, no account here is linked to that subject, so one is
  created, linked and signed in. Continuing accepts the Terms. The account has
  no email, phone or password until its owner adds one. With **Approve sign-ups
  from this provider automatically** on, it is approved at once, audited as `sign-in-provider`;
  otherwise the approval policy applies as to any verified account, and under
  `manual` the person applies from the waiting-list page. While public sign-up
  is off (`accounts.signup_enabled`) no account is created, and none while
  **Allow sign-up with this provider** is off: Continue then signs in only to linked accounts,
  answers 403 `provider_not_linked_here` to anyone else, and the sign-up page
  does not offer it. Whether a mail
  transport is set does not matter: nothing is mailed, so where email sign-up
  is closed for want of one the sign-up page still offers **Continue**.
- **After that**, the linked account signs in, from any browser, with the
  refusals a password sign-in gives (`account_suspended`, `account_deleted`).
- **An account that already exists** links in **Account settings**: its owner
  confirms with the password, or a phone code for an account without one, and
  then signs in at the provider. An owner may start five links an hour. A
  provider account links to one account here, and an account to one provider
  account. Nothing is linked because an email or any other detail matches:
  someone with an account who presses Continue instead gets a second account,
  so the sign-in page says to link from Account settings.
- **Where the same service also makes accounts for models**
  ([one click](operations.md#one-click-where-the-provider-makes-the-account)),
  an owner has one account there
  ([design](../agents/specs/2026-12-29-separate-linked-accounts.md)). The
  account a setup makes is linked to its owner, unless they linked one
  already. Linking an account asks its owner, on the provider's page, to allow
  an API key too: their models then use that account, and a connection an
  earlier setup saved moves to it. **Account settings** shows this under the
  link: **Allow** for an account linked without that permission, and **Open
  account** for the one the models use. For an account a setup made, that opens
  the provider's page where the owner gives it an email and a password. Until
  they first sign in here with it, it does not count as a way in.
- **Unlinking** is allowed while the account keeps another way in: a phone, or
  a password with a login name or verified email. Its owner confirms it as for
  linking, with the password or, for an account without one, a code sent to
  its phone. It ends the account's other sessions. A phone counts only while
  phone sign-in is on. An account whose last review rejected or revoked it
  cannot unlink (409 `sign_in_method_kept`), so its owner cannot start over with
  a new account.
- **A closed account** keeps its link, as it keeps its other identifiers, so
  Continue answers `account_deleted` until an administrator erases the account;
  erasing frees the provider account to make a new one. Someone who made a
  second account by mistake can delete it and then link the provider from the
  first. The link moves if the owner closed the account, it has no email, login
  name or phone, no administrator had rejected or revoked it, and it holds no
  work: no conversation, skill, team or connection other than to models, only a
  profile and settings.
  Such an empty account can no longer be reopened, since nothing signs in to it.
  Any other closed account keeps its link and can be restored.
- **Linking a provider account that another account holds** is refused with the
  way out: `provider_identity_linked` (delete that account first),
  `provider_identity_in_use` (unlink it there first, after adding another way to
  sign in where it has none), `provider_identity_not_accepted` (that account was
  rejected or revoked and keeps the link: apply again with it, or ask an
  administrator) or `provider_identity_out_of_use` (that account is closed or suspended, and an
  administrator can restore or erase it).
- **An account that signs in only with the provider** confirms its own changes
  (a first password, an email, a phone number, deletion) by having signed in
  within the last ten minutes. Otherwise its owner signs out, continues with the provider
  again, and retries. Until it has an email or phone, the account is known by
  its id where deleting it asks for its identifier, and in Admin unless the
  provider names an email.

Configure it under **Admin → Settings → Sign-in → Single sign-on**: the name
the button shows, the authorization page, the token address, the keys address,
the issuer, and the client id (`cloud-agent` by default). Two switches decide
about new people: **Allow sign-up with this provider** (on by default) and
**Approve sign-ups from this provider automatically** (off by default). Each
URL must be HTTPS, without a query or fragment. Register `<web
address>/sign-in/provider` with the provider as an allowed redirect, exactly.
The web address must be set too, to the address people use: the browser always
comes back to it, so a sign-in started at another address the deployment
answers on first moves the browser to the same page there. With any of these
empty or unusable nothing is offered, and the routes answer 404
`sign_in_provider_unavailable`. None of these settings has an environment
variable. Each sign-in's PKCE verifier is kept encrypted with
`AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` until the browser comes back.

The provider implements the contract in the design:

- an authorization page that sends `code` and `state` back to the redirect;
- a token URL that takes `{code, code_verifier, client_id, redirect_uri}` as
  JSON and answers `{access_token}`, or 403 with
  `{"detail": {"error": {"type": "account_unavailable"}}}` when the person's
  account there may not sign in;
- an RS256 token carrying `iss` (the issuer), `aud` (the client id), `sub`,
  `iat` and `exp`, signed with a key of at least 2048 bits that the keys URL
  publishes as a JWKS. It may also carry `email` with `email_verified` set to
  `true`.

An `email` in the token is kept beside the link and replaced, or removed, at
each sign-in through it. **Admin → Users** shows it, finds accounts by it, and
names an account by it, marked "via sign-in provider", when the account has no
email, login name or phone of its own. It is there to read and nothing more: no
mail goes to it, and no account is matched, verified, approved or made an
administrator by it. An email that is
malformed, or that comes without `email_verified` set to `true`, is left out.
Unlinking or erasing the account removes it.

The keys are kept for five minutes and fetched again for an unknown key id at
most every 30 seconds. While the keys URL cannot be reached or answers with an
outage, keys fetched in the last hour are still used, and it is asked again
every 30 seconds. Any other answer without keys, or an address the rules below
refuse, drops the kept ones. The token is checked once and never stored. The token
and keys URLs are dialled under the address rules model connections are checked
with, without following redirects. A HybridInference Gateway implements this
contract: set `IDENTITY_ISSUER`, `IDENTITY_JWT_PRIVATE_KEY` and
`IDENTITY_ALLOWED_REDIRECTS` on the Gateway, and configure its console's
`/authorize` page, its `/v1/identity/token` and `/v1/identity/jwks`, and its
`IDENTITY_ISSUER` here.

A link is stored as the issuer and the subject together, so changing the
issuer setting orphans every link: their owners sign in another way and link
again. The review of an Issuer change says how many accounts it unlinks, how
many of them are administrators and whether you are one, and how many sign in
only with the provider and so cannot sign in to link again. **Save** waits for
that count; if the count fails, the review says so and the change can still be
saved. Clearing the issuer
unlinks nothing: provider sign-in is off until it is set, and links made at the
same issuer match again. The sign-in history records these sign-ins with the method `provider`
and the identifier `provider:<subject>`.

## Identity and admission

An identity is verified when the account has no unverified email and at least
one verified sign-in identity: a confirmed email, a login name (made by the
operator), a phone confirmed by code, or a link to the sign-in provider. Each
identity records what verified it in `verified_by`: `link` for a mailed link
or the code that came with it, `code` for a phone's code, `operator`,
`provider`, or `policy` for an email accepted unproven while verification is
off. Only `link` and `operator` prove
a mailbox, which the administrator address list and the signup domain list
require.

**Verify email addresses** (Admin → Settings → Sign-in, on by default)
decides how a new email address is verified. Off, sign-up accepts it at once,
as `policy`, and sends no link, so sign-up works without mail; the address
proves nothing until a link sent to it is followed. Accounts created while it
was on still verify their address.

A password reset that proves a `policy` email takes the account back from
whoever claimed the address first. Their display name, language, Terms
acceptance and application text are cleared. The account's phone number and
sign-in provider link are removed too, in the same transaction, because either
would still sign the claimant in; the `agent.local_account.reclaim` audit row
lists the kinds removed (`identities_removed`). The vendor sign-ins kept for
the account's chats are forgotten in the same transaction, as **Forget** under
**Settings → Models** does, because the holder's chats would otherwise start
signed in to the claimant's vendor accounts; the audit row lists those agents
(`kept_sign_ins_forgotten`). A chat the claimant left running can still keep a
sign-in made in it when its turn ends, and **Settings → Models** then lists it,
by the account it signs in to, for the holder to forget. A pending application
returns to not applied, and the reset page and an `account_reclaimed` mail tell
the holder. Administrators' decisions, the sign-in history and Agent data stay;
a holder who finds work that is not theirs can delete the account or ask an
administrator to erase it. A reset of an address already proven, by a link or
the operator, is the holder's own and removes nothing.

The view `agent_local_account_access` answers whether an account is verified,
may sign in and may use Agent. Every SQL gate reads it, and an account missing
a row has no access.

| Account | Signs in | Owner routes, tasks, terminals, MCP | Administration |
|---|---|---|---|
| Identity unverified | Verification and recovery only | No | No |
| Verified, not applied or pending | Yes | No | No |
| Verified, approved | Yes | Yes, with ownership checks | No |
| Verified, rejected or revoked | Yes, sees the reason and may apply again | No | No |
| Approved and marked administrator | Yes | Yes | Yes |
| Suspended | No; every session is revoked | No | No |
| Closed (stored as `deleted`) | No; signed out everywhere, links ended | No | No |

With the `domains` policy, an account whose proven email domain is on the
list (exactly, or under a `*.` entry) is approved, audited as
`signup-policy`, as soon as it is verified. With an empty list every verified
account is approved, phone accounts included; otherwise a phone account, which
has no domain, waits for review. The list is the setting **Domains that need no
approval** (`accounts.signup_domains`), which **Settings → Sign-in** shows while
the policy is `domains`. An entry is a domain such as `example.edu`, or
`*.example.edu` for its subdomains without the domain itself; it is saved in lower
case, and an international one in its `xn--` form. A change of the list or of the
policy counts for every account that is verified after it was saved, as one of
**Approve sign-ups from this provider automatically** does. While the saved settings
cannot be read, no account is verified, and an emailed link or code still works
afterwards. The audit record of a change names the domains it added and removed. The
policy never approves an account that was rejected or whose access was withdrawn:
when it applies again, it waits for an administrator.

The administrator flag grants nothing on its own, and granting it never
approves an account. Suspension revokes the account's sessions, clears the
flag and turns an approval into a revocation. Restoring lets the account sign
in and apply again, and grants nothing back. Administrators cannot suspend
themselves or remove their own access; `ADMIN_TOKEN` can.

Every account or admission change increments the account's `version`
(`WaitlistEntry.version`). An administrator action names the version it read
and is refused with 409 `version_conflict` if the account changed since. The
change and its `agent_admin_audit_log` row commit together; if the row cannot
be written, the change still commits and the Audit log page counts the miss.
The row keeps the states, version, reason and both names as they were, and
never a password, hash or token. The acting administrator's own permission is
checked again in that transaction (`actor_not_admin`).

## Sessions and credentials

- The session cookie, `__Host-cloud_agent_local_session` (plain
  `cloud_agent_local_session` where cookies are not `Secure`), is `HttpOnly`
  and `SameSite=Lax`, and names a browser. A browser holds up to five
  signed-in accounts, each with its own session row; past five, sign-in
  answers `browser_full`. Every sign-in rotates the cookie. Switching needs no
  password while the chosen account's session lasts.
- The web server reads the session once for each page load
  (`session.server.ts`), forwarding the session cookie and nothing else, so
  that the page arrives with the app's frame in the reader's language. The
  answer goes into that one page and is never cached. Without an answer in
  400 ms, the browser alone reads the session. It reads it on every page load,
  and its answer wins. A page that the router kept never brings back an
  account that signed out or was switched away from (`requestFacts.ts`).
  `GET /v1/session/me` sets no cookie, which the web server could not pass on.
- Each web app request names the account its tab shows (`X-Agent-Account`;
  streams use `agent_account`). Once the browser's active account is another,
  the request is refused with 409 `account_switched` and the tab reloads, so a
  stale tab never acts as the next account.
- A browser that signed in to an account before carries a signed device
  cookie (`__Host-cloud_agent_device`) and has its own sign-in window, so
  others guessing that account's password from the same address cannot lock it
  out there. All browsers recognized for an account also share one window. Once
  that is full they are not refused, but count like any other browser.
- A link proves a mailbox, not that whoever follows it chose the account's
  password, so `POST /v1/auth/verify-email` redeems a link only for the
  account's own: the browser that signed the account up or gave its password
  at a refused sign-in (a verification link), a browser signed in to the
  account, or whoever sends the account's `password` with the token. Anyone
  else is refused with 403 `verification_needs_password`, which leaves the link
  usable, and the page asks for the password and offers a reset, whose link
  works in any browser and verifies the address too. A password sent there
  counts against the sign-in limits, and a wrong one is recorded as a failed
  sign-in.
- A verification mail also shows a six-digit code, for an owner who reads it
  on another device. `POST /v1/auth/verify-email/code` takes the code with the
  address, and from the same people as its link: the browser that signed the
  account up or gave its password at a refused sign-in, a browser signed in to
  the account, or whoever sends the account's `password`, which counts as for
  a link. Anyone else is refused with 403 `verification_needs_password`, which
  leaves the code usable, and an address with no account is answered as an
  account whose password was not given or is wrong. The code is its link's: it
  expires, is replaced and is spent with it, and a right one verifies the
  address as following the link does. The database keeps only its HMAC, bound
  to the account. A code allows five checks, right or wrong, after which only
  its link works. An account may enter twenty wrong codes in its life, over
  every mail it is sent, counted on the account row so that neither a resend
  nor a new day nor the sweep of expired links resets them; after that the
  route answers 403 `email_link_required` and only a link proves the address.
  Without that cap, whoever signed up first with another person's address
  could ask for a new code each day and guess on for as long as the account
  lasted, to prove an address that is not theirs.
- A code never proves a listed administrator address
  (`accounts.admin_emails`): proving it makes the account an administrator at
  its next sign-in, which a six-digit code must not decide. Nor does it prove
  an address on a domain the `domains` approval policy lists: proving it
  approves the account, and whoever signs up many addresses on such a domain would
  get guesses at each one's code. Verification mail to such an address shows
  no code, and the code route answers 403 `email_link_required`; its link,
  256 random bits, still works.
- Mail shows the code where it can: SMTP always, and Tencent SES once
  `accounts.tencent_ses_template_verification_code` names a template approved
  with `{{code}}` beside `{{link}}` and `{{site_name}}`. Otherwise verification
  mail carries its link alone, `GET /v1/auth/options` answers
  `email_code: false`, the pages ask for no code, and the code route answers
  404 `email_code_unavailable`.
- A sign-up that mails a verification link gives the browser the sign-up
  cookie, `__Host-cloud_agent_signup` (plain `cloud_agent_signup` where cookies
  are not `Secure`), `HttpOnly` and `SameSite=Lax`, for seven days. It keeps up
  to five entries, each the HMAC of a fixed label and the new account's id
  under a key derived from `AGENT_LOCAL_SESSION_SECRET`, or random bytes of the
  same form when the address already had an account, so the answer still tells
  nothing. A sign-in refused with `email_not_verified` proved the password, so
  it adds the account's entry the same way, and the link the refusal sends the
  owner to opens in that browser. An entry grants nothing on its own.
- Passwords use HybridInference's Argon2id parameters and rules. Hashing runs
  on four threads with at most 64 waiting; beyond that a request gets 503.
- A session value is `cals1.` plus 256 random bits, and the database keeps
  only its HMAC, keyed from `AGENT_LOCAL_SESSION_SECRET`. A session lasts 30
  days by default (`accounts.session_ttl_days`), is never extended, and ends
  at sign-out, a password change or reset, suspension, or the account's
  closing.
- Opening a session locks the account row before checking the password, so a
  concurrent reset or suspension always wins.
- No recipient address, link or code is ever logged.

Abuse limits are fixed-window counters in Postgres, shared by every worker and
replica and keyed by hashes of the normalized identifier:

| Limit | Default |
|---|---|
| Sign-in (settings) | 5 per identifier and address, and 50 per identifier, in 15 minutes; 20 per address in an hour. For recognized browsers instead 5 each, and 50 per identifier, in 15 minutes |
| Sign-up (settings) | 5 per address in an hour and 10 in a day; one shared budget for sign-ups whose address cannot be told |
| Mail | 3 per email in an hour and 10 in a day; 10 per address in an hour |
| Token redemption | 30 per address in 15 minutes |
| Verification codes | 5 checks per code; 10 per account in a day; 20 wrong per account, ever; 30 per address in an hour |
| Sign-in provider | 20 started and 20 returned per address in 15 minutes; 5 links started per account in an hour; 50 new accounts per address in an hour and 100 in a day (settings), in place of the sign-up limits. A new account whose address cannot be told counts against the budget sign-ups share |
| Phone codes (settings) | One per 60 seconds per number; 5 an hour and 10 a day per number; 20 an hour and 100 a day per address; 5 checks per code |

A request from a loopback, private or link-local address is a proxy's or a
local network's, not one client's, and has no per-address windows of its own
(see [The edge and request logs](operations.md#the-edge-and-request-logs)).
Sign-in attempts, verification-code checks, mail and phone-code sends from all
such addresses share one window per limit instead, at ten times that limit, which caps what is spread
across many accounts, mailboxes or numbers. Token redemption, the setup code,
phone-code checks and the sign-in provider count them in none: their tokens
and codes cannot be guessed, or are limited per number, and a shared window
would only let one caller lock everyone out.

A sign-up counts toward the limits per email only once it would mail that
address: after the terms, the captcha, the address and the password are
accepted. The limits per address come first, so they also bound the captcha
checks.

A phone-code request counts before its captcha is checked, in a window of its
own: three times the codes its address may ask for in an hour. That bounds the
captcha checks, and a failed one uses up none of the address's codes. A request
without an address of its own has no such window either.

A code request refused by its 60-second wait uses up nothing of the number's
hourly and daily limits. One past the wait counts whether or not a code is
sent, and a closed account's number is answered as one without an account, so
the limits tell nothing about who has one. A number's checks count only while a
code asked for it is unexpired, so guesses made before then cannot lock its
owner out.

The sign-in history keeps the first refused sign-in from an address in each 15
minutes, not every one, and likewise the first phone code tried when none was
outstanding.

## The HTTP surface

Errors use the usual envelope, `{"detail": {"error": {"type", "message"}}}`.
Every response is `no-store`, and a 422 names fields and rules without
repeating a password or token.

| Route | Notes |
|---|---|
| `GET /v1/auth/config`, `GET /v1/auth/options` | Public. Whether sign-up is open (`{signup_enabled}`) and the sign-in provider's name (`sign_in_provider`), which the web server renders the sign-in page with; and what the account pages offer: sign-up methods, mail and whether its verification mail shows a code (`email_code`), phone policy, Turnstile key, Terms, pending setup, the browser limit, and the sign-in provider's name |
| `POST /v1/auth/signup` | `{email, password, user_name?, use_case?, accepted_tos, accepted_confirmations?, turnstile_token?}`. 400 `confirmations_required` unless `accepted_confirmations` has the id of every statement in the deployment's [`confirmations.yaml`](../../ENVIRONMENT.md#site-content-files), which `/phone/signup` checks too. Always `{ok: true}`; a registered address gets a password-reset link instead of a second account. If that address is not yet proven, the verification links already sent to it stop working: whoever signed up first chose the password they would prove it for. Disposable and reserved domains are refused, and a `use_case` also submits the Agent application |
| `POST /v1/auth/login` | `{identifier, password}`; `identifier` is an email address or a login name. `invalid_credentials` for an unknown identifier and a wrong password alike; `account_deleted`, `account_suspended` and `email_not_verified` only after the right password. `email_not_verified` also gives the browser the account's [sign-up cookie](#sessions-and-credentials) entry |
| `POST /v1/auth/phone/code`, `/phone/signup`, `/phone/login` | A six-digit code bound to its purpose, number and account, with the same answer for every number. The answer comes before the text message goes out, so one the provider refuses is only logged, as `agent_sms_send_failed` or `agent_sms_not_accepted`. Only a code to the account's own number is waited for, and answers 503 `sms_failed` when it was refused. Each code request carries its own Turnstile token when Turnstile is configured |
| `POST /v1/auth/verify-email`, `/resend-verification`, `/forgot-password`, `/reset-password` | `{ok: true}`. Tokens are single-use and expire (24 hours to verify or bind, 1 hour to reset); a newer token replaces older ones. `verify-email` takes `{token, password?}` and redeems a link only for the account's own ([above](#sessions-and-credentials)), otherwise 403 `verification_needs_password`. A reset verifies the email and ends every session |
| `POST /v1/auth/verify-email/code` | `{email, code, password?}`; `{ok: true}`, without signing in. The code of the latest verification mail, taken only from the account's own ([above](#sessions-and-credentials)), otherwise 403 `verification_needs_password`. 400 `invalid_code` for a code that is wrong, expired, used, replaced or checked five times; 403 `email_link_required` for a listed administrator address, an address on a listed sign-up domain, or an account that has entered twenty wrong codes, which only the link verifies; 404 `email_code_unavailable` where mail shows no code |
| `GET /v1/auth/accounts`, `POST /v1/auth/switch`, `DELETE /v1/auth/accounts/{id}`, `POST /v1/auth/logout-all` | The browser's signed-in accounts: list, switch, sign one out, sign all out |
| `GET /v1/auth/account`, `POST /v1/auth/account/password`, `/email`, `/phone`, `/delete`, `DELETE /v1/auth/account/phone`, `/provider`, `PUT /v1/auth/account/locale` | [The owner's own changes](#the-owners-own-changes). Each change but the language carries the proof, `{password?, phone_code?}`, in its JSON body, the two `DELETE`s included |
| `POST /v1/auth/provider/start`, `/provider/link`, `/provider/finish` | [Signing in with another service](#signing-in-with-another-service). `start` (`{accepted_tos}`) and `link` (`{password?, phone_code?}`) answer `{authorization_url}`; `finish` (`{code, state}`) answers `{outcome, session?}`, the outcome being `signed_in`, `created` or `linked`. A sign-in finishes only in the browser that started it, which an `HttpOnly` cookie binds |
| `GET /v1/auth/provider/account`, `POST /v1/auth/provider/open` | Whether the linked account serves the owner's models: `{models}` is `given`, `needed` or `off`. `open` (`{password?, phone_code?}`) answers `{authorization_url}`, where the owner opens that account; 409 `provider_not_linked` when it does not |
| `POST /v1/auth/setup/admin` | First-run setup |
| `GET /v1/session/me`, `POST /v1/session/logout` | The account (`id`, `agent_access`, `email`, `waitlist`, `identity`, `is_local_admin`); sign the browser's active account out |
| `GET`/`POST /v1/waitlist` | A verified account's application. Submitting again while pending changes nothing |
| `GET /v1/admin/accounts` | Search (`q`) and filter (`status`, `account_status`, `team`, `admin`, `sort`), with counts per state and per pair of states (`admission:revoked,status:active`). Each account has its teams and `last_active_at`; `admin_by_setting` says that its proven email is in `accounts.admin_emails`; an application waiting for review also has `same_name`, the number of other accounts with its name and the first three of them |
| `GET /v1/admin/accounts/listed-administrators` | The accounts at an address of `accounts.admin_emails` that are no administrators yet, and `without_account`, how many of its addresses no account has |
| `GET /v1/admin/accounts/{id}` | One account as the list shows it, for its page; 404 `not_found` for an id no account has |
| `GET /v1/admin/accounts/lookup` | Accounts without what the list adds (teams, last activity, counts): those behind up to 200 `id`s, in the order asked, or the newest `limit` (20 at most) that `q` finds in the list. Exactly one of `id` and `q`, else 422 `invalid_lookup` |
| `PATCH /v1/admin/accounts/{id}` | `approve`, `reject`, `revoke`, `suspend`, `restore`, `grant_admin`, `revoke_admin`, `delete` (**Close account** in the console) or `resume` (**Reopen account**), at `expected_version`. Approval and rejection are mailed |
| `PATCH /v1/admin/accounts/{id}/values` | What administrators set for one account, saved together or not at all at `expected_version`. `running_turns` is its own [limit on running turns](operations.md#running-turns-per-user): `{mode: "default"}` follows the setting, `{mode: "unlimited"}` sets no limit, and `{mode: "limited", limit}` sets a number. Each account read answers it with the setting as `default_limit` (`null` for no limit). `admin_note` is never shown to the account; `suspension_message` is shown at sign-in. A value left out stays as it is. `null` clears a value, and so does an empty text; without its own limit the account follows the setting. A value that is as it was is not recorded, and where nothing differs the version stays. An erased account takes none (409). `note`, of at most 300 characters, says why in the audit log |
| `GET /v1/admin/accounts/{id}/login-events`, `POST /{id}/erase`, `GET /{id}/teams`, `POST /{id}/teams/{team}/transfer` | Sign-in history, erasure, and the teams a closed account owns |
| `GET /v1/admin/accounts/{id}/impact`, `GET /v1/admin/accounts/provider-links?issuer=`, `GET /v1/admin/accounts/github-tokens` | What withdrawing access, suspending, closing or erasing the account would reach, counted now ([below](#what-an-action-reaches)); the accounts linked at an issuer, which the review of an Issuer change counts; how many users have a GitHub token saved, which the review of a new GitHub API address counts. All only read |
| `GET /v1/admin/accounts/{id}/credentials` | [What the account has connected](#what-an-account-has-connected), read-only and without any secret; 404 `not_found` for an id no account has |
| `GET`/`POST /v1/admin/accounts/signup-domains`, `DELETE /v1/admin/accounts/signup-domains/{domain}` | The domains that need no approval, as the page before the setting asks for them. They write the setting, and go in a later release |
| `GET /v1/admin/accounts/login-events?before=`, `DELETE /v1/admin/accounts/login-events` | How many sign-in events are older than a moment, and when the oldest of all was; deleting them. The deletion takes exactly one of `before`, `older_than_days`, which counts back from now, and `account_id`, for all of one account; 400 `invalid_purge` otherwise, and for a `before` within the last day |
| `/v1/admin/account-mail` | [Mail to accounts](#mail-to-accounts): `POST /preview`, `POST /test`, `GET /audience`, create (`request_key?`, 409 `request_key_reused`), list, detail and cancel |
| `GET`/`POST /v1/admin/admin-tokens`, `POST /v1/admin/admin-tokens/{id}/revoke` | [Admin tokens](#admin-tokens): list, create (`{name, purpose, scope, expires_in_days?, owner_account_id?}`, 201 with the `secret`, 409 `admin_token_name_taken` or `admin_token_owner_not_admin`) and revoke; 500 `admin_token_audit_failed` changes nothing. An administrator's session or `ADMIN_TOKEN` only |

Mail links carry their token in the URL fragment (`/verify-email#token=…`,
`/reset-password#token=…`), which a browser never sends to a server, so it
stays out of access logs. The page sends the token in a POST; following a link
changes nothing by itself. Every unsafe `/v1/auth/*` request passes the
cross-site write guard, with or without a cookie, and needs a JSON body;
otherwise a cross-site sign-in could put an attacker's account in the victim's
browser.

## The owner's own changes

Each change is proven again the way the account signs in: with its current
password, counted against the sign-in limits, or for an account without one, a
code sent to its verified phone. An account that signs in only with the
sign-in provider proves it by a sign-in with the provider in the last ten
minutes. A session alone proves nothing: one lifted from a shared computer
would otherwise add its holder's own way in, which a later password change or
reset would not take away. Each code is bound to the change it confirms
(`set_password`, `bind_email`, `delete_account`, `link_provider`,
`unlink_provider`, `remove_phone`).

| Change | Rules |
|---|---|
| Password | Change it, or set a phone or provider account's first one. The Account page offers a first password only once the account has an email or login name to sign in with: from then on every change asks for the password, never for a phone code, and only an email can reset a forgotten one. Other sessions end, open reset and email-change links stop working, and a verified email is told |
| Email | A link goes to the new address, which replaces the old one only when followed. The old address is told and its reset links stop working. Whether an address is taken is answered only after the proof, and each request counts against the mail limits |
| Phone | Bind a number to an account that has none, with the code sent to it and the proof (the number has no code for that yet). Remove it with the proof while another way in remains, which ends the other sessions; a number is never replaced, so another is bound after removing it. The provider link counts as a way in only while the deployment offers that provider. An account whose last review rejected or revoked it keeps its number (409 `sign_in_method_kept`) |
| Sign-in provider | Link with the proof and a sign-in at the provider; unlink with the proof while another way in remains, which ends the other sessions; not after a rejection or revocation, as for the phone |
| Delete | Type the account's identifier and give the proof. An administrator cannot delete their own account. The account is closed, as an administrator closes one (below) |
| Language | Kept with the account; the latest choice wins, including one made in this browser while signed out. One account's choice never moves to another account in the same browser |

## Closing and erasing

An administrator closes an account with **Close account**, the API's `delete`
action, and its owner by deleting it from Account settings. Either marks it
`deleted`, the state People shows as **Closed**. The same transaction revokes
every session, takes the account off every browser, ends open links and phone
codes, turns approval into revocation, writes an audit row, and opens a
termination record that stops its work
([below](#stopping-an-accounts-work)). Its data stays. Once that cleanup is
acknowledged, an administrator may reopen the account with **Reopen account**,
the API's `resume`: it can sign in again, without Agent access. The audit log
words these rows, older ones included, as closing and reopening; their stored
actions stay `delete` and `resume`. An erased account keeps the `deleted` state,
so the audit log reads its `erased_at` to tell the two apart: beside the name of
an account closed after a row was written it says _since closed_, and beside one
erased since, _since erased_.

An administrator may then erase it by typing its account id, shown in the
dialog, before the red **Erase account** button enables; the erased data cannot
be recovered. Erasure is
refused with `erase_blocked` until the account is closed, its termination
acknowledged, none of its turns queued, running or resident, and every sandbox
it owns deleted. It is also refused with `host_cleanup_pending`, naming the
runs and hosts, while a host still has to clean up one of the account's
environment runs, or one of its environment actions is still running; an
offline host does so when it reconnects.

A sandbox that moved to another server may have left its container on each server
it was on. Erasure first checks that every row of the account can be erased, and
only then has those servers delete it. One that does not confirm it refuses the
erasure with `host_cleanup_pending`, which names it: erase again once it is online,
or remove it from the pool if it will not return. A container still running is not
deleted: the refusal names it, to be stopped on its server first. A server that
confirmed holding nothing is asked again only if the sandbox was on it again since,
as after the account was reopened.

A move of a server can leave another server with a copy of its files. Erasure is then
refused with `host_cleanup_pending`, which names that server, until the move has deleted the
copy or the server has ended. See
[replacing a server](operations-compute.md).

A server removed from the pool is never asked again, so erasure does not wait for
it. The files it still holds cannot be deleted from here. The panel, before and
after the erasure, and the erasure's audit row (`left_on_removed_hosts`) name each
such server, with the containers of the sandboxes that were on it and of the
environment runs it never reported clean. Delete those containers on the server, and
what an earlier move set aside of them below `/var/lib/containerd/cloud-agent-kept`, or
wipe its disk, to finish the erasure. Wipe a removed server before enrolling it
again: the control plane no longer knows the containers of an erased account and
does not delete them. A server whose machine the provider confirmed gone is not
named while its record is kept.

Teams are settled first. A team the account owns alone is deleted. A team
other members still use refuses erasure (`team_transfer_required`) until an
administrator hands it to a member from the account's review panel, choosing
the member first; no member is chosen for you. A member whose account may not
use Agent cannot take it (`owner_not_admitted`), and the panel counts those it
leaves out. If no member can take the team, restore or approve one of them, or
erase the closed ones first.
Invitations the account issued are revoked, and a team environment it made
stays with the team, recorded as the team owner's. An environment it made in a
team since deleted is erased with its scripts and values. The conversations
former members ran on it already refuse new turns; they lose the pinned
configuration and the copies of its values, a repository default naming it is
cleared, and hosts delete the snapshots those members built from it.

Erasure removes every row of the account's Agent data and never another
owner's row; any other row of another owner that refers to the account's data
blocks it. The history of its deleted sandboxes, and the goal wakeups and
operation measurements of its conversations, go too. Identifiers, password,
sessions, tokens, codes, sign-in events and mail recipients go too. The admin audit trail keeps every row about the account.
The account row stays as an erased tombstone that every gate denies and that
can never be reopened. The erasure's own audit row lists what was removed and
the sandbox deletion archives and environment snapshots left in the bucket,
which follow the bucket's retention policy: no host learns to delete those
snapshots once their rows are gone. Ids in columns that name a person without owning a row
(team owners and creators, team audit actors and targets, invitation creators,
join-request deciders) stay, and resolve to nobody.

The services' logs are personal data, and erasing an account does not reach them.
Their lines name tasks, conversations and sandboxes by id, and a conversation's
id leads to its owner, through other lines and on GitHub, where its branch is
named after it. They end when Docker deletes them, which keeps at most five files
of 100 MB for each service ([The edge and request
logs](operations.md#the-edge-and-request-logs)), or when whoever keeps them
longer deletes them.

### What an action reaches

In the question that each of these four asks, **Compare Withdraw access,
Suspend, Close and Erase** opens this table:

| | Withdraw access | Suspend | Close | Erase |
|---|---|---|---|---|
| Can sign in | Yes, to see the decision and apply again | No; shown the suspension message | No; signed out and taken off every browser | No, never again |
| Agent access | Withdrawn, administrator too | Withdrawn, administrator too | Withdrawn, administrator too | None; the account is gone |
| Running work | Stopped | Stopped | Stopped | Must have stopped first |
| Data kept | Yes | Yes | Yes | No; only the audit log, sandbox archives, environment snapshots and files on removed servers stay |
| Undone by | Approve access again | Restore account, then approve access | Reopen account, then approve access | Nothing: it cannot be undone |

The confirmation of **Withdraw access**, **Suspend account** and **Close
account** reads `GET /v1/admin/accounts/{id}/impact` each time it opens and
lists what the action stops, counted then: running and queued turns, sandboxes
whose agents and terminals it closes (their files stay), environment tests,
prebuilds and actions, waiting messages, active goals, the sessions that
suspending or closing signs out, and the teams the account owns alone and with
other members. A count of zero is said in words, such as _No running turns_. The
confirm button waits for each count; if the count fails, the confirmation says
so and the action can still be confirmed.

**Erase permanently**, in the menu of a closed account, lists what erasure still
waits for, marked: turns not yet stopped, a termination pass not yet finished,
sandboxes not deleted, environment runs waiting for their host to clean up,
environment actions still running, and teams other members use. It also lists
what erasure settles: the teams the account owns alone, which are deleted, the
team environments it made, which stay with their teams, the sandbox archives and
environment snapshots that stay in the bucket, the servers asked to delete any
copies moved sandboxes left there, and the files that stay on removed servers.
The counts are read again after a team is handed over or an erasure is refused,
and every 5 seconds while the account's work is still being stopped (turns, the
termination pass, running sandboxes, host cleanup or environment actions), until
nothing of it is left or the question closes. Both reads write nothing, and each
action checks again when it applies.

## Mail to accounts

Administrators mail active or suspended accounts under **Admin → Users →
Announcements**, chosen by account state and application state, with a
ready-made message (maintenance, new feature) or a subject and a Markdown body
(raw HTML is not rendered). The page previews the message and counts its
recipients as it is written. They send a test to themselves, then send now or
at a chosen time: the page previews the message once more and asks them to
confirm the count. A message that has not gone out yet can be cancelled on its
own page, which also shows its text, how many the mail server accepted, and what
became of it at each address, those not confirmed first.

An accepted email may still be returned or filtered later. One that is not confirmed was
refused, or the connection broke before the answer, so it may have arrived. A recipient
whose address is no longer in use by the time the message goes out is skipped. One whose
account is erased before the message is finished is counted as erased, and its outcome is
not kept. The counts are stored when a message is finished, so a later erasure does not
change them.

A create can carry a `request_key`, which its caller chooses for one message and
repeats when it tries again. A create whose key is known answers with the message
that exists, as it stands now, and mails nobody again; with another subject, text,
audience or time it is refused with `request_key_reused`. With `repeat_only` a create whose
key is not known is refused with `not_created` and makes nothing. The page sends one key for each
draft, so a send whose answer was lost can be repeated. When the chosen time has passed
since, it asks with `repeat_only`. A create without a key makes a
message each time.

The recipients are fixed when the message is created, and only verified
addresses receive it. A message the transport would refuse is refused at
preview, with the reason: Tencent SES sends only approved templates, and a
message without its own goes through the notice template, whose variables are
limited to 800 bytes. SMTP takes any message.

Mail about one account (links, codes, decisions, notices) is sent after the
response. When the mail server answers with a temporary refusal (`4xx`) or
cannot be reached, the message is tried again after 30 seconds, 2 minutes and
8 minutes. A permanent refusal is never tried again, nor is a message whose
connection broke while it was handed over, since it may have arrived. Right
before each attempt the service asks the database whether the message is still
due. A link that was used or replaced by a newer one is dropped, and so is any
message about an account that has been erased or no longer has that address.

A process hands over at most eight messages at once; others wait for their turn.
At most 200 messages wait for a further attempt per process, and a restart drops
them; the log says `agent_account_mail_given_up` for each message given up. A
message to many accounts and an administrator's test message are tried once.

Through Tencent SES, a use case or a reason for a refusal that does not fit the
800 bytes is cut and ends in "…"; the whole text stays on the People page and,
for the reason, on the applicant's waiting-list page.

An international domain is mailed, and compared with the signup domain list, in
its `xn--` form. The list takes either form.

One process at a time sends a message, under a claim another process may take
over once it is 15 minutes old. Each recipient's outcome is recorded as soon as
their message is handed over, so a stopped sender resends nothing; at most the
one message in flight when the claim changed hands can arrive twice. Accounts
closed since are skipped.

## Stopping an account's work

Revoking, suspending or closing an account opens a termination record
(`agent_local_access_terminations`) for the new version in the same
transaction. From that commit, every new owner request, claim, goal round,
waiting message, residency establishment and residency heartbeat is refused,
so an attempt admitted earlier cannot start or extend a residency.

`terminate_owner_access` (`application/accounts/owner_termination.py`) then stops the
running work through the paths that already end work safely. It cancels
queued turns, asks running turns to stop, pauses waiting messages and active
goals, cancels environment tests and prebuilds, stops environment actions,
releases every residency and closes the released member processes. In each
sandbox group whose members all belong to the account, it freezes the group's
terminals, kills them and lifts the freeze. Groups shared with another owner's
chat are never touched.

A background pass retries open records every 30 seconds, up to 50 accounts per
pass, under a per-account advisory lock. It takes the records never attempted
first, then those waiting longest since their last attempt, and stops work left
without a record alongside them. A record open for more than ten minutes is
retried less and less often, down to every ten minutes. An attempt waits at most 5 seconds for hosts
to close member processes and 10 seconds for each sandbox group's terminals, so
a host that never answers does not keep the pass from other accounts. The pass
closes a record once terminal cleanup is acknowledged and none of the account's
turns runs. Approving the account or granting it administration needs that lock
and no open record (otherwise 409 `access_cleanup_pending`), so a late pass
never stops work that a newer approval allows. Restoring access replays nothing: cancelled turns
stay cancelled, and paused goals and queues wait for their owner. Completion has
no wall-clock deadline: a failing host or a backlog delays it, and the open
record keeps blocking re-approval. So does a server whose sandbox manager address
is refused, until the address is right again. A server that never gave an address
serves no terminals and is not waited for. Neither is a removed one whose address
is refused, or that gives no answer an hour after the record was opened;
`agent_owner_terminal_cleanup_given_up` then names it. One that still answers has
to end the terminals.

A record still open after ten minutes is logged as the error
`account_access_cleanup_stalled` and sent to the alert webhook with the account,
how long it has been open and how the last attempt ended, and again once a day. A
delivery that fails is tried again at the next attempt. The warnings
`agent_owner_terminal_cleanup_failed` name the server that has not acknowledged.
Bring that server back, correct its address, or remove it.

| Work | When it is refused or checked (default settings) |
|---|---|
| New requests, claims, goal rounds, waiting messages, residency establishment and heartbeats | Refused from the commit |
| Open owner event, change and terminal streams | Re-checked every 30 s (`LOCAL_STREAM_RECHECK_S`), between frames |
| A running turn | Asked to stop by the first pass; it stops at its host's next upload of the turn's log (while the turn reports output) or heartbeat (every 30 s), or when its 120 s attempt lease lapses if the host is silent |
| Resident member processes | Closed by a pass, or at the host's next residency heartbeat, which no longer extends them |
| Group terminals and environment actions | Killed by a pass; retried at each check until the host acknowledges |

## What an account has connected

An account's page lists every stored credential the account holds, so an
administrator can see what a suspended or withdrawn account could still use if
it got access back. `GET /v1/admin/accounts/{id}/credentials`
([`application/accounts/account_credentials.py`](../../apps/backend/cloud_agent/application/accounts/account_credentials.py))
answers administrators only, like the other account routes, and writes no
audit row, as no other read of an account does. Its read selects no secret
column, and nothing on the page uses, changes or revokes a credential.

| Kind | Named by | Added | Last used |
|---|---|---|---|
| Model API key (`model_key`) | Its name and Base URL. The key is write-only and nothing records a hint of it | When it was saved | The newest turn started on it |
| Kept agent sign-in (`kept_sign_in`) | The agent and its vendor account | When its current copy was stored; each refresh of the sign-in stores a new one | The newest turn on that agent's subscription |
| GitHub, GitLab | The user it connected as, and GitLab's profile address | When it was connected | Not recorded |
| MCP connection (`mcp`) | Its label and URL, with a static key's hint (`ab****yz`) or the account an OAuth sign-in signed in as | When it was added | Not recorded |
| SSH server (`ssh_server`) | Its name, `user@address:port` and the SHA-256 fingerprint of the platform's key | When it was added | Not recorded |

A model key or MCP connection its owner turned off, and a sign-in kept for an
agent the deployment no longer keeps sign-ins for, are marked **Off**. Deleted
model and MCP connections, archived SSH servers and forgotten sign-ins are left
out, since nothing can use them again. A connection that stores no credential is
left out as well: a GitHub connection whose token GitHub refused, which its
owner's page shows as not connected, and an MCP connection with no key, token,
client secret or program key, such as one without authentication or one whose
OAuth sign-in was never completed. A Fork's copied turns ran on nothing and are
not counted as use. Environment variables and Secrets are not on the list.

Withdrawing access, suspending and closing the account change none of these.
They stop the account's work ([above](#stopping-an-accounts-work)), and since
only a running turn or the owner's own request uses a credential, none is used
after that. Each stays stored until the account is erased, which removes it
with the rest of the account's Agent data, and nothing is revoked at GitHub,
GitLab, a model provider or a vendor. The (i) beside the list's heading says
this.
Revoking a credential from here is not built.

## Models

After approval, an owner adds a model connection under **Settings → Models**
(`/settings/models`): a provider's Base URL, API key and model IDs, then
**Verify and save**. A failed check saves nothing, and only the owner can use
the connection. A deployment may also provide models under **Admin → Settings
→ Models**. Their key stays in the control plane, and every admitted owner can
use the models it lists ([Provided models](operations.md#provided-models)).

There is no per-account quota or allowance. Costs and limits belong to the
provider key, the owner's or the deployment's, and separate Cloud Agent
accounts do not get separate provider quotas: keys from one provider account
share its allowance. Cloud Agent's sandbox and concurrency limits are
separate.

`GET /v1/config` lists the provided sources and the owner's usable
connections, and sets `model_connection_required: true` when neither offers a
model. A task records its model ID and connection ID, and follow-ups, queued
turns, goals, Fork and residency keep that source; an unavailable connection
never falls back to a same-named model elsewhere. A turn runs at Auto unless
the owner picks a [reasoning level](#reasoning-levels) that the provider's
model listing declares and the agent's CLI can send. See
[owner model connections](operations.md#owner-model-connections) for
verification and key handling, and [usage](operations.md#usage) for what the
Usage pages count.

### Reasoning levels

Only the provider's model listings say which reasoning levels a model takes,
per model and per API. Nothing is inferred from a model's name, and an
accepted request proves nothing, since a provider may ignore a parameter.
`GET <Base URL>/models` may carry OpenRouter's `reasoning.supported_efforts`,
which covers both OpenAI APIs at that Base URL, or DeepSeek's
`effort.supported_levels`, which covers Chat Completions only. In OpenRouter's
field, `null` means every level OpenRouter documents, and a model whose
reasoning is `mandatory` is never offered `none`. The Anthropic
`GET /v1/models?limit=1000` carries `capabilities.effort` for Anthropic
Messages.

Each model and API is then `supported` with its levels, `unsupported` when the
provider declares none, or `unknown` with a reason: `not_read` until a listing
is read, `listing_unavailable` when its listing could not be read or answered
with something that is not a model list, `not_listed`, `not_declared` for a
missing or malformed field, or `conflicting_declarations` when the two
`/models` fields disagree. OpenAI's own listing and most self-hosted servers
declare nothing, so their models stay unknown. Unsupported and unknown both
leave only Auto, and the composer says which applies.

A save reads both listings for the models it verifies, with the connection's
key and the same address rules as verification, within the save's deadline
and without spending a check. The two listings share one 70-second deadline,
which each meets on its own: one still answering when it passes is unread,
and the other's read stands. A listing that fails leaves its APIs unknown and
never fails the save. **Refresh reasoning levels**, under a connection's
**Details** in **Settings → Models**
(`POST /v1/model-connections/{id}/refresh-efforts`), reads them again
for its verified models with the saved key, spending one of the owner's
hourly checks. It writes only the levels, answers 409 if the connection
changed meanwhile, and closes no process. A listing it cannot read, or that
answers with something that is not a model list, keeps what was last read
from it. When that listing was read before, the answer's
`kept_previous_efforts` is true and the card says that what was last read from
that list was kept; when the list it did read changed the levels, the card
first says they were updated.

When a refresh can read neither listing, it writes nothing. It then answers 404
or 409, as a write does, if the connection was deleted or changed meanwhile,
and otherwise 422:

- `model_connection_key_refused` when the provider refused the key, which
  saving a new key fixes and a retry does not. The key was refused when both
  listings refused it (401/403), or when one that answered it before refuses
  it with 401. A refusal from a listing that never answered proves nothing:
  OpenAI's own Base URL refuses the Anthropic-style request whatever the key.
  Nor does a 403 from one listing alone, which a firewall or a region block
  also answers.
- `model_connection_listing_unusable` when each listing failed in a way that
  reading again with the same key at the same Base URL repeats: no listing
  there (404, 405 or 501), a refusal (401/403) not counted as the key's, a
  redirect, an address a read may not use, a rejected request (400, 413 or
  422), or an answer over the 1 MiB bound. The card says trying again will not
  help.
- `model_connection_listing_unavailable` when a listing failed in a way that
  may pass, such as a timeout, a 5xx, a rate limit (429), an unexpected status
  or an answer that is not a model list, since some gateways send a passing
  error with a 200 status too. The card says to try again later.

A provided connection has no refresh: a model's levels are read when it is
verified, that is, when the connection is created or gets a new key or Base
URL, and when **Read models again** adds the model.

`GET /v1/config` gives the composer, per model and agent, the levels it
offers besides Auto (`model_efforts`, with a status and reason): the declared
levels of the API the turn calls upstream (Chat Completions on a translated
turn) that the agent's pinned CLI can send (`runtime_catalog`), in the agent's
order. An agent whose CLI can send none of them gets Auto only
(`agent_cannot_express`). Admission, follow-ups, waiting messages, goal
rounds, Fork, and every claim and residency accept exactly those levels. Any
other is refused with `model_connection_unusable` and reason `effort_unknown`,
`effort_unsupported` or `effort_level_unsupported`, the last with
`offered_efforts`. A follow-up inherits its parent's level, as it does the
model, and is checked at the level it will run; `"auto"` clears it. The
control plane never renames, rounds or drops a level.

**Settings → Models** shows the same offers. Each model's status carries them
per agent (`agent_efforts`), and the connection card's **Details** list Auto
and then the levels: in one line when every agent is offered the same, else in
one line for each group of agents offered the same. It does not list every level any API declares,
since no single agent may be offered all of them. The card and the composer
name the levels in sentence case: Auto, None, Minimal, Low, Medium, High,
Extra high and Max. The composer's control reads **Reasoning: Auto**.

Auto adds nothing to the launch, and each CLI then sends its own default:
none, except Claude Code, which sends `output_config.effort: high`. A chosen
level goes out as `--effort` for Claude Code, `model_reasoning_effort` and the
`turn/start` effort for Codex, `--thinking` for pi, and
`options.reasoningEffort` in OpenCode's and Kilo's provider config
(`tests/fixtures/agent_runtime_streams/effort_wire_shapes.md` records the wire
shapes). On a translated turn, the translator gets the turn's level at launch
(`AGENT_COMPAT_REASONING_EFFORT`) and sends it as `reasoning_effort` on every
request. It never forwards the CLI's own field, so at Auto the provider gets
no level. The level is part of a member process's launch identity, so a turn
at another level starts a new one.

Code: [`domain/model_efforts.py`](../../apps/backend/cloud_agent/domain/model_efforts.py),
[`application/models/model_connection_efforts.py`](../../apps/backend/cloud_agent/application/models/model_connection_efforts.py)
and [`protocol_compat/gate.py`](../../apps/backend/cloud_agent_shared/protocol_compat/gate.py).

## Data model and tests

The account tables are `agent_local_*`, created by the schema baseline
(`apps/backend/migrations/versions/baseline/accounts.py`). Sign-in identities
(`agent_local_login_identities`) are kept apart from passwords
(`agent_local_password_credentials`). An account's ID is a ULID that never
changes. Everything the account owns names it by that ID (`user_id`), never by
an email, phone or role.

The rules, credentials, mail and parity features have unit tests
(`tests/unit/test_local_account_*.py`,
`tests/unit/test_independent_accounts_only.py`), and the HTTP surface has
`tests/servers/test_local_auth_surface.py`. The races, barriers, flows,
erasure, import and model onboarding run against real Postgres in
`tests/integration/storage/` and `tests/integration/servers/`
(`make test-db-local`); their model tests use a fake provider and forbid other
outbound calls, so they are not live-provider or Kata acceptance. The web
app's `Account*.test.tsx` files cover the pages with mocked API answers.

## Reused code

The password hashing and policy, the sign-up, sign-in, verification and
recovery behavior, the mail templates and the abuse limits are adapted from
HybridInference (`HarvardMadSys/hybridInference` at
`321e9a6c457dcc80d35977aaac472d54041204a8`, and later features at
`8b49872d1dcbed5c4bc8132b026b6740c3437aa7`; MIT License, Copyright (c) 2026
Harvard SEAS, the same license and holder as this repository). Nothing imports `serving.*`, and nothing shares
HybridInference's database, sessions, secrets or tokens.

Where Cloud Agent differs: a pending account can sign in; signing up with a
registered address changes nothing; a used link is refused; abuse counters
live in Postgres rather than in each process; tokens travel in URL fragments;
a verification link is redeemed only in the browser that signed up, one
signed in to the account, or with the account's password;
setup waits for an administrator instead of closing sign-up; an erased account
keeps a tombstone; administrator mail goes only to verified addresses and
renders Markdown without raw HTML; an address accepted while verification is
off is not trusted by the administrator or domain lists until it is proven;
the administrator list refuses withdrawals it would undo; erasure hands shared
teams over instead of deleting them; mail Tencent SES cannot send is refused
before it is queued; and `argon2-cffi` is called directly rather than through
`passlib`.
