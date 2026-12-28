"""The scripts that carry a container over the last copy of a move when the old server lost it.

The last copy makes the target's Docker and containerd state that of the source, their databases
included, and deletes the rest. A container that an earlier copy brought and the source has lost
since would go with it. So the target first sets its files aside (``_SET_ASIDE``), and afterwards
enters it into the new state again, under its own id (``_PUT_BACK``). Docker then lists it like any
other stopped container.

Every copy after the first replaces the databases, so a container is set aside before each of them.

What Docker did not take stays aside until its sandbox is deleted, also through later moves. By then
its chat may go on with a new container, so ``_LIST_ASIDE`` names the sandbox of each container set
aside, and only the containers of deleted sandboxes are dropped.

Both run as root on the target while its Docker is stopped. ``ctr``, which comes with containerd,
reads and writes containerd's records of the container's files. Those files are hard links, so
neither step copies them, and a step that was cut short can run again.
"""

from __future__ import annotations

#: Below containerd's directory, so that a hard link reaches it. The last copy leaves it alone.
KEPT = "cloud-agent-kept"

#: Whether a path is there. For every script that runs on a server's own Python and acts on the
#: answer: from 3.14 on ``Path.exists`` and ``is_dir`` answer False for any error, so what cannot be
#: read would count as missing. This raises then.
THERE = r"""
def there(path):
    try:
        path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True
"""

_COMMON = (
    THERE
    + r"""
import contextlib, json, re, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
params = json.loads(sys.argv[1])
containers = Path('/var/lib/docker/containers')
kept = Path('/var/lib/containerd/KEPT')
def whole(place):
    # Unless the mark is known to be missing, the files are kept.
    try:
        return there(place / 'complete')
    except OSError:
        return True
def ctr(*args):
    return subprocess.run(['ctr', '-n', 'moby', *args], check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=60).stdout
def snapshots():
    # Each snapshot and the one it is made from. All in one answer, which fails as a whole: what is
    # not in it is not there.
    rows = [line.split() for line in ctr('snapshots', 'ls').splitlines()[1:]]
    return {row[0]: row[1] if len(row) == 3 else '' for row in rows}
def each(work, names):
    # The Host is stopped meanwhile, and most of the time goes into starting programs.
    with ThreadPoolExecutor(8) as pool:
        return list(pool.map(work, names))
def files(key):
    return Path(re.search(r'upperdir=([^,\s]+)', ctr('snapshots', 'mounts', '/mnt', key))[1])
def link(source, target):
    subprocess.run(['cp', '-al', str(source), str(target)], check=True, timeout=600)
@contextlib.contextmanager
def containerd():
    subprocess.run(['systemctl', 'start', 'containerd'], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
    try:
        for attempt in range(30):
            try:
                ctr('version')
                break
            except subprocess.CalledProcessError:
                time.sleep(1)
        else:
            raise SystemExit('containerd is not ready')
        yield
    finally:
        subprocess.run(['systemctl', 'stop', 'containerd'], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
""".replace("KEPT", KEPT)
)

# ``init`` is a committed snapshot below the container's own, which Docker makes for its mount
# points. Its name is the container's id with ``-init``.
_SET_ASIDE = (
    _COMMON
    + r"""
def keep(name):
    place = kept / name
    if whole(place):
        return
    if name not in known or name + '-init' not in known or not there(containers / name):
        # Made after the earlier copy, or lost before it: there is nothing to keep.
        return
    shutil.rmtree(place, ignore_errors=True)
    place.mkdir(mode=0o700)
    # A committed snapshot has no mounts of its own: it is the first one below the container's.
    mounted = ctr('snapshots', 'mounts', '/mnt', name)
    link(re.search(r'upperdir=([^,\s]+)', mounted)[1], place / 'own')
    link(re.search(r'lowerdir=([^:,\s]+)', mounted)[1], place / 'init')
    shutil.copytree(containers / name, place / 'container', symlinks=True)
    (place / 'parent').write_text(known[name + '-init'])
    (place / 'complete').write_text('')
kept.mkdir(mode=0o700, parents=True, exist_ok=True)
with containerd():
    known = snapshots()
    each(keep, params['containers'])
print(json.dumps({'set_aside': True}))
"""
)

# Docker's own record of a container has the labels. One that cannot be read is not named.
_LIST_ASIDE = (
    THERE
    + r"""
import contextlib, json
from pathlib import Path
kept = Path('/var/lib/containerd/KEPT')
found = {}
for place in sorted(kept.iterdir()) if there(kept) else []:
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
        record = json.loads((place / 'container' / 'config.v2.json').read_text())
        found[place.name] = str(record['Config']['Labels']['org.freeinference.chat-sandbox-id'])
print(json.dumps({'sandboxes': found}))
""".replace("KEPT", KEPT)
)

_PUT_BACK = (
    _COMMON
    + r"""
def field(number, value):
    return bytes([number << 3 | 2, len(value)]) + value
def hold(name):
    # ctr cannot add a snapshot to a lease, so this calls containerd's own gRPC method for it.
    resource = field(1, name.encode()) + field(2, b'snapshots/overlayfs')
    message = field(1, name.encode()) + field(2, resource)
    answer = subprocess.run(
        ['curl', '-sS', '--max-time', '60', '--http2-prior-knowledge', '--unix-socket', '/run/containerd/containerd.sock',
         '-H', 'content-type: application/grpc', '-H', 'te: trailers', '-H', 'containerd-namespace: moby',
         '--data-binary', '@-', '--dump-header', '-', '-o', '/dev/null',
         'http://localhost/containerd.services.leases.v1.Leases/AddResource'],
        input=bytes(1) + len(message).to_bytes(4, 'big') + message, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    if not re.search(rb'(?im)^grpc-status: 0\s*$', answer.stdout):
        raise OSError('the lease does not hold the files')
def fill(key, source):
    target = files(key)
    target.rmdir()
    link(source, target)
def put_back(place):
    name = place.name
    # The source may have lost only Docker's record. Its own files are the newer ones then.
    missing = name not in known
    try:
        if missing:
            ctr('snapshots', 'prepare', name + '-kept', (place / 'parent').read_text())
            fill(name + '-kept', place / 'init')
            ctr('snapshots', 'commit', name + '-init', name + '-kept')
            ctr('snapshots', 'prepare', name, name + '-init')
            fill(name, place / 'own')
            # Docker keeps a container's files with a lease of this name, and deletes the lease
            # with the container. ctr marks what it makes as kept for ever: that mark goes.
            ctr('leases', 'create', '--expires', '0s', '--id', name)
            hold(name)
            for key in (name, name + '-init'):
                ctr('snapshots', 'label', key, 'containerd.io/gc.root=')
        shutil.copytree(place / 'container', containers / name, symlinks=True)
    except (subprocess.SubprocessError, OSError, TypeError):
        # Docker finds a container by this directory. Without it the files only lie aside.
        shutil.rmtree(containers / name, ignore_errors=True)
        for undo in [('leases', 'rm', name), *(('snapshots', 'rm', name + end) for end in ('', '-init', '-kept'))] if missing else ():
            with contextlib.suppress(subprocess.SubprocessError):
                ctr(*undo)
        return False
    shutil.rmtree(place)
    return True
places = sorted(kept.iterdir()) if there(kept) else []
# The source has it after all, its sandbox was deleted since, or it is not whole.
dropped = [
    place for place in places
    if there(containers / place.name) or place.name in params['deleted'] or not whole(place)
]
each(shutil.rmtree, dropped)
# Any other one that is not asked for stays aside: its chat has a new container, or is being deleted.
places = [place for place in places if place not in dropped and place.name in params['containers']]
returned = []
if places:
    with containerd():
        known = snapshots()
        returned = each(put_back, places)
back = [place.name for place, done in zip(places, returned) if done]
aside = [place.name for place, done in zip(places, returned) if not done]
if there(kept) and not any(kept.iterdir()):
    kept.rmdir()
# What the source has not and no copy kept. Docker's classic store has no snapshots to keep: a node
# that uses it shows that in the records of its other containers.
gone = [name for name in params['containers'] if name not in aside and not there(containers / name)]
def driver(place):
    with contextlib.suppress(OSError, ValueError, AttributeError):
        return json.loads((place / 'config.v2.json').read_text()).get('Driver')
classic = bool(gone) and any(driver(place) == 'overlay2' for place in containers.iterdir())
print(json.dumps({'back': back, 'aside': aside, 'gone': gone, 'classic_store': classic}))
"""
)
