# CI runners in throwaway virtual machines

Each job gets a fresh virtual machine (VM) on one of our own servers. The VM
takes one job, can reach the internet but neither the server nor its network,
and is deleted when the job ends. A job is still root in its VM; it finds
nothing of an earlier job there and leaves nothing for a later one.

No workflow uses these runners until a job asks for their label, `ci-vm`.

## What runs on a server

| Piece | What it does |
|---|---|
| `ci-vm@N.service` | Slot N: creates a disk over the image, runs the VM as an account of its own, deletes the disk, and starts over |
| `ci-vm-ticket@N.service` | Before each VM, registers a runner with GitHub that takes one job. The only unit that reads the GitHub App's key |
| `ci-vm-reap.timer` | Every two minutes, replaces a VM whose job is over but which did not power off, whose job has run for six hours, or which never reached GitHub |
| `ci-vm-image.timer` | Every week, rebuilds the image: Ubuntu's updates, what [`provision.sh`](../provision.sh) installs, GitHub's newest runner |

A VM's network connections are made by its QEMU process, and systemd's address
filter (`IPAddressDeny=`) closes that process to loopback, private, link-local
and multicast addresses, IPv6, the networks the server has an address on, and
every range given with `--deny`. Before every VM, `ci-vm sealed` tries each of
those ranges, and the VM does not start if one is open. Nor does it start once the
server has joined a network that was not there at the last install: run the
installer again.

## Set up a server

You need root on the server and an owner of the GitHub organization.

1. **Start from a clean server.** Take the persistent runners off it. Their jobs
   are root on the server and could read the App's key, so the installer refuses
   while one is there. If they ran code nobody had reviewed, reinstall the
   system. It must be Ubuntu 22.04 or later on x86-64 with `/dev/kvm`.
2. **Create a GitHub App** (organization settings, Developer settings, GitHub
   Apps). Turn its webhook off, give it one permission, the organization's
   "Self-hosted runners: Read and write", and install it on the organization.
   Note its App ID and download a private key. The key can register and remove
   the organization's runners, and nothing else.
3. **Run the installer** from a checkout of this repository:

   ```bash
   sudo deploy/ci-runner/vm/install.sh --org ORG --app-id ID --app-key key.pem \
     --slots 8 --deny 203.0.113.0/24
   ```

   Each slot takes 4 CPUs, 17 GiB of memory and up to 60 GiB of disk under
   `/var/lib`, and the server keeps 16 GiB of memory and 40 GiB of disk for itself.
   Name every public address range of the server's network with `--deny`: the
   server cannot know them, except the ones it has an address on. The first run
   builds the image. Then delete your copy of the key.
4. **Check it**: `sudo deploy/ci-runner/vm/install.sh --check` tries the address
   filter and reports every slot without a VM.
5. **Send it one job** before any workflow relies on it: a branch with a workflow
   whose job has `runs-on: [self-hosted, Linux, X64, ci-vm]`.

## Look after it

- A VM's console is in the server's journal: `journalctl -u ci-vm@1`. That is all
  that is left of a VM afterwards.
- To change a setting, run the installer again. It remembers the denied ranges, in
  `/etc/ci-vm/deny`. A VM that is waiting or at work keeps the old settings until it
  has done a job; run `install.sh --stop` first to have the new ones at once.
  Lowering the number of slots ends the jobs of the slots it removes.
- To take a server out of service, run
  `sudo deploy/ci-runner/vm/install.sh --stop`. That ends the jobs it is running.
- To rebuild the image now, run `sudo systemctl start ci-vm-image`. VMs already
  waiting keep the old image until they have done a job.
- The VMs ask the public resolvers 1.1.1.1 and 8.8.8.8, because the server's own
  are closed to them. Where the network blocks those, change `RESOLVERS` in
  [`guest/setup.sh`](guest/setup.sh).

## What this does not do

- It does not stop a job from using the internet, or from using up its own VM.
- A fault in QEMU or the kernel's KVM could let a job out of its VM. The job would
  then be an account that owns only its own VM's disk, but keep the server
  updated.
- The VMs have no nested virtualization, so a job that starts a Kata VM cannot run
  in them.
- A job can read its own runner's registration, which is good for that one job.
