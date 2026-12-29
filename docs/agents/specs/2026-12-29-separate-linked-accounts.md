# Separate accounts, linked by their owner

- **Date**: 2026-12-29. **Status**: implemented in the same pull request.
- **Changes**: [AGENTS.md § 5](../../../AGENTS.md#5-permanent-rules), as [below](#agentsmd--5).
- **Builds on**: [signing in with another service](2026-12-06-provider-sign-in.md) and
  [setting up models in one click](2026-12-07-model-provider-accounts.md).

## What and why

One service can be both the sign-in provider and the model provider that makes accounts. Until
now the two did not know of each other: an owner who had linked their account there and pressed
**Set up models** got a second account at the same service, and could not see or use it. The
owner of this project decided:

- Each service keeps its own accounts and its own database. Cloud Agent's sign-up is its own.
- An owner may link the two.
- **Set up models** by an owner without a link makes an account at the provider and links it.

So an owner has one account there, and the link in **Account settings** says which.

## The rules

1. **Never matched.** No account is found by an email or any other attribute. A link comes from
   the owner signing in at the provider, or from the provider making the account.
2. **Permission.** The owner's own account serves their models only after they allowed it an API
   key on the provider's page. The link asks for that; a sign-in never does.
3. **One account.** A setup never makes an account for an owner who has a link. If the linked
   account is not allowed yet, the setup is refused with 409 `model_account_permission_needed`.
4. **Switching.** An owner who used one click may unlink and link an account of their own. The
   connection the setup saved gets a key on it. Earlier usage stays on the earlier account.
   Unlinking alone leaves the connection as it is.
5. **A way in.** Nobody can sign in with an account a setup made before its owner opened it, so
   that link does not count as a way in until the first sign-in with it (`owner_proven`).
6. **Sign-up.** With **Create accounts** off (`sign_in_provider.create_accounts`), the provider
   signs in only to accounts that are linked.

## The provider contract

It applies when the token URL and the account creation URL are on one HTTPS origin
(`application.model_account_link.shared_provider`). Otherwise nothing below happens.

- The authorization page takes `scope=api_key` on a link, tells the person the application may
  have an API key on their account, and puts `scope` in the identity token.
- `POST <account URL>` also answers `identity_token`, naming the account the key is on. With
  `"unlink": true`, sent for an owner without a link, the provider first forgets an account
  linked to the handle and answers for the one it made.
- `POST <account URL>/link` takes `identity_token` beside `application` and `handle`, and binds
  the handle to that account. The token must be recent, for this service, and carry the scope.
- `POST <account URL>/open` answers `{"url": "..."}`, a one-time page where the owner gives an
  account a setup made an email and a password, or 409 when they can sign in to it already.
  Cloud Agent sends the browser only to the authorization page's origin.

A provider without these keeps working: with no `identity_token` nothing is linked, and where
`/link` does not exist an owner with a link is set up as before, on an account made for them.
Update the provider first all the same: until then **Allow** in **Account settings** cannot work.

## Cloud Agent

`agent_model_account_handles` keeps `identity_key`, the account the handle stands for, and
`connection_id`, the connection the last setup saved. Comparing `identity_key` with the owner's
link gives `given`, `needed` or `off` (`GET /v1/auth/provider/account`). Linking gives a new key
only to the connection `connection_id` names, so one the owner added by hand keeps its key. So does
one a setup saved before this release: its owner deletes it and sets up again. Linking and setting up both hold the owner's setup claim.

The new key replaces the old one in place, without raising the connection's revision: it is the
same provider and the same models, and a running turn's next request reads the new key.

A password reset that takes an address back from whoever claimed it forgets the handle and the
connection it saved, because the claimant may have opened that account.

Opening the account needs the proof that linking needs, because whoever opens it can sign in
with it here.

## AGENTS.md § 5

- [Provider sign-in](2026-12-06-provider-sign-in.md#agentsmd--5), condition 2: a link may also
  come from the provider naming the account it made for the owner, in a token checked as a
  sign-in's is.
- [Provider accounts](2026-12-07-model-provider-accounts.md#agentsmd--5), condition 1: the handle
  may also stand for an account whose owner signed in there and allowed it. The identity token of
  that sign-in goes back to the provider that issued it, once, and is not stored.

Admission still never depends on the provider, no turn calls it, and there is no Gateway client.
