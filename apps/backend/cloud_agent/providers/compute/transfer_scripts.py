"""The scripts that copy a Host's Docker, containerd and checkpoint state from node to node.

:class:`~cloud_agent.providers.compute.host_bootstrap.SshHostBootstrap` sends
them over SSH and reads their answers. The source makes a one-off key
(``_TRANSFER_KEY``); the target accepts it for rsync's receiving server only
(``_AUTHORIZE_TRANSFER``, ``_TRANSFER_RECEIVE``); the source pushes
(``_PUSH``); the target drops the key afterwards (``_REVOKE_TRANSFER_TARGET``).
Two real nodes run them in ``tests/external/test_host_move_out_two_nodes.py``.
"""

from __future__ import annotations

from cloud_agent.providers.compute.keep_scripts import KEPT, THERE

_TRANSFER_KEY = (
    "umask 077; d=/var/lib/cloud-agent-transfer; mkdir -p $d; "
    "[ -f $d/key ] || ssh-keygen -q -t ed25519 -N '' -C ca-transfer -f $d/key; cat $d/key.pub"
)

# The forced command of the transfer key on the target. The copy in _PUSH sends
# only rsync's receiving server, through sudo, into the directories it copies;
# anything else — a shell, another program, rsync --sender reading the target's
# files back, another destination — is refused before it runs. Receiving into
# /var/lib as root still trusts the source with the target's container state,
# which is what the copy is for, but no longer with an interactive root shell.
# Server arguments are what rsync 3.2.7 (Ubuntu 22.04 and 24.04) sends for the
# _PUSH options, and rsync 3.4.1 (Ubuntu 26.04) sends the same: one short-option
# cluster ending in its capability string, a few long options, then "." and the
# destination.
_TRANSFER_RECEIVE = r"""
import os, re, shlex, sys
destinations = {
    '/var/lib/',
    '/var/lib/containerd/io.containerd.snapshotter.v1.overlayfs/snapshots/',
    '/var/lib/containerd/io.containerd.content.v1.content/blobs/sha256/',
}
options = {'--stats', '--numeric-ids', '--delete', '--no-r'}
try:
    argv = shlex.split(os.environ.get('SSH_ORIGINAL_COMMAND', ''))
except ValueError:
    argv = []
if not (
    len(argv) >= 7
    and argv[:4] == ['sudo', '-n', 'rsync', '--server']
    and argv[-2] == '.'
    and argv[-1] in destinations
    and all(
        re.fullmatch(r'-[ldHogDtpAXrRxS]+(?:e\.[A-Za-z]+)?', flag) or flag in options
        for flag in argv[4:-2]
    )
):
    sys.stderr.write('this key only receives the Host state transfer\n')
    raise SystemExit(1)
os.execvp('sudo', argv)
"""

# Runs as the management user on the target; sudo only for daemon and state steps.
_AUTHORIZE_TRANSFER = (
    THERE
    + r"""
import ipaddress, json, re, socket, subprocess, sys
from pathlib import Path
params = json.loads(sys.argv[1])
def refuse(reason):
    print(json.dumps({'authorized': False, 'reason': reason}))
    raise SystemExit(0)
marker = subprocess.run(['sudo', '-n', 'cat', params['root'] + '/.compute-identity.json'], capture_output=True, text=True)
try:
    if marker.returncode or json.loads(marker.stdout) != params['identity']:
        refuse('deployment_identity_conflict')
except ValueError:
    refuse('deployment_identity_conflict')
# Checked before anything here changes. The key works only from the source, as
# this machine resolves the address the control plane reaches it at; sshd
# matches from= against the peer's address.
try:
    sources = sorted({
        str(ipaddress.ip_address(info[4][0].split('%')[0]))
        for info in socket.getaddrinfo(params['source'], None, type=socket.SOCK_STREAM)
    })
except (OSError, UnicodeError, ValueError):
    sources = []
if not sources:
    refuse('transfer_failed')
receive = Path.home() / '.ssh' / 'ca-transfer-receive'
if not all(re.fullmatch(r'[A-Za-z0-9_./+-]+', path) for path in (sys.executable, str(receive))):
    refuse('transfer_failed')
quiet = {'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}
if subprocess.run(['sudo', '-n', 'systemctl', 'stop', 'docker.socket', 'docker', 'containerd'], **quiet).returncode:
    refuse('transfer_failed')
if params['first']:
    # A staged node holds no Host state yet. Empty its fresh daemons so the
    # copy becomes an exact replica rather than a merge.
    for path in ('/var/lib/docker', '/var/lib/containerd'):
        if subprocess.run(['sudo', '-n', 'find', path, '-xdev', '-mindepth', '1', '-delete'], **quiet).returncode:
            refuse('transfer_failed')
ssh = Path.home() / '.ssh'
ssh.mkdir(mode=0o700, exist_ok=True)
receive.unlink(missing_ok=True)
receive.write_text(RECEIVE_PROGRAM)
receive.chmod(0o700)
keys = ssh / 'authorized_keys'
current = keys.read_text() if there(keys) else ''
entry = (
    'restrict,from="' + ','.join(sources) + '",command="' + sys.executable + ' -I '
    + str(receive) + '" ' + params['key']
)
# One transfer key at a time: an entry from an earlier attempt, or from a
# control plane that authorized it without these restrictions, is replaced.
kept = [line for line in current.splitlines() if not line.endswith(' ca-transfer')]
keys.write_text(''.join(line + '\n' for line in [*kept, entry]))
keys.chmod(0o600)
print(json.dumps({'authorized': True}))
""".replace("RECEIVE_PROGRAM", repr(_TRANSFER_RECEIVE))
)

_REVOKE_TRANSFER_TARGET = (
    "rm -f ~/.ssh/ca-transfer-receive; "
    'f=~/.ssh/authorized_keys; [ -f "$f" ] || exit 0; '
    '{ grep -v \' ca-transfer$\' "$f" || true; } > "$f.ca"; '
    'mv "$f.ca" "$f"; chmod 600 "$f"'
)

# What the final copy takes of the Host's archives, below /var/lib. Reads ``params['host']``.
# The control plane may still ask about an archive that was sent, up to the answer that its
# container is gone. One that was not sent is packed again on the target. Once its removal is
# authorized only the receipts are read, so the archive itself is left behind.
# When not everything fits, ``params['room']`` says how many bytes may go beside the files that
# last. The first archives go before the deletions' archives, which the target packs again from
# the containers: it needs only their receipts.
_MOVED_ARCHIVES = (
    THERE
    + r"""
def used(path):
    try:
        return path.lstat().st_blocks * 512
    except FileNotFoundError:
        return 0

def over_the_room(host, room):
    top, sent, left = moved_archives(host)
    # COMPAT(remove-after=2027-01-31): what a sandbox manager of an earlier release packed before a
    # new chat's first prompt. Later ones remove it at their start.
    first = [(sum(used(path) for path in entry.rglob('*')), entry) for entry in Path('/var/lib', top, 'initial-uploads').glob('*/*') if not entry.name.startswith('.')]
    packed = [(sum(used(path / name) for name in ('archive.head', 'container-rootfs.tar')), path) for path in sent if path / 'archive.head' not in left]
    behind = []
    for kind in (first, packed):
        for size, entry in sorted(kind):
            if size > room:
                behind.append((size, entry))
            else:
                room -= size
    return [item for item in behind if item in first], [item for item in behind if item in packed]

def moved_archives(host):
    top = 'cloud-agent/' + host + '/sandbox-archives'
    place = Path('/var/lib', top)
    # Not a glob, which passes over a directory it cannot read.
    sent = sorted(path for path in place.iterdir() if there(path / 'upload.json')) if there(place) else []
    left = [path / name for path in sent if there(path / 'commit.json') for name in ('archive.head', 'container-rootfs.tar')]
    return top, sent, left
"""
)

# Runs as root on both servers: what the final copy will write below cloud-agent, and what is
# free there. That directory is on the system disk, also where the data disk holds the chats.
# An archive leaves the server once it is stored, and takes no room then. What stays is lasting.
_ARCHIVE_ROOM = (
    r"""
import json, os, sys
from pathlib import Path
params = json.loads(sys.argv[1])
"""
    + _MOVED_ARCHIVES
    + r"""
top, sent, left = moved_archives(params['host'])
needed = lasting = 0
first = Path('/var/lib', top, 'initial-uploads')
for root in [Path('/var/lib', top, 'checkpoints'), first] + sent:
    for directory, _, names in os.walk(root):
        for path in (Path(directory, name) for name in names):
            if path not in left:
                size = used(path)
                needed += size
                if root != first and path.name not in ('archive.head', 'container-rootfs.tar'):
                    lasting += size
place = Path('/var/lib', top)
while not there(place):
    place = place.parent
disk = os.statvfs(place)
print(json.dumps({'needed': needed, 'lasting': lasting, 'free': disk.f_bavail * disk.f_frsize}))
"""
)

# Runs as root on the source. The large directories of many independent
# entries (snapshots and content blobs) are spread over parallel streams; one
# more stream carries everything else. -x keeps each stream on the data disk:
# running containers' merged root file systems are mounted under
# /var/lib/docker/rootfs and must never be copied as files.
# The final copy also takes what the Host's archives still need, below
# sandbox-archives: the checkpoint records, that is the checkpoints its last
# stops still owe and the receipts nobody has read yet; the first archives that
# wait for their upload and exist nowhere else; and each deletion whose archive
# was sent. They go with the containers, whose ids and start times they name.
# Only these are named, below /var/lib, which the key already receives into;
# the credential stays on the source.
_PUSH = (
    r"""
import json, os, re, subprocess, sys, tempfile, threading
from pathlib import Path
params = json.loads(sys.argv[1])
"""
    + _MOVED_ARCHIVES
    + r"""
work = Path('/var/lib/cloud-agent-transfer')
known = work / 'known_hosts'
known.write_bytes(sys.stdin.buffer.read())
known.chmod(0o600)
ssh = ' '.join([
    'ssh', '-F', '/dev/null', '-i', str(work / 'key'), '-p', str(int(params['port'])),
    '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'IdentityAgent=none',
    '-o', 'StrictHostKeyChecking=yes', '-o', 'UserKnownHostsFile=' + str(known),
    '-o', 'GlobalKnownHostsFile=/dev/null', '-o', 'UpdateHostKeys=no',
    '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=8',
])
final = bool(params['final'])
destination = params['user'] + '@' + params['address'] + ':'
common = ['-HAXSx', '--numeric-ids', '--stats', '-e', ssh, '--rsync-path=sudo -n rsync']
if final:
    # What _SET_ASIDE keeps on the target stays there.
    common += ['--delete', '--filter=P /containerd/KEPT']
large = ['/var/lib/containerd/io.containerd.snapshotter.v1.overlayfs/snapshots',
         '/var/lib/containerd/io.containerd.content.v1.content/blobs/sha256']
jobs = []
if final:
    # Remove entries the source no longer has; the streams below only sync
    # the entries that still exist. -d updates this one level without recursing.
    for path in large:
        if there(Path(path)):
            jobs.append(['rsync', '-dlptgoD', *common, path + '/', destination + path + '/'])
cleanup, jobs = jobs, []
jobs.append(['rsync', '-a', *common,
             *[part for path in large for part in ('--exclude', path.removeprefix('/var/lib') + '/*')],
             '/var/lib/docker', '/var/lib/containerd', destination + '/var/lib/'])
lists = []
for path in large:
    if not there(Path(path)):
        continue
    entries = sorted(os.listdir(path))
    count = max(1, min(int(params['streams']), len(entries)))
    for index in range(count):
        chunk = entries[index::count]
        if not chunk:
            continue
        listing = tempfile.NamedTemporaryFile('w', dir=work, delete=False)
        listing.write('\n'.join(chunk) + '\n')
        listing.close()
        lists.append(listing.name)
        jobs.append(['rsync', '-a', '-r', *common, '--files-from=' + listing.name,
                     path + '/', destination + path + '/'])
results = []
lock = threading.Lock()
def run(command):
    result = subprocess.run(command, capture_output=True, text=True)
    with lock:
        results.append(result)
for command in cleanup:
    run(command)
# The first job, alone: it creates the directories the parallel streams
# write into. On an emptied target they do not exist yet, and a stream that
# started first failed to create its destination (rsync makes only the last
# path component). The job leaves out the large directories' contents, so
# it is short.
run(jobs.pop(0))
behind = {}
if final:
    top, sent, left = moved_archives(params['host'])
    waiting = []
    if params.get('room') is not None:
        first, packed = over_the_room(params['host'], params['room'])
        waiting = [entry for _, entry in first]
        left += [entry / name for _, entry in packed for name in ('archive.head', 'container-rootfs.tar')]
        ids = []
        for entry in waiting:
            try:
                ids.append(json.loads((entry / 'marker.json').read_text())['sandbox_id'])
            except (OSError, ValueError, KeyError, TypeError):
                pass
        behind = {'first': len(first), 'first_bytes': sum(size for size, _ in first), 'sandbox_ids': ids, 'packed': len(packed)}
    archives = '/' + top
    # -R creates the directories above on the target, and copies nothing else in them.
    # An interrupted write leaves a temporary file. It means nothing, and would block the
    # release of the target.
    for name, unfinished in (('/checkpoints', '.*.tmp'), ('/initial-uploads', '.staging-*')):
        if there(Path('/var/lib' + archives + name)):
            # Hidden, not excluded: --delete removes what an earlier copy brought.
            stay = ['--filter=H /' + str(path.relative_to('/var/lib')) for path in waiting]
            jobs.append(['rsync', '-a', '-R', *common, '--exclude=' + unfinished, *stay, '/var/lib/.' + archives + name, destination + '/var/lib/'])
    if sent:
        listing = tempfile.NamedTemporaryFile('w', dir=work, delete=False)
        listing.write('\n'.join(str(path.relative_to('/var/lib')) for path in sent) + '\n')
        listing.close()
        lists.append(listing.name)
        # H hides a file here only, so --delete still removes one an earlier copy brought.
        hidden = ['--filter=H /' + str(path.relative_to('/var/lib')) for path in left]
        jobs.append(['rsync', '-a', '-r', *common, '--exclude=.receipt-*', *hidden, '--files-from=' + listing.name, '/var/lib/', destination + '/var/lib/'])
pending = list(jobs)
def worker():
    while True:
        with lock:
            if not pending:
                return
            command = pending.pop(0)
        run(command)
threads = [threading.Thread(target=worker) for _ in range(max(1, int(params['streams'])))]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
for name in lists:
    os.unlink(name)
# 24: files vanished while a running source was copied. Only a final copy,
# taken from a stopped source, must be complete.
allowed = {0} if final else {0, 24}
copied = all(result.returncode in allowed for result in results)
total = 0
for result in results:
    match = re.search(r'Total transferred file size: ([0-9,]+)', result.stdout)
    if match:
        total += int(match.group(1).replace(',', ''))
print(json.dumps({'copied': copied, 'bytes': total, 'streams': len(threads), **({'left': behind} if behind else {})}))
""".replace("KEPT", KEPT)
)
