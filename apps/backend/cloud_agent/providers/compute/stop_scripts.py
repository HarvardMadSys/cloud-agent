"""The two scripts that end a Host on its node in a move: stop it, and remove what it left.

Both run as root through :class:`~cloud_agent.providers.compute.host_bootstrap.SshHostBootstrap`,
which owns the SSH command line and the answers. ``_STOP`` keeps all state and takes turns with the
deployments of the same root, by the lock and the turn file of ``_DEPLOY``.
"""

from __future__ import annotations

from cloud_agent.providers.compute.keep_scripts import THERE

# Why the node does not hold exactly this deployment, or None. A file that cannot be read proves no
# owner, so nothing is stopped or deleted then either.
_EXACT_DEPLOYMENT = (
    THERE
    + r"""
def refused_deployment(marker, identity):
    try:
        if not there(marker) or marker.is_symlink() or not marker.is_file():
            return 'deployment_identity_conflict'
        stored = json.loads(marker.read_text())
    except (OSError, ValueError):
        return 'deployment_identity_unreadable'
    return None if stored == identity else 'deployment_identity_conflict'
"""
)

_STOP = (
    _EXACT_DEPLOYMENT
    + r"""
import fcntl, json, subprocess, sys, time, uuid
from pathlib import Path
params = json.loads(sys.argv[1])
root = Path(params['root'])
marker = root / '.compute-identity.json'
def refuse(reason):
    print(json.dumps({'stopped': False, 'reason': reason}))
    raise SystemExit(0)
refused = refused_deployment(marker, params['identity'])
if refused:
    refuse(refused)
lock_path = root.parent / ('.' + root.name + '.compute-lock')
latest = root.parent / ('.' + root.name + '.compute-latest')
if lock_path.is_symlink() or latest.is_symlink():
    refuse('unsafe_deployment_path')
quiet = {'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}
def current():
    try:
        return latest.read_text()
    except OSError:
        return ''
turn = uuid.uuid4().hex
try:
    latest.write_text(turn)
except OSError:
    # A full disk must not keep a Host on its node. Whoever comes next and can write still
    # takes the turn from this one.
    turn = current()
def go_on():
    # This stop goes on when its connection is lost. A deployment that came since starts the
    # Host again, and waits for the lock: nothing it starts may be stopped here.
    if current() != turn:
        refuse('deployment_superseded')
# Written when the end is not clean, and removed by the next deployment that starts the Host. A
# stop that is repeated finds Docker stopped, and could not tell by itself.
unclean = root.parent / ('.' + root.name + '.compute-unclean')
def not_clean():
    try:
        unclean.touch()
    except OSError:
        pass
    answer['clean'] = False
def ended_clean():
    # A mark that cannot be read may be there.
    try:
        return not there(unclean)
    except OSError:
        return False
answer = {} if ended_clean() else {'clean': False}
def once(*args):
    return subprocess.run(['docker', *args], capture_output=True, text=True)
refused_stops = set()
def docker(*args):
    # Docker may refuse once. A daemon that keeps refusing is stopped below all the same:
    # the chats on it have to leave this node. The answer then says that the end was not clean.
    for wait in (2, 5, None):
        began = time.monotonic()
        result = once(*args)
        if result.returncode == 0:
            return result.stdout.split()
        # A stop that used its grace period is not repeated: there is no time for a second one.
        if time.monotonic() - began > 10:
            break
        if wait is None:
            refused_stops.update(args if args[0] == 'stop' else ())
            break
        time.sleep(wait)
        go_on()
    # A container that ended by itself makes a stop fail as well.
    left = once('ps', '-q') if args[0] == 'stop' else result
    if left.returncode or set(left.stdout.split()) & set(args):
        not_clean()
    return []
def running(*filters):
    return docker('ps', '-q', *filters)
def compose(name):
    return ('--filter', 'label=com.docker.compose.project=' + params['project'],
            '--filter', 'label=com.docker.compose.service=' + name)
def service(name):
    return running(*compose(name))
with open(lock_path, 'a') as lock:
    # The kernel frees the lock when this process ends, however it ends. Whoever holds it now is a
    # deployment or a stop whose connection was lost. Neither starts the Host after this turn
    # began, except a deployment that is already at it: that one fails once Docker is stopped.
    until = time.monotonic() + params['lock_wait_seconds']
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() >= until:
                break
        go_on()
        time.sleep(1)
    go_on()
    if subprocess.run(['systemctl', 'is-active', '--quiet', 'docker'], **quiet).returncode == 0:
        # The runner first: nothing may claim or resume while the state is moving.
        runner = service('runner')
        if runner:
            docker('stop', '-t', '60', *runner)
        go_on()
        # Then the sandbox manager, alone: its shutdown stops each running sandbox cleanly.
        # While lifecycle archives are enabled, the next node's sandbox manager quarantines
        # a sandbox that Docker stopped behind the sandbox manager's back.
        sandbox_manager = service('sandbox-manager')
        if sandbox_manager:
            docker('stop', '-t', str(params['sandbox_manager_drain_seconds']), *sandbox_manager)
        go_on()
        # `docker stop` succeeds as well when it had to kill the container at the end. Also asked
        # when an earlier stop ended it, or when it had failed by itself.
        ended = docker('ps', '-a', '-q', *compose('sandbox-manager'))
        if ended:
            asked = once('inspect', '--format', '{{.State.ExitCode}} {{.State.OOMKilled}}', *ended)
            if asked.returncode or any(state.startswith('137 ') or state.endswith(' true') for state in asked.stdout.splitlines()):
                not_clean()
        # Explicitly stopped containers stay stopped when a daemon starts again,
        # including on the node that receives this state. The CLI stops them in
        # parallel, each with its own configured grace period. The two above had theirs: a second
        # one could outlast the connection.
        others = [name for name in running() if name not in runner + sandbox_manager]
        if others:
            docker('stop', *others)
        go_on()
        # Containers whose stop Docker refused end with it below, but would start again with it,
        # because it never took them for stopped. One that used its grace period was taken so.
        left = [name for name in running() if name in refused_stops]
        if left:
            not_clean()
            once('stop', '-t', '5', *left)
        go_on()
    subprocess.run(['systemctl', 'stop', 'docker.socket', 'docker', 'containerd'], **quiet)
    active = any(subprocess.run(['systemctl', 'is-active', '--quiet', unit], **quiet).returncode == 0
                 for unit in ('docker', 'containerd'))
    # Match the process name, not the command line: this script's own text
    # names the shim too. Kata and runc shims share the truncated name.
    shims = subprocess.run(['pgrep', '-x', 'containerd-shim'], **quiet).returncode == 0
    go_on()
    if active or shims:
        refuse('host_stop_failed')
    print(json.dumps({'stopped': True, 'reason': None, **answer}))
"""
)

_WIPE = (
    _EXACT_DEPLOYMENT
    + r"""
import json, shutil, subprocess, sys
from pathlib import Path
params = json.loads(sys.argv[1])
marker = Path(params['root']) / '.compute-identity.json'
refused = refused_deployment(marker, params['identity'])
if refused:
    print(json.dumps({'wiped': False, 'reason': refused}))
    raise SystemExit(0)
quiet = {'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}
subprocess.run(['systemctl', 'stop', 'docker.socket', 'docker', 'containerd'], **quiet)
removed = all(
    subprocess.run(['find', path, '-xdev', '-mindepth', '1', '-delete'], **quiet).returncode == 0
    for path in ('/var/lib/docker', '/var/lib/containerd')
    if there(Path(path))
)
state = Path('/var/lib/cloud-agent') / params['identity']['host']
if there(state) and not state.is_symlink():
    shutil.rmtree(state)
# Release reads an empty, running daemon as proof that nothing is retained.
started = subprocess.run(['systemctl', 'start', 'containerd', 'docker'], **quiet).returncode == 0
print(json.dumps({'wiped': removed and started}))
"""
)
