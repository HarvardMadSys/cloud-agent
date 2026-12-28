"""The scripts that carry a container over the last copy of a move when the old server lost it.

The last copy makes the target's Docker and containerd state that of the source, their databases
included, and deletes the rest. A container that an earlier copy brought and the source has lost
since would go with it. So the target first sets its files aside (``_SET_ASIDE``), and afterwards
enters it into the new state again, under its own id (``_PUT_BACK``). Docker then lists it like any
other stopped container.

Every copy after the first replaces the databases, so a container is set aside before each of them.

Both run as root on the target while its Docker is stopped. ``ctr``, which comes with containerd,
reads and writes containerd's records of the container's files. Those files are hard links, so
neither step copies them, and a step that was cut short can run again.
"""

from __future__ import annotations

#: Below containerd's directory, so that a hard link reaches it. The last copy leaves it alone.
KEPT = "cloud-agent-kept"

_COMMON = r"""
import contextlib, json, re, shutil, subprocess, sys, time
from pathlib import Path
params = json.loads(sys.argv[1])
containers = Path('/var/lib/docker/containers')
kept = Path('/var/lib/containerd/KEPT')
def ctr(*args):
    return subprocess.run(['ctr', '-n', 'moby', *args], check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=60).stdout
def info(key):
    try:
        return json.loads(ctr('snapshots', 'info', key))
    except subprocess.CalledProcessError:
        return None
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
        yield
    finally:
        subprocess.run(['systemctl', 'stop', 'containerd'], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
""".replace("KEPT", KEPT)

# ``init`` is a committed snapshot below the container's own, which Docker makes for its mount
# points. Its name is the container's id with ``-init``.
_SET_ASIDE = (
    _COMMON
    + r"""
with containerd():
    for name in params['containers']:
        place = kept / name
        if (place / 'complete').exists():
            continue
        own, init = info(name), info(name + '-init')
        if own is None or init is None or not (containers / name).is_dir():
            # Made after the earlier copy, or lost before it: there is nothing to keep.
            continue
        shutil.rmtree(place, ignore_errors=True)
        place.mkdir(mode=0o700, parents=True)
        link(files(name), place / 'own')
        # A committed snapshot has no mounts of its own: it is the first one below the container's.
        below = re.search(r'lowerdir=([^:,\s]+)', ctr('snapshots', 'mounts', '/mnt', name))[1]
        link(below, place / 'init')
        shutil.copytree(containers / name, place / 'container', symlinks=True)
        (place / 'parent').write_text(init['Parent'])
        (place / 'complete').write_text('')
print(json.dumps({'set_aside': True}))
"""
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
back, aside = [], []
places = sorted(kept.iterdir()) if kept.exists() else []
for place in list(places):
    # The source has it after all, or its chat was deleted since.
    if (containers / place.name).exists() or place.name not in params['containers'] or not (place / 'complete').exists():
        shutil.rmtree(place)
        places.remove(place)
with containerd() if places else contextlib.nullcontext():
    for place in places:
        name = place.name
        # The source may have lost only Docker's record. Its own files are the newer ones then.
        missing = info(name) is None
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
            aside.append(name)
            continue
        shutil.rmtree(place)
        back.append(name)
if kept.exists() and not any(kept.iterdir()):
    kept.rmdir()
print(json.dumps({'back': back, 'aside': aside}))
"""
)
