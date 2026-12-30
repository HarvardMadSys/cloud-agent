# Compute resources and the global sandbox location

Use Admin → Servers to deploy existing SSH machines or CloudLab allocations,
manage their leases, and choose where new sandboxes run. Operations and renewal
run in the control plane, so closing the browser does not stop them.
[ENVIRONMENT.md](../../ENVIRONMENT.md#optional-compute-resource-management)
lists the configuration.

The global sandbox location applies to **all new, still-unassigned sandbox
groups**. Retained groups, stopped ones and their Fork members included, keep
their Host. **Any server** clears the restriction. A selected Host that is
unavailable keeps work waiting; nothing falls back to another Host.

## What stays on stable infrastructure

Keep the control plane, Postgres, background worker, deployment profiles,
provider credentials and the settings root key on stable infrastructure. A
managed resource runs only the Host, sandbox manager, tunnels and sandboxes.
Provider expiry is a hard limit; renewal does not guarantee uptime.

Stored API tokens and management SSH keys are encrypted with the compute
credential key (`AGENT_COMPUTE_SECRET_KEY`), a setting stored in the database
under the settings root key. Keep the settings root key with every database
backup: without it, compute connections and every other saved secret are lost.
Do not reuse account, settings, enrollment or sandbox manager keys. Compute
management credentials never enter sandboxes or the deployed Host.

The Host needs its own tunnel credentials and `AGENT_SANDBOX_MANAGER_TOKEN`,
which the bootstrap writes for that Host alone; a deployment profile holds none.

## Supported initial deployment

Automatic SSH bootstrap supports:

- Ubuntu 22.04, 24.04 or 26.04 on x86-64;
- Python 3, passwordless `sudo` and working KVM;
- reachable package repositories and the pinned Kata release, when it installs
  prerequisites.

With `install_prerequisites=true`, bootstrap installs `docker.io`,
`docker-compose-v2`, `curl`, `ca-certificates`, `xz-utils` and `nftables`,
starts Docker and runs the repository's checksum-pinned Kata installer. With it
false, Docker, Compose and the approved Kata runtime must already exist. Kata is
required either way.

The node needs no Cloud Agent preinstalled. Bootstrap uploads a reviewed source
bundle and configuration, then runs `deploy/host/sandbox_host.sh up` and
`check`, which verify Kata, the guest observer, sandbox manager, relays and
nftables. The Host takes no work until those checks, an enrolled heartbeat and a
control-plane-to-sandbox-manager health check pass. Automatic deployment handles
one node per allocation and refuses multi-node CloudLab experiments, which can
still be observed. A failed installation leaves the resource visible and intact.

### The SSH key every machine signs in with

One saved SSH key signs in to every machine: new CloudLab, Chameleon and
autoscaled servers, existing SSH servers, and the control-plane machine in
[Server setup](#automatic-setup). Choose it as **SSH key** in
**Admin → Settings → Servers**. A new CloudLab experiment or Chameleon lease
gets its public half for the SSH user, so the cloud account need not hold it. A
machine you already have must hold it in the SSH user's
`~/.ssh/authorized_keys`; **Add server** shows the public key to install and
asks for no key. Servers already added keep the key they were added with.

A script can save it as `ssh_connection_id` of the document `compute`, with
[`PUT /admin/agent/configuration`](operations.md#admin-settings). It is audited as
`agent.compute.ssh_key.set`. The catalog, `GET
/admin/agent/compute-providers`, reports it as `ssh_connection_id`. Until one is
chosen, **Add server** creates and connects no server except one it only lists,
and autoscaling cannot be enabled. On a fresh deployment, a key created or
added in **Server setup** or **Add server** is named once its check passes,
unless another was chosen by then; one added under **SSH keys** is not. The
upgrade that introduced it named the first saved key it found among Server setup's key, CloudLab's and
then Chameleon's sign-in key, the autoscaling policy's key and the newest
server's key, preferring a verified one while autoscaling was on.

Wherever the console names a saved SSH key (**Sign-in to this server** in a
server's settings, **SSH key** and the **SSH keys** page in Settings → Servers,
**Add server**, autoscaling and Server setup), it shows the key's name, the
SHA-256 fingerprint of its public half as `ssh-keygen -l` prints it, and when
the key was added and by whom. `GET /admin/agent/compute-connections` returns
these as `public_key_fingerprint`, `created_at` and `added_by`. `added_by` is
the actor of the key's `agent.compute.connection.create` audit row, named as the
Audit log names it, and `null` if that row was never written or could not be
read. Nothing records when a key last signed in to a machine.

### Preparing an existing SSH server

An existing machine must meet these requirements before it is added. A new
machine often lacks two of them. Run these on the server as an account that can
already use `sudo`, with your SSH user in place of `agent` and your sandbox
storage path in place of `/mydata`:

- passwordless `sudo` for the SSH user:

  ```bash
  rule=$(mktemp)
  echo 'agent ALL=(ALL) NOPASSWD:ALL' > "$rule"
  sudo visudo -cf "$rule" && sudo install -m 0440 -o root -g root "$rule" /etc/sudoers.d/90-cloud-agent
  ```

- a mount point for the [sandbox storage path](#sandbox-storage-path). On a
  machine with one disk, bind an empty folder onto itself:

  ```bash
  sudo mkdir -p /mydata
  echo '/mydata /mydata none bind 0 0' | sudo tee -a /etc/fstab
  sudo systemctl daemon-reload
  sudo mount /mydata
  ```

- no Docker or containerd data of its own. Setup binds `/var/lib/docker` and
  `/var/lib/containerd` onto the `docker` and `containerd` folders of the
  sandbox storage and never moves or deletes what is already in any of them,
  so a machine that has run Docker, even once, is refused until that data is
  moved aside. Stop both daemons, unmount a store an earlier setup left
  mounted, and keep the old data in dated `.old-` folders, which you can
  remove once nothing in them is needed. A store that is not there is
  skipped, so the commands can run again. They act only where the sandbox
  storage is mounted, so on any other machine, such as the one running Cloud
  Agent, they change nothing:

  ```bash
  if sudo mountpoint -q /mydata; then
    sudo systemctl stop docker.socket docker containerd
    for store in /var/lib/docker /var/lib/containerd; do
      if [ ! -L "$store" ] && mountpoint -q "$store"; then sudo umount "$store"; fi
    done
    for store in /var/lib/docker /var/lib/containerd /mydata/docker /mydata/containerd; do
      if sudo test -e "$store"; then sudo mv "$store" "$store.old-$(date +%Y%m%d%H%M%S)"; fi
    done
  else
    echo 'Nothing changed: /mydata is not mounted on this machine. Run this on the server.'
  fi
  ```

  Both daemons must also keep their default storage: no `data-root` in
  `/etc/docker/daemon.json`, no `root` in `/etc/containerd/config.toml`, and
  the distribution's service commands.

**Add server** checks an existing machine before it records anything. It signs
in with the selected key and runs setup's read-only checks of the operating
system, architecture, `sudo`, KVM and the sandbox storage path. If the machine
fails, the page lists what to fix, with these commands for the user and path you
entered, and adds nothing; press **Check and add** again once the machine is
fixed. Without `sudo` the check cannot read the root-owned Docker and containerd
stores, so a storage conflict shows only once `sudo` works. A storage conflict
names each part that failed: a daemon off its default storage, another mount or
link at the daemon stores, or data already in them. Setup checks again before it
installs anything. A CloudLab node does not exist until its server is added, so
setup checks it once it boots. The API for the check is `POST
/admin/agent/servers/check`, with the provider, credential, configuration and
storage path of the server it would add; it records nothing.

If setup stops after a server is added, the server's **Overview** shows why,
with the same commands, and **Retry setup**. The setup operation in the
server's **History** has the same retry.

As long as no Host of the server takes sandboxes, the server's status says how its
creation ended, and **Servers** says why:

- **Setup stopped**: the provider made no machine, or a check on the machine
  failed. Deal with the reason and retry the setup, or remove the server.
- **Setup unconfirmed**: the provider did not confirm the create, so a machine
  may exist. **Show the operation** on the server's **Overview** leads to where you
  connect that machine by its ID. For a server that auto-scaling did not add, you can
  press **Nothing was created** there once you have checked at the provider. A retry
  looks for the machine before it asks for another.
- **Import stopped**: the server was not read so far. The next read that finds it
  ready ends this.

### Preferred CloudLab node types

New CloudLab allocations try these types in order. The first six are
general-purpose families from 2021 or later with at least 16 physical cores,
128 GiB RAM and more than 20 nodes, checked against the
[CloudLab hardware catalog](https://docs.cloudlab.us/hardware.html) and
[public inventory](https://www.cloudlab.us/portal-hardware.php) on October 12,
2026. The rest are older or smaller x86 fallbacks, roughly strongest first, for
when reservations hold every one of the first six. They were checked against
the same pages and the [Emulab hardware catalog](https://docs.emulab.net/hardware.html)
on November 28, 2026, and `rs630`, `rs620` and `c220g1` on December 4, 2026. The
catalogs give no introduction year for them.

| Preference | Type | Cluster | Introduced | Total nodes | Physical cores | RAM (GiB) |
|---|---|---|---|---|---|---|
| 1 | `r6615` | Clemson | 2025 | 80 | 32 | 192 |
| 2 | `c6620` | Utah | 2025 | 132 | 28 | 128 |
| 3 | `r650` | Clemson | 2022 | 32 | 72 | 256 |
| 4 | `r6525` | Clemson | 2022 | 32 | 64 | 256 |
| 5 | `c6525-100g` | Utah | 2021 | 36 | 24 | 128 |
| 6 | `c6525-25g` | Utah | 2021 | 144 | 16 | 128 |
| 7 | `c6420` | Clemson | — | 72 | 32 | 384 |
| 8 | `c220g5` | Wisconsin | — | 224 | 20 | 192 |
| 9 | `d6515` | Utah | — | 28 | 32 | 128 |
| 10 | `c6320` | Clemson | — | 84 | 28 | 256 |
| 11 | `c220g2` | Wisconsin | — | 163 | 20 | 160 |
| 12 | `rs630` | Mass | — | 38 | 20 | 256 |
| 13 | `sm220u` | Wisconsin | — | 10 | 32 | 256 |
| 14 | `c8220` | Clemson | — | 96 | 20 | 256 |
| 15 | `rs620` | Mass | — | 38 | 16–20 | 128–384 |
| 16 | `c240g5` | Wisconsin | — | 32 | 20 | 192 |
| 17 | `sm110p` | Wisconsin | — | 20 | 16 | 128 |
| 18 | `d820` | Emulab | — | 10 | 32 | 128 |
| 19 | `c220g1` | Wisconsin | — | 88 | 16 | 128 |
| 20 | `xl170` | Utah | — | 199 | 10 | 64 |
| 21 | `d430` | Emulab | — | 160 | 16 | 64 |
| 22 | `c6220` | APT | — | 64 | 16 | 64 |
| 23 | `m510` | Utah | — | 270 | 8 | 64 |

`c240g5` also has one NVIDIA P100 GPU, and most `rs620` nodes have 256 GiB RAM.
Smaller nodes hold fewer sandbox slots.
**Free nodes**, beside **CloudLab** in the settings of servers and beside **Hardware** in
those of auto-scaling, shows how many of the first six are free now, and adds
them to the list or takes them out.

Change the list with **Node types** under **CloudLab** in **Admin → Settings →
Servers**, or give auto-scaling one of its own; each allocation saves the list it
used. A list holds up to 40 types. Free counts are shown but do not
reorder it. A confirmed capacity refusal moves to the next type, an uncertain
answer pauses acquisition for review, and when every type lacks capacity the
operation waits and retries from the top five minutes later. **Use only** in the
free nodes of auto-scaling puts a type in **Parameters** as `phystype`, which selects
only that type until **Use the list** takes it out. For a profile with a different hardware parameter, name it as
**Node type parameter**; an empty list uses the profile's own choice.

Free counts ignore reservations. CloudLab often promises its free nodes to other
projects' reservations, and an experiment that needs one is accepted, then fails
about a minute later with no reason in the API; the portal's experiment page and
CloudLab's email to the account show "Resource reservation violation". Its
reservation search cannot tell beforehand: a project whose reservations need
approval gets no slot before the next business morning, even with nodes free
now. So Cloud Agent submits the first listed type and waits for CloudLab to place
a node, and the server takes the experiment only then. An experiment CloudLab
fails before placing a node, or leaves without one for two hours, is deleted and
the next listed type submitted; the acquisition skips a type it could not place
for an hour, and when no listed type is left it waits until the first hour has
passed. CloudLab may still hold a deleted experiment's name, so each later
attempt's experiment name ends in its type's place in the list, counting from
00, such as `ca-1a2b3c4d5e-03`. The fallback holds for a server an administrator
adds as for autoscaling. A replacement node tries its renewal
policy's types one candidate at a time. Cloud Agent never reserves a node.

### Sandbox storage path

When you add or create a server, enter the **Folder for sandboxes**: a writable mount point on the
server, usually a mounted data disk, for example `/mydata`. A machine with one disk can bind a
folder onto itself ([Preparing an existing SSH server](#preparing-an-existing-ssh-server)). New
CloudLab servers start with `/mydata`, where the `small-lan` and Cloud Agent profiles mount their
data disk; change it if your template mounts the disk elsewhere. New Chameleon servers do not ask
for it: every Chameleon node type has one disk, its root disk, so each new node binds
`/srv/cloud-agent` onto itself on that disk at first boot. A Chameleon autoscaling policy with no
path uses the same folder. Observation-only imports need no path.

Bootstrap keeps sandbox workspaces and native sessions in `<path>/docker` and
`<path>/containerd`, bound onto the daemons' standard `/var/lib/docker` and
`/var/lib/containerd`; a host installed by hand uses the same binds,
`/etc/fstab` lines and systemd drop-ins
([Retained Docker storage on a host](operations.md#retained-docker-storage-on-a-host)).
The path is saved with the allocation and reused on retries and replacement
nodes, which need the same mount. Deployment checks the disk before it installs
anything, and setup stops before changing anything when:

- the mount is missing, read-only or a symlink;
- a nonempty Docker or containerd store exists outside the selected mount, or a
  new host's `docker` and `containerd` directories on the disk are not empty (a
  retry may reuse them only when the deployment identity matches and both are
  already bound there);
- `/etc/fstab` has conflicting or duplicate entries for either daemon directory,
  or native systemd mount units, masks or overrides exist for them (ordinary
  `fstab`-generated units are fine);
- Docker or containerd is configured with a custom data directory.

Retained data with missing binds needs operator repair before a retry; bootstrap
never deletes or moves sandbox data. After a reboot, the daemons start only once
the disk and bind mounts are present. A request that omits
`sandbox_storage_path` uses the profile's `data_mount`.

## Prepare a trusted deployment profile

### Automatic setup

Open **Admin → Settings → Servers** and, beside **Server setup**, choose **Manage**, then
**Prepare**. The page also says when servers were last prepared and by whom, and lists every setup
with what uses it. The control-plane image carries the Host source bundle for its own release. The
application supplies the revision and environment, generates three tunnel keys per setup slot
(control, MCP and model; see [Tunnels and the sandbox manager
route](#tunnels-and-the-sandbox-manager-route)), and discovers the control-plane listener ports and
Docker bridge. Supply these once:

1. Setup signs in to the control-plane machine, the one that serves the site and
   runs the control plane, with [the SSH key every machine signs in
   with](#the-ssh-key-every-machine-signs-in-with), which must hold the
   machine's independently verified host key. On a fresh deployment none is
   saved yet: create or add one on the page. **Prepare** then shows its public
   half to put in the machine's `~/.ssh/authorized_keys`, asks for the host key
   and saves it to the key.
2. Enter its SSH user. **SSH address** starts with the deployment's address for the machine: the
   supported deployer supplies its FQDN, or `AGENT_CONTROL_PLANE_SSH_HOST` (other deployers must
   supply it). Saved and unfinished setups take precedence. The machine needs Python 3, passwordless
   `sudo`, nftables (`/usr/sbin/nft`), systemd and the supported Docker Compose deployment.
3. Enter an approved private IPv4 pool for chat networks, a reachable DNS
   resolver outside it, and the protected infrastructure CIDRs. These depend on
   your network and need an administrator's decision.
4. Choose how many servers to prepare for, which is the number of setup slots,
   and choose **Prepare**. Two slots give a current node and its replacement
   separate sandbox manager routes.

The application creates restricted SSH accounts on the control-plane machine:
the MCP credential reaches only the MCP-only listener, the model credential
only the model relay's listener, and the control credential only the main API
and its assigned reverse sandbox manager route.
Setup refuses SSH policies that would not permit these accounts rather than
broadening them.

Each reverse route listens on the control-plane Docker bridge gateway, on a port
from 20000–49999. Linux accepts a packet for any of its addresses on any
interface, so the bind address alone does not keep out a LAN neighbour that
routes the gateway address to the machine, and only the host's token would then
protect its sandbox manager. Before it authorizes any key, setup therefore installs
a firewall table of its own, `ip cloud_agent_tunnels`, and reads it back. The
table drops TCP to that gateway on those ports unless the packet arrives on the
interface that holds the address (the bridge, which carries the control plane's
own traffic) or comes from the machine itself. It matches no other traffic and
no port sshd listens on, leaves Docker's and your own rules alone, and keeps the
gateway of every control plane that setup has run for on the machine. Setup
writes it to `/etc/cloud-agent-tunnels.nft`, which the
`cloud-agent-tunnels-firewall` systemd unit loads at every boot, after
`nftables.service`. A tool that flushes the whole ruleset removes it
until the next boot or `sudo systemctl restart cloud-agent-tunnels-firewall`.
`sudo nft list table ip cloud_agent_tunnels` shows it, with a counter of the
packets it dropped.

Keys and configuration are encrypted in Postgres before remote authorization starts. A setup becomes
selectable once all its slots finish. If a request fails or the browser closes, choose **Prepare** in
Server setup and then **Try again**, which reuses its credentials and routes. **Start over** keeps the
infrastructure inputs and creates a new request, leaving an unfinished setup unavailable. When the
settings changed since a request that never reached the control plane, the form starts from the saved
settings, and **Use that run's values** takes the values of that request instead. When somebody
else saves one of the values while the form is open, the request is refused before anything is saved,
and the form asks which value to use. A setup's tunnel credentials, install directory and enrollment
stay fixed.

A control-plane release rolls forward every host it installed once it runs:
managed servers, and attached SSH servers too, whose machine lifecycle it only
observes. A host left on an older commit would take no new chat. A rollback of the
control plane moves them back to the earlier commit the same way; a rollout that
failed is not queued again for the same release until a rollout to another
release has run. An observation-only import has no deployment profile, so it is
never upgraded. Stored profiles that share the previous commit and bundle
advance together with the allocations and autoscaling reservations using them,
so a later replacement or pool member sees one revision. The deployment's
readiness check does not wait for these hosts; they take new chats again when
they report the new commit. A rollout that took the running generation down and
then failed restores the previous stored bundle. If the connection is lost
meanwhile, the restore is repeated and the new release is not deployed again.
File-backed profiles are never rewritten.

An update that has to wait, for example because the control plane cannot reach
the Host's sandbox manager, tries again after 30 seconds and then twice as long
after each further try that fails for the same reason, up to every 10 minutes;
`compute_operation_needs_attention` is logged once for each new reason. When a
newer control-plane release replaces the one that queued an update, that update
ends as cancelled (step `superseded`), keeping the reason it was still waiting,
and the newer release queues its own. For a Host that is offline it waits until
the Host is back, unless the unfinished update may have taken it down. When an
update has waited 30 minutes for its server or Host, before its deployment or
after it, `compute_operation_failing` alerts once with what it waits for: the
Host takes no new chats meanwhile. The update goes on, and finishes by itself
when the Host is back.

A paused Host (`draining`) that still sends heartbeats is updated too and stays
paused. An update waits while its Host is being removed or its server is moved. When the node has no disk space left, the
update waits with the reason `host_disk_full`, `compute_operation_failing` alerts
once, and the same deployment is tried again every 10 minutes until there is room.

A rollout waits while a Host carries a deployment drain fence. If the fence
stays 30 minutes on a Host off the control plane's commit,
`compute_host_release_blocked` alerts once per release. Release the fence from
the deployment that drained the Host, or override it with
`POST /admin/agent/runner-hosts/<host>/undrain?force=true`.

When the registry in `AGENT_COMPUTE_SANDBOX_IMAGE_REPOSITORY` (default
`ghcr.io/harvardmadsys/cloud-agent-sandbox`) holds `sandbox-<commit>` for this release, and the
publish workflow attested that image, the generated Host configuration pulls
`<repository>:sandbox-{deployment_sha}` instead of building, and a profile that advances with a
release pulls that release's image. A pulled image is recorded by its digest, so another Host can
restore the node's chats from their checkpoints ([Restoring a removed host's
sandboxes](operations.md#restoring-a-removed-hosts-sandboxes)); a built image keeps chats on their
Host. The profile's `automatic_setup.sandbox_image` says which (`published` or `built`). Stored
setups keep the environment they were created with: choose **Prepare** to get new setups that use
the published image. A setup that pulls fails on a later release whose image was never published or
attested.

The tag says only where to look, because anyone who can write to the package
can move it. Each deploy resolves it once, then verifies with Sigstore an
attestation GitHub keeps for that digest: its certificate must name
`.github/workflows/publish.yml` on `refs/heads/dev`, the
`HarvardMadSys/cloud-agent` repository (by name and by GitHub's id) and the
commit being deployed, and its statement must name the digest. The Host's
`.env` then gets the digest, never the tag, and `sandbox_host.sh` refuses to
pull a tag. A deploy whose image is not proven stops before anything reaches
the node, with `sandbox_image_unverified`: it is retried while GitHub, the
registry or Sigstore's trusted root (`tuf-repo-cdn.sigstore.dev`) is out of
reach, and blocked when the proof fails. Nothing falls back to the tag. The
workflow attests a sandbox only in its own run on `dev` for the commit it
built, which a push to `dev` is; a `workflow_run` or dispatch that
publishes an older commit is not, so that release has no attested sandbox and
its Hosts are refused until a later push to `dev` publishes one. A push
builds nothing when a newer one replaced it before its CI started, so that
commit has no sandbox image either.

To pull a published sandbox on a Host you configure by hand, write its digest
into `AGENT_SANDBOX_IMAGE` after making the same check:

```bash
gh attestation verify oci://ghcr.io/harvardmadsys/cloud-agent-sandbox@sha256:<digest> \
  --repo HarvardMadSys/cloud-agent \
  --signer-workflow HarvardMadSys/cloud-agent/.github/workflows/publish.yml \
  --source-ref refs/heads/dev --source-digest <commit>
```

Automatic setup needs a control-plane image built with its full release revision, plus the server
credential key and the server signing key, which a new deployment generates. The page shows what is
missing, with the way to it; deploy an image built with its release revision, or use manual setup.

### Manual setup

**Add by hand**, over the list of setups, takes a reviewed source archive, its 40-character revision
and installation directory, the Host environment, the control and MCP tunnel keys (and the model
tunnel's, which only a host that serves provided models needs) and verified known-hosts files. The
control plane validates the archive and encrypts every environment and credential value in Postgres;
profile read APIs expose IDs, labels and status, never settings. Create a new profile to change
tunnel credentials, the install directory or the Host environment.

Start the Host environment from
[`compute-host.env.example`](../../deploy/control-plane/compute-host.env.example)
and the [Host field descriptions](operations.md#host-configuration-reference),
and replace every example address, token and network. The Servers form uses the
first available profile, and API clients may name a profile ID. Requests cannot
supply scripts, source paths, Docker flags or environment values. Encrypted
compute connections are referenced by ID, and deployment files cannot reference
compute connections.

Build the archive from the reviewed commit the control plane lets Hosts
advertise; every component uses the same revision:

```sh
COMPUTE_DEPLOY_SHA=$(git rev-parse HEAD)
git archive --format=tar.gz --output=host.tar.gz "$COMPUTE_DEPLOY_SHA"
```

The control plane records the archive's SHA-256 digest when the profile is
saved. The digest is checked before upload. The archive must hold the reviewed
repository root, with no containing directory and no working-tree secrets.
Bootstrap rejects symlinks, path traversal and private deployment state, and
adds `.dockerignore` entries that keep tunnel files out of image builds. The
first installation writes a marker binding `deploy_root` to its allocation, node
and Host. Retries reuse the marker and the enrollment credential; a different
marker or an unmarked existing installation is refused. Until the Host's first
heartbeat, a retry also sends a new enrollment token, in case the credential
never reached the node. Every enrollment token issued for the Host ends when its
server becomes ready. Bootstrap does not adopt the files of manually enrolled
Hosts.

Each live allocation reserves its profile, because the reverse sandbox manager
endpoint is fixed. Overlapping old and new Hosts need separate profiles with
different reverse ports, installation directories and tunnel authorizations;
renaming a profile does not separate it. Only a confirmed `terminated` or
`absent` allocation frees a profile. Refresh availability before retrying a
refused addition.

Choose `AGENT_EGRESS_CHAT_NETWORK_POOL`, the resolver and the protected CIDRs
for your network; the sample range is only an example. Keep the release's
per-group nftables policy. Environment values are single-line dotenv data,
never sourced as shell. The supported substitutions are `{deploy_root}`,
`{host}`, `{node_id}`, `{allocation_id}` and `{deployment_sha}`.

### Removing an unused setup or account

`GET /admin/agent/compute-deployment-profiles` lists every saved setup, ready or
not, with its `revision`, its release (`deployment_sha`) and what keeps it: the
servers that use it, whether CloudLab autoscaling lists or reserves it, and
whether a setup run is still preparing it (`pending`). It never shows the
settings. The Servers form picks a free setup on the running release, or else
the oldest free setup, so remove one whose tunnels no longer work. A setup moves
to a new release only when a server using it upgrades, so an idle one can fall
behind, to a release whose sandbox image has no provenance attestation
(`sandbox_image_unverified`). `DELETE
/admin/agent/compute-deployment-profiles/{profile_id}` with
`{"expected_revision": N}` removes a setup marked `removable`.

A server's record names its setup; it does not hold the setup's bundle, inputs
or keys, so nothing deploys from a removed setup again. A server therefore keeps
its setup until it has ended and no acquisition, upgrade or rotation of it is in
flight (`deployment_profile_has_server`). Autoscaling keeps it while it lists or
reserves it (`deployment_profile_reserved`). The saved automatic setup request
keeps a setup it is still preparing (`deployment_profile_pending`) until its run
finishes or you start a new setup; an earlier request's unfinished setups can be
removed. A server or autoscaling reservation that chose a setup removed meanwhile
is refused (`deployment_profile_removed`).

Removing an automatic setup leaves the control-plane machine as it is. The
answer's `control_plane` names the tunnel accounts the setup creates there and
their sshd policy files, and the list shows the same names beforehand. A machine
holding the setup's tunnel keys can use those accounts until you delete them:
end their sessions (`sudo pkill -KILL -u <account>`), run
`sudo userdel --remove <account>`, delete the files, then
`sudo sshd -t && sudo systemctl reload ssh`. Skip any that does not exist: a run
that stopped before it authorized the tunnels created none. The firewall table
serves every setup on the machine and stays. Once no setup is left, remove it
with `sudo systemctl disable cloud-agent-tunnels-firewall` and
`sudo nft delete table ip cloud_agent_tunnels`, then delete
`/etc/cloud-agent-tunnels.nft` and
`/etc/systemd/system/cloud-agent-tunnels-firewall.service`.

`DELETE /admin/agent/compute-connections/{connection_id}`, with the revision
from `GET /admin/agent/compute-connections`, removes an account or SSH key and
its encrypted credential. It is refused (`connection_in_use`) while a server's
records name it, even after the server has ended, and while the autoscaling
policy names it, even when paused: remove the server, or choose another account
for autoscaling, first. It is also refused (`setup_connection_in_use`) while
Server setup's saved request names it as the control-plane machine's key. That
request stays after a setup finishes: a setup still being prepared resumes from
it, and the next run starts from it. Choose another key and **Prepare**
first. It is refused (`defaults_connection_in_use`) as well while it is [the SSH
key every machine signs in with](#the-ssh-key-every-machine-signs-in-with):
choose another under **SSH key** first. Both removals are audited by ID.

### Tunnels and the sandbox manager route

Every connection between a server and the control plane is an SSH connection
that the server opens to the control-plane machine. Nothing on a server listens
for the control plane, and the control plane's API and relays listen only on its
own loopback.

#### Why the server opens the connection

A server and the control plane talk in both directions. The server registers,
sends heartbeats, claims work, reports each job's progress, and carries its
sandboxes' tool, model and GitHub calls. The control plane asks the server's
sandbox manager for every file listing, terminal keystroke and `git status`.
Both directions are HTTP requests (HTTPS through the GitHub relay), each with
its own credential: the
enrolled host's credential, a job's capability token, a residency token, or the
host's sandbox manager token. SSH is only the transport under them.

The server dials, rather than the control plane, for three reasons:

- **Reachability.** The control plane has one stable address. A server may sit
  behind a lab firewall or NAT that allows only outgoing connections, and a
  server enrolled by hand may be one the control-plane machine cannot resolve at
  all. A connection the server opens works in both cases, and the control
  plane's requests come back over it as a reverse forward.
- **Nothing published.** The main API (`8000`), the MCP-only listener (`8001`),
  the model relay (`8002`) and the GitHub relay (`8443`) stay on the
  control-plane machine's loopback, and the sandbox manager is never reachable
  from the server's network. Host credentials and scoped tokens never cross a
  shared network in the clear. The public edge answers 404 for the routes only
  a Host calls (`/v1/agent/worker/`, `/v1/agent/host/` and `/v1/agent/hosts/`
  under `/api`), so their credentials are never tried from the internet.
- **Narrow keys on the server.** A server runs untrusted repository code. Each
  key it holds opens one forward on an account with no shell, so a compromised
  server gains no login to the control-plane machine.

The cost falls on the control-plane machine. Server setup signs in to it with
the SSH key every machine signs in with to create, for each setup slot, the
tunnel accounts, their sshd policy and the firewall table
([Automatic setup](#automatic-setup)). That key is why Server setup needs SSH
access to the control plane's own machine.

Two alternatives were considered and not adopted (December 2026):

- **The control plane dials each server.** It already signs in to every server
  it installs, to install and upgrade the Host, so it could open these
  connections itself with the forwards reversed. That would remove the tunnel
  accounts, sshd policy and firewall table from its machine, but the control
  plane would then have to keep one long-lived session per server open across
  its own restarts, and servers it cannot reach could no longer join.
- **HTTPS instead of SSH.** The server's requests could go to the public API
  directly, but the control plane's requests to the sandbox manager would need a
  connection the server holds open.

#### The tunnels

Authorize the tunnels on the stable control-plane machine before adding a
server; bootstrap cannot grant that access. Automatic setup does this for the
control, MCP and model tunnels. Each tunnel uses its own key, on its own account
with no shell, allowed only its one destination. A model call on an owner's own
connection goes to that owner's provider over public HTTPS, not through a
tunnel, except on a connection to the sign-in provider while the deployment
holds a secret for it, which goes through the model relay.

| Tunnel | Remote destination | Used by |
| --- | --- | --- |
| Host control | Main API, default `127.0.0.1:8000`, plus the reverse sandbox manager route below | The runner, the sandbox manager and its archive relay; never on a sandbox network |
| MCP | Control plane's **MCP-only** listener, default `127.0.0.1:8001` | Sandboxes' tool calls, through the MCP relay |
| Model | Model relay, default `127.0.0.1:8002` | Sandboxes' calls on model connections the deployment provides, and on owners' connections to the sign-in provider while the deployment holds a secret for it ([Provided models](operations.md#provided-models)) |
| GitHub | GitHub relay, default `127.0.0.1:8443` | Sandboxes' GitHub traffic, on hosts started with the `github-relay` profile; configured by hand |

The Host control connection also reverse-forwards from the control-plane
machine to `sandbox-manager:8092`. Bind that listener to the control-plane
Docker bridge gateway address, never loopback or `0.0.0.0`. Configure
`GatewayPorts clientspecified` and restrict the key's reverse listen address,
port and forward destination; never use `yes`, which binds every remote forward
to the wildcard address. Firewall the reverse ports so they answer only on the
Docker bridge
([sandbox manager route](operations.md#the-way-back-the-control-plane-reaching-this-hosts-sandbox-manager)).
Set `AGENT_SANDBOX_MANAGER_ADVERTISE_URL` to the resulting URL as the
control-plane container reaches it, add its host to
`AGENT_SANDBOX_MANAGER_URL_ALLOWED_HOSTS` when that allowlist is on, and give
every simultaneously deployed Host its own reverse port.

Verify server and tunnel host keys through a trusted source before adding them
to `known_hosts`; `ssh-keyscan` finds a candidate key but does not authenticate
it. These transports use strict host-key checking, isolated keys, no ambient SSH
configuration or agent, and no trust on first use.

CloudLab VMs use the manifest's SSH port, and their host keys are checked like
any other server's: setup sends the Host's enrollment token, Sandbox Manager
token and tunnel keys over that connection, so the check cannot be turned off.
A new experiment registers its key at first boot, as described below. An
attached experiment, or a new one with **SSH host-key checking → Verified keys
saved on the SSH key**, is checked against the verified host keys saved on its
SSH key.

### CloudLab nodes that register their own host keys

New CloudLab servers use **SSH host-key checking → Registered by the node at
first boot**, the default in the server's advanced options, and automatic
replacement and autoscaling need it. It works only for experiments this control
plane creates from the Cloud Agent profile:

1. Publish [`deploy/cloudlab/cloud-agent-node.py`](../../deploy/cloudlab/cloud-agent-node.py)
   as a **project-private** CloudLab profile and set its project and name as
   the server template. Its node, image and data-disk parameters replace
   `small-lan`'s `phystype`, `osImage`, `dataMount` and `dataSize`.
2. Provide a public HTTPS control-plane address as **API address**
   (**Admin → Settings → General**) or **Registration address**
   (**Admin → Settings → Servers**, under Advanced in **Connection to servers**),
   initially
   `AGENT_PUBLIC_API_URL` or `AGENT_COMPUTE_REGISTRATION_URL`.
3. Each acquisition passes a one-time token in the experiment parameters; the
   control plane stores only its hash, and it expires after two hours. At first
   boot the node generates fresh SSH host keys and posts their public halves to
   `/v1/compute/node-registrations` over HTTPS. The control plane pins the
   strongest key and checks strictly against it alone.

The token registers keys once; it cannot claim work, enroll or rename a Host.
Repeating the same keys succeeds, different keys are refused, and a resubmitted
acquisition's newer token replaces the old one. CloudLab project members can
read experiment parameters, the token included, and already administer every
project node, so keep the profile private and the project membership small.

If an operation stays at `waiting_for_registration` and ends with
`registration_expired`, inspect `/var/lib/cloud-agent-node/registration`
through the CloudLab console and check that the node can reach the registration
URL. After fixing the cause, retry the operation, which gives the token another
two hours, and restart the node from CloudLab so its boot script posts again; it
stops trying after an hour or a refusal. Alternatively, release the server:
nothing ran on a node that never registered, so release needs no SSH inventory.
A server of the auto-scaling pool does not wait for that: the pool
[releases it](#when-the-auto-scaling-pool-grows).
`registration_unavailable` means no public HTTPS control-plane address is
configured.

## The CloudLab API endpoint

The image includes `openssh-client`; the control plane gets no Docker socket or
root. Existing-SSH deployments need no endpoint.

CloudLab has no default endpoint. Set the **API address** setting of CloudLab (or
`AGENT_CLOUDLAB_API_URL`) to the production HTTPS Portal API, `https://boss.emulab.net:43794`, as CloudLab's [portal-api
README](https://gitlab.flux.utah.edu/emulab/portal-api) gives it, then choose **Check** in the
CloudLab account's menu on the **Cloud accounts** page. The portal's web address, `www.cloudlab.us`,
does not serve the API: its port 43794 is filtered, so a URL naming it waits out the 60-second
connect timeout and reports that CloudLab could not be reached. Validation makes a read-only
experiment-list request, checks the response shape and refuses redirects. See the [Portal API
manual](https://docs.cloudlab.us/advanced-topics.html) and its [OpenAPI
source](https://gitlab.flux.utah.edu/emulab/portal-api/-/blob/master/openapi.json).

A token is sent only to the address it was entered for. After a change of the **API address**, the
CloudLab accounts show **Token needed**. Their servers and leases stay as they are, but until you
enter an account's token again with **Edit**, the same one or another, CloudLab is asked nothing for
its servers: no lease is extended and no experiment is deleted. The token of the account that
auto-scaling uses can be entered only while auto-scaling is off. Once the former address is set
again, the tokens entered for it are good again.

From the change on, the overview, the list of servers and each server's page say of every lease that
would be renewed that it is not, and lead to the account. `compute_operation_failing` is sent once
for each such account within a minute, and repeated until the webhook takes it. It names
the servers and when the first lease ends. The auto-scaling pool stops with **Account needs token**:
it neither adds nor removes a server until the token is entered. A server that it was adding or
removing at the change ends as `blocked`, so the pool then waits for **Try again** in its drawer.

## Chameleon bare-metal servers

Chameleon Cloud's bare-metal sites, CHI@TACC and CHI@UC, are a second testbed
next to CloudLab. KVM@TACC and the edge site are not supported. Each Chameleon
server is one node: a lease with one host reservation and one reserved
floating IP, and one instance booted on that reservation. The adapter is tested
against a fake site, not a live one, so watch the first server at each site.

1. In Chameleon, open the site's **Identity → Application Credentials**, create
   a credential with **Unrestricted** checked and an expiry after the servers'
   last lease, and keep its ID and secret. A restricted credential cannot
   create leases, because the reservation service creates trusts for you.
2. In **Admin → Settings → Servers → Cloud accounts**, choose **Add account**
   and the provider **Chameleon**. Enter its site, the credential ID and the
   secret, then choose **Add and check**. Validation lists the project's leases
   and accepts only the site's own HTTPS endpoints.
3. Provide a public HTTPS control-plane address, as for
   [CloudLab registration](#cloudlab-nodes-that-register-their-own-host-keys).
   The node posts its host keys to it at first boot, with a one-time token from
   its user data. Members of the Chameleon project can read that token and
   already reach every project node, so keep the project membership small.
4. Choose [the SSH key every machine signs in
   with](#the-ssh-key-every-machine-signs-in-with), if none is chosen yet: a
   saved and verified SSH key. The control plane installs its public half for
   the user `cc`. Then add a server with the provider **Chameleon**: it asks
   for no key. Node types are tried from top to bottom until one
   has a free node. The image `CC-Ubuntu24.04`, the flavor `baremetal`, the
   network `sharednet1` and the floating-IP network `public` are the defaults
   under Advanced.

The image and networks are found by name before anything is reserved. Anyone
in the project can create an image or network with any name, so the site's
own one is preferred: a public image, a shared network, and an external
network for floating IPs. A project's own image or network is used only when
the site has none by that name. If more than one remains, the server is
refused before a lease is created, and is never matched by date: rename one or
choose another name. A flavor name must also match exactly one flavor.

**Chameleon**, in **Admin → Settings → Servers**, holds what new
Chameleon servers and auto-scaling start from: the lease length,
the node types, the image, flavor, network and floating IP network,
and the SSH user. Every new Chameleon server uses them:
**Add server** shows them and does not ask for them, and only the lease length can change per
server. Auto-scaling without a value of its own shows the default, and stores it
when it is turned on. It then keeps its own values, and every lease
it queues uses them; change them under **Auto-scaling**. A script can save the
defaults as `chameleon.<key>` of the document `compute`, with
[`PUT /admin/agent/configuration`](operations.md#admin-settings). They are audited as
`agent.compute.chameleon_defaults.set`.

The server's operation moves through the lease (`pending`, then `active`),
the instance boot and the floating-IP association before registration. A
lease commonly takes a few minutes and a bare-metal boot ten or more. A lease
may last at most seven days, and Chameleon extends it only within 48 hours of
its end, so renewal and replacement work as for CloudLab within those limits.
An extension asked for earlier waits, and is asked for again until then.
**Release server** deletes the lease, which removes the instance and the
floating IP.

A site's reservable floating IPs run out separately from the ones a project
allocates on demand. When the lease cannot reserve one, the server allocates a
floating IP from the public network on demand instead and leases the host
alone. That IP is not the lease's: it carries the description
`cloud-agent allocation <server ID>`, and the control plane deletes it when it
releases the server, first finds the lease ended, or ends an acquisition that
got no lease. It never touches a floating IP without that description. When
neither kind is free, the server waits and tries again, saying it has no public
IP, and reserves no host meanwhile.

A lease name you choose under Advanced must not already be taken in the
project. If a lease create times out, the control plane looks for exactly one
lease with the saved name and adopts it. With none or several it leaves the outcome
unknown: check the project's leases on the site, delete any stray one, and
then use **Nothing was created**. To attach a node created outside the control
plane, give its lease and instance UUIDs; an attached server keeps its own
host-key setting.

Blazar puts a lease in `ERROR` when an update of it, such as an extension, fails
inside Blazar. While the lease's instance still runs, the server shows `unknown`:
it takes no new chats, and its chats go on until the lease ends. A server of the
auto-scaling pool takes no turns in that state, as in any state other than
`ready`. `compute_lease_error` alerts once, and again only after the server has
been `ready` in between. A lease in `ERROR` without a running instance has failed.

To grow the autoscaling pool with Chameleon leases, choose **Chameleon** as the
**Provider** under **Admin → Settings → Auto-scaling**, with a
verified Chameleon account. The pool uses one provider at a time and changes it
only while it has no member: release every autoscaled server first. A Chameleon
pool tries its node types in order and has no profile parameter that pins one.

## When the auto-scaling pool grows

The pool adds one server at a time: at once while it has fewer working servers
than **Fewest servers**, and otherwise after turns have waited for the configured
time and the cooldown has ended. When its last new server failed, it waits for the
cooldown below the minimum too, and for at least a minute whatever the cooldown is.
That minute doubles with each server in a row that the provider accepted and then
failed without a node, up to an hour, and starts again when a server becomes ready or the settings are saved.
It never holds more than **Most servers**.
While turns wait and it adds none, **Auto-scaling** over the list in **Admin →
Servers** says why in a few words. Press it for the whole reason, the last decision,
the cooldown, the pool's servers and those that failed. **What it does now** in the
settings of auto-scaling leads to the same.
**Not working** means that the controller has not looked at the pool for 10 minutes:
read the control plane's log, where each look that fails is a `compute_autoscaler_failed`.

- **A server that stops reporting.** After 15 minutes without a heartbeat it no
  longer counts toward the minimum, and the pool grows past it. It is still
  leased, so it counts toward the maximum: keep the maximum above the minimum,
  with a spare deployment profile, or nothing can take its place. The page names
  the server. Restart it. A release cannot end it, because a release needs answers
  from its Host: if the machine is gone, delete what is left at the provider, then
  [force the server's removal](operations.md#removing-a-server). The pool never
  releases it on its own.
- **A server that was just added or restarted.** The pool gives it those 15
  minutes before it adds another for waiting turns, because this one may soon
  serve them. They start once its acquisition has ended. The time a release update
  runs does not count, nor does time the control plane itself was away.
- **Servers that fail.** The pool releases a server that its provider cannot set
  up or does not make ready within two hours, or whose node does not register its
  SSH host keys in time, and adds another. It does the same with a server whose
  Host is installed but that the control plane does not reach within 30 minutes,
  if the records show that the server never took work. After three in a row it adds no more,
  though it still releases idle servers; **Auto-scaling** says so and why the last
  one failed, and `compute_pool_failed_servers` alerts once. Check the account, the
  node types and the profile at the provider, then choose **Try again** in
  **Auto-scaling** on the **Servers** page or under
  **Admin → Settings → Auto-scaling**, or save a change to its settings.
  To look into a server that does not boot or register, add one with the same
  settings under **Add server**: that one is kept. A server that becomes ready
  starts the count again. One that got no node, usually because none was free,
  does not count, and the pool goes on trying.
- **A server for which CloudLab places no node.** With a list of preferred node
  types its acquisition does not fail. It tries the next type, and each type again
  an hour later, with no end. **Auto-scaling** stays at **Adding a server**, and
  the message of the server's operation, there and under **Operations**, says which type CloudLab "could not place". A profile CloudLab cannot
  set up looks the same, so check the profile when this lasts.
- **A release that its provider has not confirmed.** The server takes no work any
  more, is not renewed, and the pool adds and releases others meanwhile. The same
  holds for a server that failed and that the pool deletes. It may still exist, so
  it counts toward the maximum until the release is confirmed or its lease has
  ended. **Auto-scaling** says how many such servers there are when they keep the
  pool from growing. `compute_operation_failing` alerts for each one whose release
  stopped. If the provider no longer shows a failed server that had a node, the
  alert names it: look for it there, delete it if it is still there, then
  [force its removal](operations.md#removing-a-server). A release that stops before
  it is committed stops the pool, because its server may still hold chats.
- **A server without a confirmed slot limit** that still reports delays growth for
  the same 15 minutes, then no longer does while another server has one. It keeps
  counting toward the minimum.
- **A server short of storage or memory.** Below its
  [storage reserve](operations.md#how-full-is-the-sandbox-storage), or
  [short of memory](operations.md#when-a-server-runs-short-of-memory), a server runs
  its own chats and takes no new sandbox. The pool sizes it like the others and
  keeps it while chats are on it. Its free slots do not count for new chats and
  restores, so these make the pool grow.
- **A new server short of storage.** While a server that has not finished a turn
  yet is below the reserve, the pool adds no other, because that one could be the same.
  **Auto-scaling** then says that a server lacks room. This happens when the reserve
  is larger than what a new server has free. Lower the reserve, free storage on the
  server, or choose a server type with a larger disk and remove this server. The
  pool goes on as soon as the server reports enough room or is gone.
- **A server that filled up.** One that ran chats before does not keep the pool from
  adding another. When the pool is at its maximum and turns wait, it releases such a
  server once no chat is left on it, if releasing idle servers is on and enough
  others remain for the minimum. Otherwise **Auto-scaling** names the server: free
  storage on it, or remove it.
- **A restore that keeps failing.** After three failures in a row a sandbox that
  waits for its next restore no longer keeps idle servers from being released. The
  pool keeps one server for it, also with a minimum of zero.

When every server is idle, the pool releases one without a confirmed slot limit
first, then one short of storage, then the newest. It releases a server with a
confirmed slot limit only while enough others take new chats to keep the minimum.
What a server that stopped reporting still holds does not count as work.

Turning auto-scaling off adds, replaces and releases no server. The servers the
pool already has keep serving. One that is still being set up, or is held for its
slot limit at that moment, takes turns once the limit is confirmed, as it would
with the pool on. While placement is pinned to a server, no limit is confirmed,
whether the pool is on or off, so such a server waits until the pin is removed. A
server held for another reason, such as a drain, a move or a release, stays held.

## Day-to-day workflow

Under **CloudLab** in **Admin → Settings → Servers**, set the project,
lease length, template project and name, and SSH user. Every new CloudLab
server uses them: **Add server** shows them and does not ask for them, and only
the lease length can change per server. Every server signs in with [the SSH
key every machine signs in with](#the-ssh-key-every-machine-signs-in-with),
chosen under **SSH key**.

1. In **Admin → Settings → Servers**, under **Cloud accounts** and **SSH keys**, add and check what
   the server uses. An existing SSH server needs the one SSH key to hold its verified host keys.
   CloudLab needs an account with an API token, and the one SSH key holds the management private
   key. A new experiment registers its host key at first boot, which needs the Cloud Agent profile
   as its template and a public HTTPS control-plane address
   ([registration](#cloudlab-nodes-that-register-their-own-host-keys)). To connect an existing
   experiment, or to choose **Verified keys saved on the SSH key** in the advanced options, save the
   node's verified host keys on the SSH key. **Create key** makes a key in the control plane, so no
   private key is pasted, and shows only its public key, which each new CloudLab or Chameleon server
   gets when it is created (`POST /admin/agent/compute-connections/ssh-key` with a `name`, audited
   as `agent.compute.connection.create`). **Check** on an SSH key loads its private key; host keys
   are optional there, because each use that connects with them refuses a key without them.
2. In **Admin → Servers**, choose **Add server**, then **CloudLab**,
   **Chameleon** or **Own server**, and for a cloud server the saved account.
   While a part is missing, **Needed first** lists it with the button that makes
   it: the server credential key, the SSH key, the server setup
   and the account. Every server signs in with the one SSH key, which Add server
   shows and does not ask for.
3. Enter the details: for your own server, an address, port and user; for
   CloudLab, an experiment UUID to attach, or a profile and project to
   provision. The form keeps them while the browser tab is open, until the server
   is added or **Cancel** is pressed.
4. Submit. The page reads the settings, the SSH key and the account once more. If one of them has
   changed since you saw it, nothing is sent: the new value is marked **Changed**, and pressing the
   button again accepts it. The Servers page then opens with **Operations**; follow the new server
   there until it is ready. An existing SSH server is checked first and added only once it passes
   ([Preparing an existing SSH server](#preparing-an-existing-ssh-server)). HTTP 202 only means the
   operation was recorded; allocation, installation, enrollment and readiness follow. A new CloudLab
   node usually boots in 10 to 15 minutes, a Chameleon one in 10 to 20; the server
   shows **Creating** and when it started meanwhile. A status read that times out, fails on the provider's side or is rate limited
   leaves the operation's message as it was, and is reported only after reads have failed for 10
   minutes. A server its provider has not shown ready, with all its nodes listed, within two hours
   stops as `blocked` with `boot_timeout`, and `compute_server_boot_timeout` alerts. Time the
   control plane was away or the operation was stopped counts as ten minutes at most. Look the
   server up at the provider, then retry to wait two more hours. If it will not boot, delete it
   there, then [force its removal](operations.md#removing-a-server). One that the auto-scaling pool
   added is released instead, unless its Host was already installed: its operation ends as `failed`
   with that reason, and the pool can add another. A Host that is installed but not reached for 30
   minutes, for example because its tunnel does not connect, stops as `blocked` with
   `host_not_answering`, and `compute_operation_failing` alerts. Check its tunnel settings and its
   network, then retry to wait 30 more minutes, or release the server. The pool [releases its
   own](#when-the-auto-scaling-pool-grows) instead.
5. Optionally select the ready Host as the **global sandbox location**.
   Readiness does not change the saved location.
6. Before enabling renewal, review the allocation's full scope. Attached or
   imported resources need explicit lifecycle adoption, a real reason and
   ordered lead times. Saving a policy does not extend a lease; confirm
   extensions from the observed expiry.

Observation-only imports record facts without installing anything. Once adopted
they can support lease management, but observation does not prove their
retained state is disposable: release still needs active Host bindings and a
verified inventory.

## Recovery and release boundaries

An operation persists its request ID, parameters, step and resource ID, so retry
the same operation after a browser disconnect or worker restart; a new request
ID creates a new command. **Operations**, on the Servers page, and each server's
**History**, list the 200 most recent operations plus every one still pending,
running, waiting or `unknown`, and any failed or blocked acquisition not
confirmed gone. They also keep the newest renewal of each server that is not
confirmed gone, whatever came of it, and what failed or was blocked last of each
other kind on it, until the server is updated or replaced.

An unexpected internal error, such as a lost database connection, does not stop
an operation at once. It runs again from its saved step after 30 seconds, then
waits twice as long after each further error, up to 10 minutes. The server's
other operations go on meanwhile, unless this one still has an unanswered
request at the provider. At the sixth such error, each less than an hour after
the one before, it ends as `blocked` for you to retry; a read goes on instead,
because it holds nothing back. A failed read of a server is also repeated sooner:
no wait is longer than the time in **Read cloud leases every**, so that the server
takes new sandboxes again within that time once its provider answers. A renewal that
was sent and waits to see its effect is repeated as often, because no other read of
the server runs meanwhile. Only when the provider limits requests do these waits
grow to 10 minutes as well. An acquisition whose create request is not settled
ends as `unknown` at the first such error, because its resource may exist. An
`unknown` operation holds back every other operation of its server, reads and
renewals included, until you retry or resolve it.

A lost or timed-out SSH connection does not stop an acquisition, a release or an
update of a server either, and an unreadable answer to a read of the provider,
such as a maintenance page, stops none of them, nor the release of an abandoned
replacement node. The operation repeats the step after the same waits. At the
sixth run in a row that ends this way, after about 15 minutes, it ends as
`blocked` for you to retry. While a create is not settled, or a deletion has
begun, it goes on instead, because a server at the provider may still be paid
for. Two cases are not repeated: the first contact with a server that you add,
and the copy to a replacement node. An
update whose deployment lost its connection goes on even while its Host is
offline, because the deployment may be the reason: it finishes when the Host runs
the new release, and restores the previous one when the deployment failed. The
answer to a request that creates or deletes something never leads to a second
request on its own.

An internal error in the steps of a node replacement stops it at once, or after
the takeover repeats only the cleanup, as
[Automatic CloudLab node replacement](#automatic-cloudlab-node-replacement)
describes. An error outside those steps, such as one while the server's record is
read before they begin, runs the replacement again, and the third stops it in the
same way: claims resume unless its Host had begun to stop, and it alerts. A retry
starts the count again.

The alert `compute_operation_failing` is sent once when another operation ends in
one of these ways, at a read's sixth error, when a replacement cannot be stopped
after six errors, when a release has read the server nine times in a row without
its whole node list or failed six times in a row to stop a node's runner, and
when the release of an abandoned replacement node stops for any reason. It is
also sent at the sixth lost connection or unreadable answer in a row, when an
acquisition or a release of a server of the auto-scaling pool stops for any
reason, because the pool then adds no server until that is settled, unless the
server [is only waiting to be deleted](#when-the-auto-scaling-pool-grows), and
when an update stops for any reason, because its Host takes no new chats. A release that stops after it is
committed alerts for every server, because the server may cost money until its
provider deletes it: the alert gives its name and ID there, to look for and delete.
The alert names the Host or server and the kind of operation; the control plane's
log has the type of an internal error under `compute_operation_failed`.

| Result | Recovery |
| --- | --- |
| CloudLab could not be reached | The message names the endpoint and the reason. An unresolved name, a refused connection or a 60-second connect timeout points at the CloudLab **API address** (`https://boss.emulab.net:43794`) or a firewall in between; a reset connection usually means a proxy; a failed TLS handshake means the URL names a port that is not HTTPS. An expired certificate is CloudLab's to replace; report it. The operation retries after 30 seconds, then waits twice as long after each further failure, up to 10 minutes, or up to the time in **Read cloud leases every** for a read of a server; **Check** on the account (`POST /admin/agent/compute-connections/{connection_id}/validate`) checks at once. |
| CloudLab rejected the API token | CloudLab answers `401` for a revoked token and for one whose CloudLab user was removed or deactivated; the second says that CloudLab no longer has the token's user, although the token has not expired. The operation is `blocked` and the account is marked `rejected`, which renaming it does not clear. Until the account works again it is refused for new and imported servers, its servers say so, their renewals and node replacements wait, and they are read only hourly, near the end of their lease after at most half the time left, but no more often than every 5 minutes. A refusal that has passed is cleared by a read that CloudLab answers or, for an account without servers, by pressing **Check**. Otherwise, sign in to CloudLab as an active user, create a Portal API token, and save it with **Edit** on the **Cloud accounts** page, which checks the account and its servers again. |
| The account needs its token again | The **API address** of CloudLab was changed, or it is not known which address the token was entered for. Nothing was sent. The operation is `blocked` (`credential_address_changed`). Enter the token with **Edit** on the **Cloud accounts** page, or [set the former address again](#the-cloudlab-api-endpoint), then retry the operation. |
| SSH key or identity refused | Fix the machine or key, update the connection and retry the same operation. Host-key checks stay on. |
| Cloud create unanswered, no UUID saved | On CloudLab the operation waits (`create_unconfirmed`) and reads the project's experiments. The one with the server's name, profile and SSH key, created after the server was added, is adopted. If none has appeared 15 minutes after the create was sent, it is sent again under the same name, which CloudLab refuses while an experiment holds it, so a late create can never make a second one. Two such experiments, one that appears only after the create was sent again (its node holds an older registration token), a missing create sent within an hour of a node type being skipped (its name carries the type, so one sent again could carry another), or a create under an experiment name set in the server's configuration (only a name made from the server's ID proves ownership) stop the operation as `unknown`; other providers stop as `unknown` at once. For an `unknown` one, find the experiment in the account and project and resolve it explicitly. If the portal has none, **Nothing was created** cancels the operation for good, and the server can be removed once a queued `discard` has freed what the acquisition had set aside, normally within seconds. That is your statement, not checked with the provider, so check the portal first. It is refused once anything names an experiment: a registered node, a saved UUID, node or Host, or a provider diagnostic. Autoscaled acquisitions cancel on their own. |
| UUID saved, later observation failed | Repair access and resume. Releasing the server deletes that experiment by its UUID. |
| Installation or readiness failed | Check the deployment checks, fix the prerequisites or profile and retry; the resource is not destroyed. |
| Extension pending or unknown | Check the real expiry. Retries keep the fixed target; a shorter extension is not success, and the provider may refuse or limit it. An expiry unchanged ten minutes after the request blocks as `extension_unconfirmed`, so other operations and a replacement can proceed; retry sends the same target. With less than twenty minutes left, a request whose answer was lost is sent again with the same target after half the time left, once a read shows the expiry unchanged. |
| Retained state remains | Keep the resource available or manage its chat lifecycle; stopped containers and archived chats count. |
| Release committed, response unknown | Keep admission closed and confirm the exact resource ID; cancellation cannot undo a release. The deletion of the same resource ID is requested again if the provider shows the server as ready, failed or in an unknown state: at once the first time for a ready server, otherwise five minutes after the last request. After 30 minutes without a confirmation `compute_operation_failing` alerts once with the server's name and ID at the provider: look for it there, and delete it if it is still there. |

A CloudLab DELETE answering `204` confirms deletion of that experiment UUID, and
so does a terminal experiment object with the same UUID and project. A `404`
alone does not, because token visibility can change: the adapter reports
`resource_visibility_unknown` and keeps the reservation, and a lost DELETE
acknowledgement followed by `404` stays pending until the provider confirms.
Restore access and retry; never edit the database to infer deletion. When the
machine is gone and access cannot be restored, [force the server's
removal](operations.md#removing-a-server) instead.

After a DELETE a `404` is enough (`not_found_after_delete`) in two cases, in
which no Host ever took work on the server. One is an experiment that no read
showed with a node: CloudLab fails one that it cannot place and removes it on its
own, and may answer the DELETE with `400` meanwhile. The acquisition then tries
the next type, or fails if the type is fixed, and the pool or the move goes on. If
you added the server yourself with a fixed type and the experiment disappears before
its failure was read, the acquisition stops as `blocked` instead: look for it in
CloudLab, and Retry reads it again.
The other is a replacement node that a move gave up, if its release read it before
it sent the DELETE and only the answer was lost. In both cases the credential must
be the one that created or last read the experiment. A new name for the account or
**Check** does not change it; saving another token does, and the server then stops as
`blocked` unless a read with that token has shown the experiment. An acquisition that you
resolved with an experiment UUID is never ended this way, because a mistyped UUID
answers `404` too.

In both cases Cloud Agent reads the list of the CloudLab project every 5 minutes
for the next hour. If the experiment is in it, `compute_operation_failing` is sent
once ("lists a server again"), the experiment is deleted again, and the hour starts
over. If no list can be read for 2 hours, or the credential has changed, the same
alert names the experiment, so that you can look for it; the reads end after 24
hours. The records of the server stay until then, and removing it by hand is
refused with `deletion_not_confirmed`.

In every other case a missing experiment counts as ended (`expired_not_found`)
only ten minutes past its recorded lease deadline. Renewal continues while
retirement waits on retained state, and does not clear a manual drain or
resource-owned admission holds. The claim transaction enforces the last known
lease cutoff even if the resource worker stops.

An automatic renewal that the provider refuses or does not confirm ends as
`blocked`. The control plane asks again after 5 minutes, then waits twice as
long after each further refusal, up to an hour but never more than half the time
left, until the lease is extended or ends. The last request goes out within 5
minutes of the end. A provider that is busy or gives no usable answer does not
end the renewal: it stays open and is tried again at least every 10 minutes, and
near the end after at most half the time left. `compute_operation_failing` is
sent for each lease end at the first refusal, or after 15 minutes without an
answer, or half the time the lease had left if that is shorter. It is sent once
more when a renewal in trouble is still not granted 30 minutes before the end,
or when half the renewal window is left if that is shorter, also while the
provider refuses the account's credential. That alert names the cause, and when
the server and everything that is only on it will be gone unless the lease is
extended first. Trouble that begins that late sends only this one. A restart of
the control plane may repeat either. An account that needs its token again
[has an alert of its own](#the-cloudlab-api-endpoint) at once. Each new request reads the lease first and
asks for the current policy's horizon from the time it is made. It asks for
nothing when the lease already ends later, when renewal was turned off
meanwhile, or when the policy now allows less. Nothing is asked for a server
whose release is committed, nor while the provider refuses the account's
credential.

A server's **Lease** tab says when its lease ends, what renews it and when that
was last asked for. **Renewal** reads `Refused` after a request was refused, and
`Paused` while the control plane asks for nothing, with the reason: the provider
refuses the account's credential, the account needs its token again, or the
provider's last answer named no end. **Needs attention** on the Overview lists a
lease whose renewal was refused, one whose account needs its token again, and one
that ends within three days with nothing to renew it.

**Extend now** asks for a longer lease by hand, by a number of hours or days from
the present end, or until a date. Each request names a fixed end, so asking again
after a lost answer adds no time twice. The dialog shows the last request while
it is open or less than 10 minutes old, with the end it asks for and who asked.
If the end of the lease changes while the dialog is open, the first press sends
nothing and says so. CloudLab is sent the reason; Chameleon is sent only the new
end.

| Action | Effect |
| --- | --- |
| `Pause` | The Host takes no new turns, and none for the sandboxes it holds; running turns finish, and its sandboxes stay. `Resume` puts it back to work. |
| `Remove server` | Revokes the Host credential and leaves the machine intact. Its running turns, environment tests and prebuilds finish first; waiting for a test or a prebuild takes at most 30 minutes. If another Host can take its sandboxes, the Host first moves them out as [before a lease ends](#moving-sandboxes-out-before-a-lease-ends): it shows `removing`, takes no new work, stops each idle sandbox into a checkpoint for handover, and is revoked once none is left and its work has finished. Stopped sandboxes covered by a checkpoint move when it is revoked. The dialog asks first and names the reason if no other Host can take a sandbox now, if checkpoints are off, if the Host has not applied the latest archive settings, or if a sandbox can never move. Removed anyway, a stopped sandbox covered by a checkpoint waits until another Host joins, because its old Host does not take it back, and any other sandbox stays on the Host until the Host is set up again, since a removed Host cannot come back by itself. A Host that has neither registered nor reported for 10 minutes is revoked at once. |
| `Keep server` | Returns a `removing` Host to work; moved sandboxes stay where they are. |
| `Remove server`, while `removing` | Revokes a `removing` Host at once. Its running turns are requeued once, or marked lost if they may already have run; its environment tests and prebuilds fail, and unmoved sandboxes stay on it. |
| `Forget` | Under **Removed**, over the list of servers, which says why, when and by whom each was taken out of use: deletes the record. A Host's record goes only when nothing depends on it. A `cold` sandbox, waiting in its checkpoint for any Host, does not block it, and neither does one that never had a container. |
| `Release server` | Releases the whole allocation (for CloudLab, the experiment) and cancels any acquisition or queued upgrade still waiting on it. An autoscaled server's profile returns to the pool once the release is confirmed. Existing SSH has no cloud-destruction capability. |
| `Remove server`, once no Host is at work | Deletes the server's records once its resource is released, was never created, or (attached without release) its Hosts are disabled; it calls no provider. An operation still running, confirming a provider call or `unknown` keeps them ([Removing a server](operations.md#removing-a-server)). Ticking **The machine is gone** in the dialog, [where it is offered](operations.md#removing-a-server), ends the server on the administrator's word, releasing nothing, then removes its records. A server whose lease has run out is removed on its own once its provider confirms it gone; one released before its lease end, an hour after that. |

**Servers** and a server's own page count its sandboxes as **Sandboxes** lists them:
those running there and those stopped there. A sandbox that waits in its checkpoint
is on no server.

A Host held by a deployment drain shows `updating`; one paused here or through
the `/drain` API shows `paused` and offers `Resume`.

Release requires complete scope, no global placement reference, no running,
in-flight or retained dependencies, and a fresh inventory of the sandbox manager
and the machine; there is no force. Stopped or unknown containers, orphan
networks or volumes, an offline sandbox manager, and any file under the Host's
state directory other than its enrollment credential, checkpoint receipts,
confirmed removal receipts and the receipts of a finished sandbox deletion block
it. A receipt counts only when it matches what the control plane recorded; the
audit log keeps a deletion's record after its account is erased. A checkpoint
receipt that the control plane never recorded, or that was erased with its
account, also counts once its container is gone and the sandbox was deleted, or
its container was removed from that server on record. For an erased sandbox the
removal receipts count in the same way. A checkpoint that was never finished
blocks the release until its sandbox is deleted. A deletion that is not
finished, or left a part of its archive on the disk, blocks the release.
The receipts of an aborted deletion block it too, until the sandbox is deleted
or removed. [Earlier releases](upgrade-notes.md#archives-deleted-by-earlier-releases-keep-their-server-from-being-released)
left receipts that always block it.
Only a CloudLab node whose host-key registration never completed needs no
inventory.

While the provider does not list every node of the server, as during a restart of
the server or maintenance at the provider, the release waits
(`resource_scope_incomplete`). It reads the server again after 30 seconds, then
less often, down to every 10 minutes, and goes on by itself once the list is
whole. The server's renewals wait for the list too.
After nine such reads in a row, about 45 minutes, `compute_operation_failing` is
sent once and the operation says what you can do: check the server at the
provider, cancel the release to keep the server, or, if the machine is gone,
[force its removal](operations.md#removing-a-server). A release that has already
asked the provider to delete the server cannot be cancelled. The release of an
abandoned replacement node does not need the list, because that node never ran its
Host.

Before the inventory, release removes the stopped containers left by groups that
moved away (handed over through a checkpoint, restored elsewhere or deleted),
retrying each until the Host confirms, and counts them in `superseded_removed`.
It then stops each node's runner with `docker stop`, removes the runner's
leftover self-test sandboxes, and keeps the findings under `inventory`; the
sandbox manager keeps running. While the runner cannot be stopped, as when Docker
does not run on the node, the release waits (`host_quiesce_failed`) and tries
again by itself. It repeats the inventory only when Docker could not be read and
nothing else was found; any finding stops it for attention.

## Moving sandboxes out before a lease ends

A Host whose allocation does not use automatic replacement moves its sandbox
groups to other Hosts before its lease ends, one at a time, through their
[restorable checkpoints](operations.md#restoring-a-removed-hosts-sandboxes).
The lead is **Move sandboxes before the end** on the server's **Lease** tab: 2
hours by default, 0 to turn it off. With
renewal on, extension is tried 15 minutes before the window opens, so only a
lease that could not be extended starts a move; the window ends 25 minutes
before the extension horizon.

Inside the window the Host gets a `move_out` admission hold only when its groups
can move:

- lifecycle archives and checkpoints are on, and every Host of the allocation
  has applied the current archive revision;
- another online Host that restores and archives on that revision would pass
  admission for new groups now. A Host under a `new_groups` hold, in its own
  lease window or with a stale observation does not count, and of two Hosts
  entering their windows together only one moves out. An `untrusted-kata-v1`
  group also needs a target that runs Kata.

Without a target nothing changes, and the Host serves until its lease ends. A
started move continues if its target goes away, and stops if checkpoints do.

During the hold the Host claims nothing. Every 15 seconds the control plane
stops each idle group as an administrator would; a group with a running turn,
operation or open terminal waits for a later pass. The stop stores a final
checkpoint, after which the group is `cold` and its next turn is restored on
another Host; the user sees that message wait a little longer. A sandbox whose
deletion failed before its archive moves like any other; a pending or verified
deletion is left to finish.

In an autoscaled pool, a moving-out member stops counting toward
`min_hosts`, so its replacement is acquired while it still serves. It still
counts toward `max_hosts`: keep `max_hosts` at least one above `min_hosts`, with
a spare deployment profile, or the replacement waits. The Servers page shows the
member as _moving out_, and it is released at its lease end; once its provider
confirms it gone, its records are removed too.

| Alert | When |
| --- | --- |
| `compute_move_out_blocked` | Once, when the window opens with groups that would stay. The reason is `archives_disabled`, `checkpoints_disabled`, `host_offline`, `archive_settings_not_applied` or `no_restore_target`, or the number of groups that can never move (no checkpoint, or an image no other Host can pull). |
| `compute_move_out_unfinished` | Once, if groups are still unmoved five minutes before the lease ends, or the claim-stop lead if longer. |
| `compute_groups_lost_with_server` | When the provider confirms the machine `terminated`. Covered stopped groups become `cold`; every other group lost its only copy. Once the Host has been silent 10 minutes with no turn, claim or Fork in flight, those groups and their chats become LOST and their queued turns fail. A group being deleted without an archive is deleted instead. The Host row stays until you choose **Remove server** on its page, or until the server is removed on its own, once its lease end has passed or, if it was released, an hour after it was found gone. |

## Automatic CloudLab node replacement

Replacement moves one whole Host, stopped sandboxes and native sessions
included, keeping the Host name and sandbox namespace and enrolling a fresh
credential. It does not rebuild context from transcripts. Before enabling it:

1. Use a **provisioned, managed** single-Host CloudLab allocation with
   `host_key_source=registration` and the private Cloud Agent profile.
2. Prepare two alternating deployment profiles with distinct tunnel keys and
   reverse sandbox manager ports, pinning the same `deployment_sha` and
   `source_sha256`. Replacement never picks a profile from another release, and
   a host rollout advances both. Keep Docker and containerd versions compatible,
   and set `data_mount` to the local disk, for example `/mydata`.
3. Turn on **Renew automatically** and **Replace the node** on the server's
   **Lease** tab, with the **Reason given** and the **Node types, in order**.
   Replacing starts at least 3 hours before the end, so the page raises a shorter
   **Ask before the end** with it, and **Extend by** to at least 4 hours. **Replace
   a node after** is 7 days by default. Saving does not start a move. **Replace
   server** on the same tab does, once a node type is saved.
4. Set **Webhook** under **Admin → Settings → Alerts and logs** (initially
   `AGENT_ALERT_WEBHOOK_URL`) for external alerts; without it, events stay in
   the logs and operation status.

In the renewal window, extension is tried first. A refused or unconfirmed
extension starts replacement, and a node at maximum age moves instead of
extending while the move is on time. A move unfinished at its drain deadline, or
one that blocked, failed or was cancelled, keeps the old node extended. Failed
candidates are released before the next type is tried. Configuration or
credential errors stop at once, and the same failure on three types stops with
an alert. A capacity refusal before any resource is named releases the
candidate at once instead of after the two-hour candidate limit; rate limits
and unknown outcomes never count as capacity refusals. A candidate that CloudLab
shows as ready without all its nodes is released earlier, once it has waited longer
than the old node's lease still lasts, so that another type can be tried. Retry
resumes the saved operation.

The candidate installs the host recipe and takes a live pre-copy without
enrolling or claiming; the source then waits for an idle moment. At the drain
deadline, 160 minutes before expiry with the default two-hour turn limit, new
claims pause even if the candidate is still preparing. Running turns finish and
new messages queue; no move kills an active turn. Environment runs, sign-ins and
forks finish too, unless the lease ends in less than 40 minutes. The worker then stops the
runner, then the sandbox manager for up to 10 minutes (it stops each sandbox
cleanly and, with lifecycle archives on, stores its final archive), then the
remaining containers and daemons. It copies the final changes, transfers the
database binding, and starts and verifies the replacement. The records of
checkpoints that this stop left unfinished or unreported are copied too, and the
replacement stores and reports them. So are first archives that wait for their upload
and deletions whose archive was already sent. They go to the replacement's system
disk. If they do not fit there, the Host is not stopped: the move waits for archives to
be stored, looks again every minute, and sends the alert `compute_rotation_waits_for_disk`
with the missing size, and again every day. Claims stay open until the drain deadline,
when it alerts again. 40 minutes before the lease ends the move goes on and leaves behind
what does not fit. An archive of a deletion is packed again on the replacement. A first
archive that waits for its upload is lost, and the alert `compute_rotation_archives_left`
and the finished move name its sandbox. If the files that never leave the old server do
not fit, the move blocks at once with `replacement_disk_full`. A Host that waits gets no
update until the move ends: after a control-plane update it takes no new chats. The Host
credential is not copied. Claims
resume only after the takeover is recorded. A Host that is draining stays draining
on its new node. Removing the Host before it was stopped ends the move as cancelled
and releases the replacement; a later removal is finished after the move. If the
replacement already holds a copy, the control plane first asks the old server over SSH
whether it still has the container of each sandbox. If the old server does not answer or
one is missing, it keeps the replacement and blocks (`source_silent_copy_kept`). **Retry**
asks again; **Cancel**, with confirmation, is the way out when the containers are gone.

The lease settings of the server go along when the Host changes its node: whether and
how the lease is renewed, whether the node is replaced, and whether this deployment
manages it. A change saved while the replacement is prepared holds on the new node, and
one saved after the switch comes back if the move does. The audit log records it for the
new node as a change by `service:compute-rotation`. Until the old node is released, a
change on the node without the Host is refused with `allocation_without_its_host`.

Before the takeover, a failure restores the source. If the connection was lost while the
source stopped, its restart waits until the grace period that is running there ends,
and the rest of that stop is dropped. If the replacement cannot
be confirmed stopped, claims stay paused and the operation blocks. A source
restart that loses SSH or times out is retried for 25 minutes; one that still
fails, or any unexpected error after the source began stopping, blocks with the
urgent `compute_rotation_failed` alert and keeps claims paused. An unexpected
error before the stop blocks and resumes claims. Cancellation works until the
stop begins. Cleanup failures retry without interrupting the replacement, and
releasing the source still passes the retained-state and allocation guards.

A source whose provider confirms it gone before the takeover is verified ends
the move, and no other type is tried. Each case sends
`compute_rotation_failed`:

- The replacement holds no copy: it is released and the move ends as `failed`
  (`source_ended`).
- It holds an earlier copy, whole or partial: that may be the last copy of the
  Host's files, so it stays leased and the move blocks
  (`source_ended_copy_kept`). The Host is never started from an earlier copy,
  and its chats without a checkpoint are still marked lost, so take what you
  need from the node over SSH. Unless renewal is on, its lease ends and the
  copy ends with it. **Cancel** then releases it and deletes the copy, once you
  confirm the deletion. A move that had blocked before the end was seen refuses
  **Cancel** until **Retry** has checked this.
- It holds the final copy but did not start: the move blocks with the same code
  and claims stay paused. **Retry** starts the Host there.

A replacement that failed after its copy began is released only once a heartbeat
of the source Host has arrived after the failure, or the source Host was started
again and serves. The move waits for that heartbeat, and **Cancel** asks for the
same confirmation during the wait. When none has come for 90
seconds, it keeps the replacement and blocks (`source_silent_copy_kept`): the
provider may not have reported the end of the source server yet. **Retry** once the Host answers, or
**Cancel**, with the same confirmation, to release the replacement and delete
its copy.

A source Host that answers may still have lost a container. So a failed replacement
that may hold a copy is released only once the source server lists, over SSH, the
container of each sandbox recorded on it. This also holds after a rollback. While one
is missing, or the server does not answer, the move asks again every minute. After five
tries it blocks (`source_silent_copy_kept`), and the message and the alert name the
missing containers. **Retry** asks again; **Cancel** needs the same confirmation. A
replacement that is kept may cost money, so the alert `compute_rotation_copy_kept` is
sent once a day while a move is blocked with either code.

A move that blocks after the stop began still holds its Host. Deletions of the Host's chats
and erasures of their accounts wait then, because either server may have the files. The
alert, the move's message and a daily alert say so. Once the old server and the replacement
have both ended, deletions and erasures no longer wait. The move stays blocked, and
`compute_rotation_blocked` is sent once a day until a **Retry** ends it.

A move can also leave a server with a copy of the Host's files while the machine the Host ran
on has ended: a replacement that is kept, one that stays as a server of its own after the move
was cancelled, or an old server whose replacement ended. Deletions of the Host's chats wait
until that server has ended. An erasure waits for it too, also when the Host still runs, unless
the account's files were deleted before the move began. The alert
`compute_rotation_copy_kept` names such a server once a day after the move has ended.

An old server can be released once you have emptied it, as described for `replacement_ended`
below. **Release** does not end a replacement that is kept: the move stopped Docker there, and
the copied containers hold a release back. It may have the only files, so save what you need
from it over SSH first. Check as well that no Host runs there: a server where one runs, or
ran until it was removed from the pool, is no copy, and stays
([upgrade notes](upgrade-notes.md#replacements-record-that-their-host-moved-in)). Then end it
in one of two ways:

- Turn off its renewal and let its lease end.
- Delete the machine at its provider. Then choose **Remove server** on its page, and tick **The
  machine is gone** if the dialog offers it.

Before the source stops, and before each copy after the first, the control plane asks
it for the same containers. One that the source has lost, but an earlier copy brought to
the replacement, stays there and is entered into Docker again under its own id. Its chat
goes on with the files of that copy, without later changes. The alert
`compute_rotation_containers_missing` and the finished move name it. If Docker cannot take
it back, for example because its image is gone, the move goes on and its files stay below
`/var/lib/containerd/cloud-agent-kept` on the replacement. They stay there, also through later
moves of the Host and when the chat goes on with a new container. Deleting the chat or erasing
its account deletes them, and a server that still has such files is not released. The archive
that a deletion can make first contains only the chat's current container, so copy these files
from the server before if you need them. The alert also
names a lost container that no earlier copy brought. A container cannot be kept on a node
whose Docker uses the `overlay2` storage driver, and the alert says so there. A container
whose chat was deleted is not kept, also when the chat is deleted while the source stops.
While a Host changes servers, the end of its old server does not finish a deletion: the Host
does that on its new server.

When the source gives no answer, the replacement sets all recorded containers aside for the
last copy, while the Host is stopped, and deletes afterwards what it did not need. On a
virtual machine with four cores and its files in memory this took 17 seconds for 200
containers with 4,000 files each. On a disk it takes longer.

For both codes the operation carries the reason as `cancel_acknowledgement`,
and the API accepts a cancel only with that value as `acknowledged_reason`. A
cancel from a page read before the move blocked is refused with
`rotation_copy_unacknowledged`, and the copy stays. The operation keeps the
reason when the move blocks again with another code. A move that blocks with
another code while the source Host is silent carries it too. Without a reason,
**Cancel** asks the source server over SSH first, once the replacement holds a copy.
If that server does not list all its sandboxes, nothing is cancelled and the operation
carries `source_silent_copy_kept` from then on. The reason goes
away when the replacement is given up, or when the move runs again and the
source Host answers. One that **Cancel** found itself goes away only when the source
server lists all its sandboxes again.

A replacement that its provider ends after the takeover, before the old copy is
deleted, leaves the old server with the last copy of the Host's files. That
server is then neither wiped nor released: the move ends as `failed`
(`replacement_ended`) with a `compute_rotation_failed` alert. If the deletion
of the old copy had begun, the move's message says so, and the files may be
gone. Take what you need from the old server. Its release needs a running
Docker and an empty node, and the move stopped Docker there. Start it with
`systemctl start docker`, then remove the sandbox containers with their
networks and volumes, and the Host's files under `/var/lib/cloud-agent`. Then
release the server. The records of the ended replacement can be removed only
after that release has begun.

A server whose Host is moving is not released, and a server that is being
released is not moved. Cancel the one before you ask for the other, or wait until
it ends; a retry is refused in the same way. Two releases of the old server go
ahead: the one the move itself asks for after the takeover, and an
administrator's while the move is blocked at a point where **Cancel** is refused,
because the old node began to stop. Retry such a move first. If it keeps failing,
release the old server. While the Host still belongs to the old server, its chats
hold that release back, as for any server. Once the Host had moved:

1. Start the release. The move stopped Docker on the old node, so the release
   waits (`host_quiesce_failed`).
2. Save what you need from that node: it has the original files, and the copy on
   the replacement may not start. Start Docker and empty the node as described
   for `replacement_ended` above. Containers that the move stopped stay stopped.
   If `docker ps` lists one, stop it first.
3. A release that found something on the node blocks (`inventory_not_empty`).
   Retry it once the node is empty.
   A release that could not read a directory there blocks as well
   (`host_state_unreadable`) and names the path. Repair the disk, or save what
   you need and delete that directory, before you retry.
4. When the release is finished, cancel the move.

A move that is still open when its old server has been released cannot go on,
unless only its cleanup is left. Once that release is finished, **Cancel** ends
the move and keeps the replacement as a server of its own, with the Host if it
had already moved. Unless renewal is on, its lease ends and the files on it end
with it. The key that the old server copied with may still be authorized there:
remove the `ca-transfer` line from `~/.ssh/authorized_keys` of the account that
Cloud Agent signs in with. Release the server like any other when you no longer
need it.

### Acceptance before enabling production traffic

Use disposable staging conversations and dedicated profiles. Record operation
IDs, node identities, the release revision and the observed pause, without
credentials.

- Create a node through the deployed registration endpoint and check that SSH
  uses its pinned key.
- Run Claude Code, a Fork and Codex with files and distinct context markers,
  use **Replace server**, and check native continuation, Fork separation,
  files and container IDs. Repeat across CloudLab sites.
- Send a message while claims are paused; it must queue and run once after
  takeover, and the source must no longer authenticate.
- Exercise refused renewal, an unavailable first hardware type, a failed final
  copy, a failed target start and a control-plane restart. Check rollback or
  continuation of saved steps, release of failed candidates, and that no
  allocation or serving copy is duplicated.
- Run the policy for **two weeks with at least two automatic moves**, checking
  alerts, cleanup and retained chats.

Losing the only source disk, or having no replacement capacity before expiry,
can still lose sessions; keep off-node backups where required. Before live traffic, verify the
CloudLab profile end to end: deployment, a real task, retained continuation and
Fork on one Host. Renewal success and unit tests, which mock HTTP and SSH, do
not prove the profile's virtualization or network suitability.
