# Chameleon Cloud bare-metal servers

- **Date**: 2026-12-13.
- **Status**: Implemented for the bare-metal sites CHI@TACC and CHI@UC:
  servers an administrator adds or attaches, renewal, node replacement and
  autoscaling. Not yet exercised against a live Chameleon project.
- **Builds on**: the compute provider port
  ([operations](../../developer/operations-compute.md)), CloudLab's first-boot
  host-key registration, and CloudLab autoscaling.

## Decision

Chameleon is a second testbed provider next to CloudLab, `chameleon` in the
compute registry. A Chameleon server is one bare-metal node: a Blazar lease
with one `physical:host` reservation and one reserved floating IP, and one Nova
instance booted on that reservation. The control plane creates, extends and
releases the lease; the node registers its SSH host keys at first boot, as a
CloudLab node does, and then deploys like any other server.

**Bare metal only.** KVM@TACC and the edge site are OpenStack clouds without
the reservation flow, and serve different workloads. They are left out rather
than half-supported.

**Application credentials, not passwords.** A Chameleon account is a Keystone
v3 application credential: its site's auth URL, its ID and its secret. The
secret is a compute secret; the auth URL and ID are its non-secret
configuration. The credential must be created **Unrestricted**, because
Blazar creates trusts on the user's behalf and Keystone refuses that to a
restricted credential. The auth URL decides where the secret goes, so only
the two supported sites' identity URLs are accepted, on save and again before
each token request. The control plane caches the issued token per credential
until five minutes before it expires, replaces a token Keystone revoked early
once on its first 401, and accepts only catalog endpoints on the auth URL's
site domain, over HTTPS, with no redirects.

**One lease per server, one node per lease.** A lease carries the server's
whole lifetime: Chameleon releases the node, its instance and its floating IP
when the lease ends or is deleted. Multi-node leases would make one server's
failure another's release.

## Acquisition

Acquisition takes several provider round trips with waits between them, so the
port gains an optional step, `advance`, which a provider declares with
`can_advance`. The acquisition worker calls it on each poll of a pending,
managed, provisioned acquisition before it waits again, after checkpointing
the step `advancing`. A provider without the capability, CloudLab included,
sees no change.

1. **acquire** resolves the image, flavor, network and floating-IP network
   names to IDs, preferring the site's own resource (a public image, a shared
   network, an external floating-IP network) and refusing a name that still
   matches more than one, then creates the lease: `min = max = 1` host with
   `resource_properties = ["=", "$node_type", <type>]`, plus one
   `virtual:floatingip` on the public network. It tries each node type in the
   configured order; a refusal for lack of hosts (Blazar answers HTTP 500
   "Not enough hosts available", creating nothing) moves to the next type.
   A refusal for lack of public IPs ("Not enough floating IPs available") ends
   that attempt, since no other type can fix it. A site keeps its reservable
   floating IPs apart from those a project allocates on demand, so acquire
   then allocates one from Neutron's pool (`POST /v2.0/floatingips`, with the
   description `cloud-agent allocation <allocation ID>`) and leases the host
   alone, trying the node types again. When Neutron has none either (pool
   empty or quota used up, HTTP 409), the server waits and tries again like
   any capacity refusal, named as having no public IP, and no host is
   reserved. An IP whose lease was then refused is deleted at once.
   The receipt saves the lease ID, its reservation IDs and the resolved IDs,
   and for an on-demand IP the mode and its description.
2. **advance**, once the lease is `ACTIVE` and has no instance, mints the
   one-time registration token and boots the instance with the host
   reservation as its scheduler hint, cloud-init user data that installs the
   deployment key and the registration script, and the lease ID in its
   metadata. The token is minted last, so a refused boot leaves none unused.
   A boot whose answer was lost may still commit: the worker records when,
   and no second instance is booted until ten minutes pass without one
   appearing, since another boot would void the first node's token.
3. **advance**, once the instance is `ACTIVE`, associates the reserved
   floating IP, or the server's on-demand one, with its port.
4. **inspect** reports the node once the instance exists and its SSH address
   once the floating IP is on it; registration and deployment then proceed as
   for CloudLab.

**Recovery never repeats a create blindly.** Lease names are not unique in
Blazar. A create whose outcome is unknown is recovered by listing leases with
the saved name: exactly one is adopted, and none or several leave the outcome
unknown for an administrator, who confirms through the existing
**Nothing was created** flow. The control plane never reports "not created" on
its own. The derived name carries the allocation's ID; a name the administrator
chose is refused when a lease of that name already exists, so recovery cannot
adopt a lease someone made by hand.

**Absence is proven only in the lease's own project.** Each lease records the
project it was created in. A 404 answered with a token of that project means
the lease is gone, and with it the instance and floating IP, so inspect and
release report it terminated: an expired or purged lease needs no
administrator. From any other project, a 404 may mean lost visibility and
proves nothing.

**An on-demand IP outlives its lease.** Blazar frees only what a lease
reserved, so the server finds its on-demand IP by the description, among the
project's floating IPs on the public network, never by a server-side filter,
and touches no IP without it. Release deletes it after the lease; a lease that
ended on its own is never released, so the first read that finds the lease
gone deletes it, and reports the server terminated only once it is gone. An
allocation whose answer was lost is looked for again before another is
requested; a second one that appears anyway is deleted with the server. A server retired before any lease
existed has nothing that names the IP: release then asks the provider to free
what the acquisition set aside (`release_unacquired`), which deletes the IPs
with the allocation's description. A retryable failure makes the release wait;
a refusal no retry can change, such as a removed account, is logged and the
release goes on.

**Attach.** Release deletes the whole lease, so only a lease that reserves
exactly one host can be attached; its single instance is then the lease's
whole scope.

**Errors.** Capacity refusals are `capacity_unavailable` and retryable.
Chameleon's usage enforcement refuses through Blazar's external service
filter, which answers HTTP 400 with the portal's own message (upstream
Blazar's lease-length filter answers 400 too): a lease longer than the site
allows, or an extension before its window, is a configuration error; an
allocation with too few SUs, one past its expiry, or a node type the project
may not reserve is a permission error. Each is matched by its wording to fixed
text and a reason code, since the message names the project and its balance.
Only an extension sent before its window is retried, since the window opens
as the lease nears its end and renewal sends one request per lease end.
Other 401 and 403 answers are credential or permission errors; a 5xx answer to
a write is `result_unknown`; 429 is a rate limit. Diagnostics keep each
request's service, resource and method, and OpenStack's request ID as its
UUID, without the `req-` prefix that OpenStack's logs put before it.

## Renewal, replacement and release

Extension moves the lease's end date and is confirmed by reading it back.
Chameleon allows it only within 48 hours of the end, up to seven days, so a
refused extension starts replacement where it is on. An instance that fails to
boot fails the acquisition, which deletes the lease at once rather than leaving
the reservation to run out. Replacement is
capability-gated and needs no Chameleon code beyond the candidate's
configuration: the candidate keeps the source's settings, drops its own
resource IDs and takes the next node type. Release deletes the lease;
Chameleon answers 200 with an empty body, upstream Blazar 204.

## Autoscaling

The singleton autoscaling policy gains `provider_id`, `cloudlab` or
`chameleon` (`0153_autoscaling_provider`). One provider grows the pool at a
time, and it changes only while the pool has no live member
(`autoscaling_provider_in_use`). A Chameleon pool's scale-up queues a lease
with the policy's node types in order and the registry's defaults for the
rest; it has no profile parameter that pins a type. The tables, routes and
audit action keep their `cloudlab` names: renaming them would touch about fifty
files for no change in behaviour.

## Risks accepted

- The registration token reaches the node in its user data, which members of
  the Chameleon project can read through the API. They can already reach every
  project node, as CloudLab project members can; keep project membership small.
- The adapter is tested against a recorded model of Keystone, Blazar, Nova and
  Neutron, not a live site. The Blazar catalog URL is handled with and without
  its `/v1` suffix because sites differ.
