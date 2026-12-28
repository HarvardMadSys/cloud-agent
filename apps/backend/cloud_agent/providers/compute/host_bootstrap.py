"""Deploy the reviewed host recipe over SSH; do not reproduce its security checks.

The supported bootstrap OS is Ubuntu 22.04, 24.04 or 26.04 amd64 with passwordless
sudo and KVM. Docker/Compose and pinned Kata can be installed by the trusted
profile. Tunnel permissions and sandbox manager routing must already be provisioned on
the stable control-plane machine and supplied through the profile.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import re
import shlex
import tarfile
import time
from typing import TYPE_CHECKING, Any

from dotenv import dotenv_values

from cloud_agent.domain.compute import BOOTSTRAP_REASONS
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.ports.external.host_bootstrap import (
    ArchiveRoom,
    BootstrapResult,
    HostInventory,
    LeftArchives,
    PreflightResult,
    RecordedHostState,
    TransferResult,
)
from cloud_agent.providers.compute.compute_secrets import ComputeSecretError
from cloud_agent.providers.compute.keep_scripts import _LIST_ASIDE, _PUT_BACK, _SET_ASIDE
from cloud_agent.providers.compute.release_scripts import _INVENTORY, _QUIESCE, _SAME_DEPLOYMENT
from cloud_agent.providers.compute.sandbox_image import pin_sandbox_image
from cloud_agent.providers.compute.sandbox_provenance import ProvenanceRefused
from cloud_agent.providers.compute.ssh import known_hosts_line
from cloud_agent.providers.compute.stop_scripts import _STOP, _WIPE
from cloud_agent.providers.compute.transfer_scripts import (
    _ARCHIVE_ROOM,
    _AUTHORIZE_TRANSFER,
    _PUSH,
    _REVOKE_TRANSFER_TARGET,
    _TRANSFER_KEY,
)
from cloud_agent.tokens import SigningKeyMissing, sandbox_manager_token

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from pydantic import SecretStr

    from cloud_agent.ports.external.compute_provider import (
        NodeObservation,
        SecretResolver,
        SshConnection,
    )
    from cloud_agent.ports.external.host_bootstrap import (
        BootstrapIntent,
        DeploymentProfile,
        SshTransport,
    )


logger = get_logger(__name__)

# The two remote entrypoints use the same read-only daemon configuration guard.
# Never ask a daemon for this evidence: a socket request can start workloads.
_DAEMON_STORAGE_GUARD = (
    _SAME_DEPLOYMENT
    + r"""
import json, os, re, shlex, subprocess
from pathlib import Path
def storage_fstab_entries(base, text=None):
    try:
        fstab = Path('/etc/fstab')
        if fstab.is_symlink() or fstab.resolve() != fstab or there(fstab) and not fstab.is_file():
            return None
        if text is None:
            text = fstab.read_text() if there(fstab) else ''
        targets = {Path('/var/lib') / name: name for name in ('docker', 'containerd')}
        entries = set()
        for line in text.splitlines():
            fields = [re.sub(r'\\([0-7]{3})', lambda match: chr(int(match[1], 8)), field) for field in line.split('#', 1)[0].split()]
            if len(fields) < 2 or not fields[1].startswith('/'):
                continue
            target = Path('/' + os.path.normpath(fields[1]).lstrip('/'))
            name = targets.get(target)
            if name is None:
                continue
            if name in entries or not 4 <= len(fields) <= 6 or fields[2] != 'none' or any(value != '0' for value in fields[4:]):
                return None
            source = fields[0].rstrip('/')
            if source != os.path.normpath(source) or not source.startswith('/') or Path(source) != base / name:
                return None
            if fields[1].rstrip('/') != '/' + os.path.normpath(fields[1]).lstrip('/'):
                return None
            options = fields[3].split(',')
            if 'bind' not in options or len(set(options)) != len(options):
                return None
            for option in options:
                if option in ('bind', 'defaults', 'rw', 'nofail'):
                    continue
                key, separator, value = option.partition('=')
                if key != 'x-systemd.requires-mounts-for' or not separator or not value.startswith('/') or value.rstrip('/') != os.path.normpath(value) or Path(value.rstrip('/')) != base:
                    return None
            entries.add(name)
        return entries
    except (OSError, ValueError, UnicodeError):
        return None
def storage_mount_units_compatible():
    native = ('/etc/systemd/system', '/etc/systemd/system.control', '/etc/systemd/system.attached', '/run/systemd/system', '/run/systemd/system.control', '/run/systemd/system.attached', '/run/systemd/transient', '/usr/local/lib/systemd/system', '/usr/lib/systemd/system', '/lib/systemd/system')
    generated = ('/run/systemd/generator', '/run/systemd/generator.early', '/run/systemd/generator.late')
    try:
        for name in ('docker', 'containerd'):
            unit = 'var-lib-' + name + '.mount'
            # Inspect dormant files too: a later daemon-reload would otherwise
            # activate an operator override absent from current unit metadata.
            for directory in native:
                path = Path(directory) / unit
                if there(path) or path.is_symlink():
                    return False
            for directory in native + generated:
                path = Path(directory) / (unit + '.d')
                if path.is_symlink() or there(path) and (not path.is_dir() or any(path.iterdir())):
                    return False
            shown = subprocess.run(['systemctl', 'show', unit, '--property=LoadState', '--property=FragmentPath', '--property=DropInPaths'], capture_output=True, text=True)
            properties = dict(line.split('=', 1) for line in shown.stdout.splitlines() if '=' in line)
            fragment, dropins = properties.get('FragmentPath'), properties.get('DropInPaths')
            if fragment is None or dropins is None or dropins:
                return False
            if properties.get('LoadState') == 'not-found':
                if fragment:
                    return False
            elif shown.returncode or properties.get('LoadState') != 'loaded' or fragment and fragment not in tuple(directory + '/' + unit for directory in generated):
                return False
        return True
    except OSError:
        return False
def deployment_storage_owned(deployment):
    if not isinstance(deployment, dict) or not isinstance(deployment.get('identity'), dict):
        return False
    try:
        root = Path(deployment['root'])
        marker = root / '.compute-identity.json'
        return root.is_dir() and root.resolve() == root and not root.is_symlink() and marker.is_file() and not marker.is_symlink() and marker.resolve() == marker and deployment_identity_matches(json.loads(marker.read_text()), deployment['identity'])
    except (KeyError, TypeError, OSError, ValueError):
        return False
def store_mounted(target):
    return target.is_dir() and subprocess.run(['mountpoint', '-q', str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
def storage_layout_compatible(base):
    # Nothing else claims the daemon stores: no other fstab entry or mount
    # unit, no link or file in their place, no mount of another disk.
    try:
        if storage_fstab_entries(base) is None or not storage_mount_units_compatible():
            return False
        for name in ('docker', 'containerd'):
            source, target = base / name, Path('/var/lib') / name
            if any(path.is_symlink() or path.resolve() != path or there(path) and not path.is_dir() for path in (source, target)):
                return False
            if store_mounted(target) and (not source.is_dir() or not os.path.samefile(source, target)):
                return False
        return True
    except OSError:
        return False
def storage_data_releasable(base, owned):
    # A link in a store's place is the layout's conflict, never read as data.
    try:
        nonempty = any(there(path) and path.is_dir() and not path.is_symlink() and any(path.iterdir()) for name in ('docker', 'containerd') for path in (base / name, Path('/var/lib') / name))
        # A marker alone cannot authorize a newly substituted disk. Both daemon
        # stores must already be bound to this exact managed deployment.
        return not nonempty or owned and all(store_mounted(Path('/var/lib') / name) for name in ('docker', 'containerd'))
    except OSError:
        return False
def storage_state_compatible(base, owned):
    return storage_layout_compatible(base) and storage_data_releasable(base, owned)
def _default_path(value, expected):
    return isinstance(value, str) and value.rstrip('/') == expected
def _toml_key_path(value):
    keys = []
    remaining = value.strip()
    while remaining:
        match = re.match(r"(?:([A-Za-z0-9_-]+)|\"([^\"\\]*)\"|'([^']*)')", remaining)
        if not match:
            return None
        keys.append(next(part for part in match.groups() if part is not None))
        remaining = remaining[match.end():].strip()
        if not remaining:
            return tuple(keys)
        if not remaining.startswith('.'):
            return None
        remaining = remaining[1:].strip()
    return None
def _daemon_config_default(path, daemon, explicit=False):
    try:
        config = Path(path)
        if not there(config):
            return not explicit
        if not config.is_file():
            return False
        text = config.read_text()
        if daemon == 'dockerd':
            value = json.loads(text)
            if not isinstance(value, dict):
                return False
            if any(key in value and not _default_path(value[key], '/var/lib/docker') for key in ('data-root', 'graph')):
                return False
            return 'containerd' not in value or value['containerd'] in ('/run/containerd/containerd.sock', '/var/run/containerd/containerd.sock')
        # Ubuntu 22.04's Python has no tomllib. Inspect literal top-level and
        # grpc keys; imported/indirect config cannot attest the root or socket.
        section = ()
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith('['):
                header = re.fullmatch(r'(\[\[?)(.*?)(\]\]?)\s*(?:#.*)?', line)
                if not header or len(header[1]) != len(header[3]):
                    return False
                section = _toml_key_path(header[2])
                if section is None or section[0] == 'grpc' and (section != ('grpc',) or len(header[1]) != 1):
                    return False
                continue
            if section not in ((), ('grpc',)):
                continue
            match = re.fullmatch(r'(.*?)\s*=\s*(.*)', line)
            if not match:
                return False
            key, value = _toml_key_path(match[1]), match[2]
            if key is None:
                return False
            key = section + key
            if key == ('imports',) and value.split('#', 1)[0].strip() != '[]':
                return False
            if key == ('grpc',) or key[0] == 'root' and key != ('root',) or key[:2] == ('grpc', 'address') and len(key) != 2:
                return False
            if key in (('root',), ('grpc', 'address')):
                words = shlex.split(value, comments=True)
                if len(words) != 1 or '\\' in value:
                    return False
                if key == ('root',) and not _default_path(words[0], '/var/lib/containerd'):
                    return False
                if key == ('grpc', 'address') and words[0] not in ('/run/containerd/containerd.sock', '/var/run/containerd/containerd.sock'):
                    return False
        return True
    except (OSError, ValueError, UnicodeError):
        return False
def _daemon_argv_default(argv, daemon):
    if not argv or argv[0] not in ('/usr/bin/' + daemon, '/usr/sbin/' + daemon):
        return False
    if any(any(mark in arg for mark in ('$', '%', '\\', ';', '|', '&')) for arg in argv):
        return False
    expected = '/var/lib/docker' if daemon == 'dockerd' else '/var/lib/containerd'
    config = '/etc/docker/daemon.json' if daemon == 'dockerd' else '/etc/containerd/config.toml'
    roots = ('--data-root', '--graph', '-g') if daemon == 'dockerd' else ('--root', '-r')
    configs = ('--config-file',) if daemon == 'dockerd' else ('--config', '-c')
    addresses = ('--containerd',) if daemon == 'dockerd' else ('--address', '-a')
    explicit = False
    index = 1
    while index < len(argv):
        word = argv[index]
        option, separator, value = word.partition('=')
        if option in roots + configs + addresses:
            if not separator:
                index += 1
                if index >= len(argv):
                    return False
                value = argv[index]
        elif any(word.startswith(short) and len(word) > len(short) for short in roots + configs + addresses if short.startswith('-') and not short.startswith('--')):
            option, value = word[:2], word[2:].removeprefix('=')
        else:
            # Grouped short options can hide a legacy root flag (-Dg/path).
            # Accept only known standalone options outside the root/config set.
            short_options = ('-H', '-D', '-l', '-s', '-p') if daemon == 'dockerd' else ('-l',)
            if word.startswith('-') and not word.startswith('--') and word not in short_options:
                return False
            index += 1
            continue
        if option in roots and not _default_path(value, expected):
            return False
        if option in configs:
            if not value.startswith('/'):
                return False
            config, explicit = value, True
        if option in addresses and value not in ('/run/containerd/containerd.sock', '/var/run/containerd/containerd.sock'):
            return False
        index += 1
    return _daemon_config_default(config, daemon, explicit)
def daemon_storage_default(allow_missing):
    for daemon, service, config in (
        ('dockerd', 'docker', '/etc/docker/daemon.json'),
        ('containerd', 'containerd', '/etc/containerd/config.toml'),
    ):
        if not _daemon_config_default(config, daemon):
            return False
        try:
            shown = subprocess.run(['systemctl', 'show', service, '--property=LoadState', '--property=ExecStart', '--property=MainPID'], capture_output=True, text=True)
        except OSError:
            return False
        properties = dict(line.split('=', 1) for line in shown.stdout.splitlines() if '=' in line)
        if properties.get('LoadState') == 'not-found':
            if not allow_missing or properties.get('MainPID') != '0':
                return False
            continue
        if shown.returncode or properties.get('LoadState') != 'loaded':
            return False
        start = re.fullmatch(r'\{\s*path=([^;]+);\s*argv\[\]=(.*?);\s*[^{}]*\}', properties.get('ExecStart', ''))
        if not start or start[1].strip() not in ('/usr/bin/' + daemon, '/usr/sbin/' + daemon):
            return False
        try:
            if not _daemon_argv_default(shlex.split(start[2].strip()), daemon):
                return False
            pid = properties.get('MainPID', '')
            if not pid.isdigit():
                return False
            if int(pid):
                command = (Path('/proc') / pid / 'cmdline').read_bytes().rstrip(b'\0').split(b'\0')
                if not _daemon_argv_default([part.decode() for part in command], daemon):
                    return False
        except (OSError, ValueError, UnicodeError):
            return False
    return True
"""
)


_PREFLIGHT = r"""
import hashlib, json, os, platform, shutil, subprocess, sys
from pathlib import Path
params = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
osinfo = {}
for line in Path('/etc/os-release').read_text().splitlines():
    key, _, value = line.partition('=')
    osinfo[key] = value.strip('"')
def works(command):
    return subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
root = os.geteuid() == 0 or (shutil.which('sudo') and works(['sudo', '-n', 'true']))
checks = {
    'supported_os': osinfo.get('ID') == 'ubuntu' and osinfo.get('VERSION_ID') in ('22.04', '24.04', '26.04'),
    'architecture': platform.machine() == 'x86_64',
    'privileged_deploy': bool(root),
    'kvm': Path('/dev/kvm').exists(),
    'docker': bool(shutil.which('docker')),
    'compose': bool(shutil.which('docker')) and works(['sudo', '-n', 'docker', 'compose', 'version']),
}
STORAGE_CHECKS = ('data_mount_available', 'data_mount_conflict_free', 'daemon_storage_default', 'daemon_services_installed', 'daemon_mounts_compatible', 'daemon_data_releasable')
if params.get('data_mount'):
    # Root-owned daemon stores need privileged inspection. This helper only
    # reads paths and mount state; preflight never mounts or changes state.
    storage_script = 'STORAGE_CHECKS = ' + repr(STORAGE_CHECKS) + r'''
import json, os, subprocess, sys
from pathlib import Path
def storage_mounted(base):
    # A writable mount point, never a link, with no read-only daemon store.
    # An unprivileged user sees this exactly as root does.
    quiet = {'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}
    if base.is_symlink() or base.resolve() != base or not base.is_dir() or subprocess.run(['mountpoint', '-q', str(base)], **quiet).returncode or os.statvfs(base).f_flag & os.ST_RDONLY:
        return False
    for name in ('docker', 'containerd'):
        for path in (base / name, Path('/var/lib') / name):
            if path.is_dir() and os.statvfs(path).f_flag & os.ST_RDONLY:
                return False
    return True
def daemon_services_installed():
    for service in ('docker', 'containerd'):
        try:
            shown = subprocess.run(['systemctl', 'show', service, '--property=LoadState'], capture_output=True, text=True)
        except OSError:
            return False
        if shown.returncode or 'LoadState=not-found' in shown.stdout.splitlines():
            return False
    return True
def inspect_storage(data_mount, allow_missing=True, deployment=None):
    result = dict.fromkeys(STORAGE_CHECKS, False)
    try:
        base = Path(data_mount)
        if not storage_mounted(base):
            return result
        result['data_mount_available'] = True
        # Each part is read on its own, so one check names every conflict to fix.
        # Storage settings are read whether or not a daemon is installed; with
        # installation off, setup runs the services already there, so both
        # must exist. Together the two are the deploy script's
        # daemon_storage_default(allow_missing).
        result['daemon_storage_default'] = daemon_storage_default(True)
        result['daemon_services_installed'] = allow_missing or daemon_services_installed()
        result['daemon_mounts_compatible'] = storage_layout_compatible(base)
        result['daemon_data_releasable'] = storage_data_releasable(base, deployment_storage_owned(deployment))
        result['data_mount_conflict_free'] = all(result[key] for key in STORAGE_CHECKS[2:])
    except OSError:
        pass
    return result
'''
    if os.geteuid() == 0:
        storage = {}
        exec(storage_script, storage)
        checks.update(storage['inspect_storage'](params['data_mount'], params.get('install_prerequisites', True), params.get('deployment')))
    elif root:
        inspected = subprocess.run(
            ['sudo', '-n', 'python3', '-c', storage_script + "\nparams = json.loads(sys.argv[1]); print(json.dumps(inspect_storage(params['data_mount'], params.get('install_prerequisites', True), params.get('deployment'))))", json.dumps(params)],
            capture_output=True, text=True,
        )
        try:
            storage = json.loads(inspected.stdout) if inspected.returncode == 0 else {}
        except ValueError:
            storage = {}
        checks.update({key: storage.get(key) is True for key in STORAGE_CHECKS})
    else:
        # Without sudo the root-owned daemon stores stay unread, so there is no
        # conflict verdict. Whether the path is a mount needs no privilege: it
        # is reported now, so both things to fix are known from one check.
        storage = {}
        exec(storage_script, storage)
        try:
            mounted = storage['storage_mounted'](Path(params['data_mount']))
        except OSError:
            mounted = False
        checks.update({**dict.fromkeys(STORAGE_CHECKS, False), 'data_mount_available': mounted})
machine = Path('/etc/machine-id').read_text().strip().lower()
print(json.dumps({'machine_identity': hashlib.sha256(machine.encode()).hexdigest(),
    'operating_system': osinfo.get('ID', '') + ':' + osinfo.get('VERSION_ID', ''),
    'architecture': platform.machine(), 'checks': checks}))
""".replace(
    "def inspect_storage(data_mount, allow_missing=True, deployment=None):",
    _DAEMON_STORAGE_GUARD
    + "\ndef inspect_storage(data_mount, allow_missing=True, deployment=None):",
)

# Executed with sudo and a tar stream on stdin, never a secret command argument.
# Existing installations require our persisted identity marker. A retry uses
# the same owner and flock; it cannot overwrite or enroll a different Host.
# deployment_sha is the release stamp and may advance for that same owner. The
# marker records the new stamp only after the host recipe succeeds, so a failed
# rollout leaves the previous owner record in place.
_DEPLOY = (
    _DAEMON_STORAGE_GUARD
    + r"""
import errno, fcntl, io, json, os, subprocess, sys, tarfile, time, uuid
from pathlib import Path
params = json.loads(sys.argv[1])
root = Path(params['root'])
identity = params['identity']
# Every refusal is a reason code on stdout with exit status 0: the transport
# reports any other exit as an opaque failure and never returns stderr.
def advertises_generation():
    ready_file = root / '.shared-live-ready'
    try:
        if not ready_file.is_file() or ready_file.is_symlink():
            return False
        current = ready_file.read_text().strip()
    except OSError:
        return False
    return bool(current) and not current.startswith('pending:')
def blocked(step):
    body = {'ready': False, 'blocked_reasons': [step]}
    if step in ('host_deployment_failed', 'host_readiness_failed'):
        body['advertising'] = advertises_generation()
    print(json.dumps(body))
    raise SystemExit(0)
def failed(kind, error, trace):
    # Any write here can meet a full disk, and the same deployment works once there is room.
    if not isinstance(error, OSError) or error.errno not in (errno.ENOSPC, errno.EDQUOT):
        return sys.__excepthook__(kind, error, trace)
    print(json.dumps({'ready': False, 'blocked_reasons': ['host_disk_full'], 'advertising': advertises_generation()}), flush=True)
    os._exit(0)
sys.excepthook = failed
def finished():
    # Whether an earlier run of this deployment put this release into service.
    try:
        if (root / '.deployed-sha').read_text().strip() != params['sha'] or (root / '.shared-live-ready').read_text().strip() != params['sha']:
            return False
    except OSError:
        return False
    environment = dict(os.environ, AGENT_DEPLOYMENT_SHA=params['sha'])
    return subprocess.run(['bash', 'deploy/host/sandbox_host.sh', 'check'], cwd=root, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
owned_storage = deployment_storage_owned({'root': str(root), 'identity': identity})
def storage_available(base):
    try:
        if base.is_symlink() or base.resolve() != base or not base.is_dir() or subprocess.run(['mountpoint', '-q', str(base)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
            return False
        paths = [base] + [path for name in ('docker', 'containerd') for path in (base / name, Path('/var/lib') / name) if path.is_dir()]
        return not any(os.statvfs(path).f_flag & os.ST_RDONLY for path in paths)
    except OSError:
        return False
# Reject an unavailable or read-only disk before even changing the deployment
# checkout. The later check still guards changes between inspection and use.
if params.get('data_mount'):
    if not storage_available(Path(params['data_mount'])):
        blocked('data_mount_unavailable')
    if not daemon_storage_default(params['install']) or not storage_state_compatible(Path(params['data_mount']), owned_storage):
        blocked('data_mount_conflict')
root.parent.mkdir(parents=True, exist_ok=True)
if root.is_symlink() or root.resolve() != root:
    blocked('unsafe_deployment_path')
lock_path = root.parent / ('.' + root.name + '.compute-lock')
if lock_path.is_symlink():
    blocked('unsafe_deployment_path')
# A deployment whose connection was lost goes on here. One that still waits for the lock when a
# newer one arrives must not run after it: that one may put back an earlier release.
latest = root.parent / ('.' + root.name + '.compute-latest')
if latest.is_symlink():
    blocked('unsafe_deployment_path')
turn = uuid.uuid4().hex
latest.write_text(turn)
with open(lock_path, 'a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    if latest.read_text() != turn:
        blocked('deployment_superseded')
    marker = root / '.compute-identity.json'
    # Capture ownership before this invocation can create its own marker.
    owned_storage = deployment_storage_owned({'root': str(root), 'identity': identity})
    if params.get('data_mount') and not storage_state_compatible(Path(params['data_mount']), owned_storage):
        blocked('data_mount_conflict')
    advancing = False
    # A first deployment that was killed may leave this file and nothing else. It proves nothing.
    unwritten = root / '.compute-identity.json.new'
    if there(root) and any(path != unwritten for path in root.iterdir()):
        if not marker.is_file() or marker.is_symlink():
            blocked('deployment_identity_conflict')
        try:
            current_identity = json.loads(marker.read_text())
        except ValueError:
            blocked('deployment_identity_conflict')
        if not deployment_identity_matches(current_identity, identity):
            blocked('deployment_identity_conflict')
        advancing = current_identity.get('deployment_sha') != identity.get('deployment_sha')
        if params.get('resume') and not advancing and finished():
            print(json.dumps({'ready': True, 'blocked_reasons': []}))
            raise SystemExit(0)
    root.mkdir(mode=0o700, exist_ok=True)
    root.chmod(0o700)
    def commit_identity():
        # Whole or not at all: every later script refuses a node whose marker it cannot read.
        # Inside the root, which may be a disk of its own: a file moves whole only within one.
        unwritten.unlink(missing_ok=True)
        try:
            unwritten.write_text(json.dumps(identity))
            unwritten.chmod(0o600)
            os.replace(unwritten, marker)
        except OSError:
            # With no marker beside it, the release of this node would take it for a deployment.
            unwritten.unlink(missing_ok=True)
            raise
    # A release change keeps the previous stamp until the recipe succeeds.
    if not advancing:
        commit_identity()
    with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()), mode='r:gz') as archive:
        for member in archive.getmembers():
            parts = Path(member.name).parts
            if member.name.startswith('/') or '..' in parts or not (member.isfile() or member.isdir()):
                blocked('invalid_deployment_archive')
            target = root / member.name
            # Never traverse a link from an earlier, unexpected remote change.
            if target.resolve() != target or target.is_symlink():
                blocked('unsafe_deployment_path')
        archive.extractall(root, filter='data')
    environment = os.environ.copy()
    environment.update({'DEBIAN_FRONTEND': 'noninteractive', 'AGENT_DEPLOYMENT_SHA': params['sha'], 'DOCKER_HOST': 'unix:///var/run/docker.sock', 'DOCKER_CONTEXT': 'default'})
    for name in ('DOCKER_TLS', 'DOCKER_TLS_VERIFY', 'DOCKER_CERT_PATH'):
        environment.pop(name, None)
    quiet = {'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}
    def run(step, args):
        if subprocess.run(args, cwd=root, env=environment, **quiet).returncode:
            blocked(step)
    if params.get('data_mount'):
        # Keep Docker's and containerd's default paths, but on the provider's
        # large local disk: a Host's whole state is what moves between nodes.
        base = Path(params['data_mount'])
        if not storage_available(base):
            blocked('data_mount_unavailable')
        if not daemon_storage_default(params['install']) or not storage_state_compatible(base, owned_storage):
            blocked('data_mount_conflict')
        fstab = Path('/etc/fstab')
        stores = []
        for name in ('docker', 'containerd'):
            source, target = base / name, Path('/var/lib') / name
            if source.is_symlink() or source.resolve() != source or target.is_symlink() or target.resolve() != target:
                blocked('data_mount_conflict')
            if (there(source) and not source.is_dir()) or (there(target) and not target.is_dir()):
                blocked('data_mount_conflict')
            source.mkdir(mode=0o711, exist_ok=True)
            target.mkdir(mode=0o711, exist_ok=True)
            mounted = subprocess.run(['mountpoint', '-q', str(target)], **quiet).returncode == 0
            if mounted and not os.path.samefile(source, target):
                # An already mounted daemon must use this Host's selected disk.
                # Never accept or replace a different store on a retry.
                blocked('data_mount_conflict')
            if not mounted and any(target.iterdir()):
                # Neither store may be hidden or reclaimed from an unrelated
                # daemon's inventory. Retained files are never discarded here.
                blocked('data_mount_conflict')
            stores.append((name, source, target, mounted))
        unmounted = [target for _, _, target, mounted in stores if not mounted]
        active_daemons = [name for name in ('docker.socket', 'docker', 'containerd') if subprocess.run(['systemctl', 'is-active', '--quiet', name], **quiet).returncode == 0] if unmounted else []
        if unmounted and active_daemons:
            if subprocess.run(['systemctl', 'stop', *active_daemons], cwd=root, env=environment, **quiet).returncode:
                # systemctl may stop some requested units before returning an
                # error. Restore only the units that were active on entry.
                run('data_mount_failed', ['systemctl', 'start', *active_daemons])
                blocked('data_mount_failed')
        # Recheck after stopping: a daemon may have populated an initially
        # empty store while its disk was being inspected.
        if not storage_state_compatible(base, owned_storage):
            if active_daemons:
                run('data_mount_failed', ['systemctl', 'start', *active_daemons])
            blocked('data_mount_conflict')
        for name, source, target, mounted in stores:
            if not mounted:
                run('data_mount_failed', ['mount', '--bind', str(source), str(target)])
        # Re-read operator configuration after mounting and immediately before
        # persistence. Equivalent existing entries are reused without rewriting.
        current = fstab.read_text() if there(fstab) else ''
        existing = storage_fstab_entries(base, current)
        if existing is None or not storage_mount_units_compatible():
            if active_daemons:
                run('data_mount_failed', ['systemctl', 'start', *active_daemons])
            blocked('data_mount_conflict')
        missing = [f'{source} {target} none bind,nofail,x-systemd.requires-mounts-for={base} 0 0' for name, source, target, _ in stores if name not in existing]
        if missing:
            with fstab.open('a') as persisted:
                if current and not current.endswith('\n'):
                    persisted.write('\n')
                persisted.write('\n'.join(missing) + '\n')
        for name, _, target, _ in stores:
            # On reboot a missing disk must keep its daemon stopped rather
            # than silently opening an empty store under the bare target.
            dropin = Path('/etc/systemd/system') / (name + '.service.d')
            dropin.mkdir(parents=True, exist_ok=True)
            (dropin / 'cloud-agent-storage.conf').write_text(f'[Unit]\nRequiresMountsFor={base} {target}\n')
        run('data_mount_failed', ['systemctl', 'daemon-reload'])
    def still_latest():
        # A stop waits only so long for the lock, and nothing may start after it.
        if latest.read_text() != turn:
            blocked('deployment_superseded')
    if params['install']:
        # A new machine often updates itself when it first starts, and holds these locks meanwhile.
        # Installing waits for its lock by itself, reading the package lists does not.
        wait = ['-o', 'DPkg::Lock::Timeout=300']
        until = time.monotonic() + 300
        while True:
            read = subprocess.run(['apt-get', 'update'], cwd=root, env=dict(environment, LC_ALL='C'), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            if not read.returncode:
                break
            if 'Unable to lock' not in read.stderr or time.monotonic() > until:
                blocked('prerequisites_update_failed')
            time.sleep(5)
        still_latest()
        # Finish an installation that a restart cut short: until then every other one is refused.
        # What it cannot finish, the installation below reports.
        subprocess.run(['dpkg', '--configure', '-a'], cwd=root, env=environment, stdin=subprocess.DEVNULL, **quiet)
        run('prerequisites_install_failed', ['apt-get', 'install', *wait, '-y', 'docker.io', 'docker-compose-v2', 'docker-buildx', 'curl', 'ca-certificates', 'xz-utils', 'zstd', 'rsync', 'nftables', 'python3-yaml'])
        still_latest()
        run('docker_start_failed', ['systemctl', 'enable', '--now', 'docker'])
        # The bundled script validates its pinned download checksum and KVM.
        run('kata_install_failed', ['bash', 'deploy/host/setup_kata_runtime.sh'])
    if not params.get('activate', True):
        # Staged to take a Host over: the recipe is in place, nothing runs or enrolls.
        commit_identity()
        print(json.dumps({'ready': True, 'blocked_reasons': []}))
        raise SystemExit(0)
    still_latest()
    # What the last stop left behind is over once the Host starts again.
    (root.parent / ('.' + root.name + '.compute-unclean')).unlink(missing_ok=True)
    # A node that received another node's state starts with its daemons stopped.
    run('docker_start_failed', ['systemctl', 'start', 'containerd', 'docker'])
    if params.get('reenroll'):
        # The Host name was handed back to this node and enrolled elsewhere in
        # between: its persisted credential is revoked, so spend the new token.
        credential = Path('/var/lib/cloud-agent') / identity['host'] / 'credential'
        if credential.is_symlink():
            blocked('host_deployment_failed')
        credential.unlink(missing_ok=True)
    # This invokes the existing Kata, relay, sandbox manager, observer, network-guard
    # and retained-state checks, then writes the actual shared-ready marker.
    run('host_deployment_failed', ['bash', 'deploy/host/sandbox_host.sh', 'up'])
    run('host_readiness_failed', ['bash', 'deploy/host/sandbox_host.sh', 'check'])
    (root / '.deployed-sha').write_text(params['sha'] + '\n')
    # Leave the persisted host credential in place on retries. Remove the
    # spent bootstrap token from .env; it never leaves through command output.
    envfile = root / '.env'
    envfile.write_text('\n'.join(line for line in envfile.read_text().splitlines() if not line.startswith('AGENT_ENROLL_TOKEN=')) + '\n')
    commit_identity()
    print(json.dumps({'ready': True, 'blocked_reasons': []}))
"""
)

_READINESS = r"""
import json, os, subprocess, sys
from pathlib import Path
params = json.loads(sys.argv[1])
root = Path(params['root'])
marker = root / '.compute-identity.json'
ready = False
if marker.is_file() and not marker.is_symlink() and json.loads(marker.read_text()) == params['identity']:
    environment = os.environ.copy()
    environment['AGENT_DEPLOYMENT_SHA'] = params['sha']
    result = subprocess.run(['bash', 'deploy/host/sandbox_host.sh', 'check'], cwd=root, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ready = result.returncode == 0 and (root / '.shared-live-ready').read_text().strip() == params['sha']
print(json.dumps({'ready': ready, 'blocked_reasons': [] if ready else ['host_readiness_failed']}))
"""

_REQUIRED_ENV = {
    "AGENT_SANDBOX_IMAGE",
    "AGENT_MCP_TUNNEL_SSH_DESTINATION",
    "AGENT_MCP_TUNNEL_SSH_KEY",
    "AGENT_MCP_TUNNEL_SSH_KNOWN_HOSTS",
    "AGENT_CONTROL_PLANE_TUNNEL_SSH_DESTINATION",
    "AGENT_CONTROL_PLANE_TUNNEL_SSH_KEY",
    "AGENT_CONTROL_PLANE_TUNNEL_SSH_KNOWN_HOSTS",
    "AGENT_SANDBOX_MANAGER_REVERSE_BIND",
    "AGENT_SANDBOX_MANAGER_REVERSE_PORT",
    "AGENT_SANDBOX_MANAGER_ADVERTISE_URL",
    "AGENT_EGRESS_CHAT_NETWORK_POOL",
    "AGENT_EGRESS_DNS_SERVER",
}
# Unrelated service variables are not forwarded, even when a file holds them.
_ALLOWED_NON_AGENT_ENV = {
    "COMPOSE_PROJECT",
    "SIBLING_COMPOSE_PROJECTS",
    "SHARED_READY_TIMEOUT",
}
#: Each relay has its own key and known_hosts file.
_TUNNEL_PREFIXES = ("AGENT_MCP_TUNNEL", "AGENT_CONTROL_PLANE_TUNNEL")
#: The model relay's tunnel, which only a host that serves provided models needs.
_OPTIONAL_TUNNEL_PREFIXES = ("AGENT_MODEL_TUNNEL",)
_FORBIDDEN_ENV = {
    "AGENT_COMPUTE_SECRET_KEY",
    "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY",
    "AGENT_CONTROL_TOKEN_SECRET",
    "AGENT_SETTINGS_ENCRYPTION_KEY",
    "AGENT_LOCAL_SESSION_SECRET",
    "AGENT_SMTP_PASSWORD",
    "ALLOW_UNSAFE_CONTAINER_BACKEND",
}


_DOCKERIGNORE = b"\n.compute-secrets\n.compute-identity.json\n"


def _sandbox_manager_token(host: str) -> str:
    """The credential this host's sandbox manager checks its callers against."""
    try:
        return sandbox_manager_token(host=host)
    except SigningKeyMissing:
        raise ProviderError(
            "invalid_configuration",
            "The control plane has no host and worker signing key. Save it in Admin Settings.",
        ) from None


def _invalid_profile(message: str) -> ProviderError:
    return ProviderError("deployment_profile_invalid", message)


def _repack(source: bytes, assets: dict[str, bytes]) -> bytes:
    """Rebuild a verified release bundle with this deployment's private files.

    CPU-bound and synchronous: callers run it in a worker thread.
    """
    output = io.BytesIO()
    try:
        with (
            tarfile.open(fileobj=io.BytesIO(source), mode="r:*") as archive,
            tarfile.open(fileobj=output, mode="w:gz") as payload,
        ):
            found = set()
            for member in archive.getmembers():
                name = member.name.removeprefix("./")
                if not name or name == ".":
                    continue
                if (
                    name.startswith("/")
                    or ".." in name.split("/")
                    or not (member.isdir() or member.isfile())
                ):
                    raise _invalid_profile("Deployment bundle contains an unsafe path")
                if name in {".env", ".compute-identity.json"} or name.startswith(
                    (".compute-secrets/", ".git/")
                ):
                    raise _invalid_profile("Deployment bundle contains private deployment state")
                member.name = name
                found.add(name)
                content = archive.extractfile(member)
                if name == ".dockerignore":
                    ignored = (content.read() if content else b"") + _DOCKERIGNORE
                    member.size = len(ignored)
                    content = io.BytesIO(ignored)
                payload.addfile(member, content)
            required_files = {
                "deploy/host/sandbox_host.sh",
                "deploy/host/setup_kata_runtime.sh",
                "deploy/host/docker-compose.sandbox.yml",
                "pyproject.toml",
            }
            if not required_files <= found:
                raise _invalid_profile("Deployment bundle does not contain the host recipe")
            if ".dockerignore" not in found:
                assets = {**assets, ".dockerignore": b".env" + _DOCKERIGNORE}
            for name, data in assets.items():
                member = tarfile.TarInfo(name)
                member.size, member.mode = len(data), 0o600
                payload.addfile(member, io.BytesIO(data))
    except (tarfile.TarError, OSError):
        raise _invalid_profile("Trusted deployment bundle could not be read") from None
    return output.getvalue()


#: The part of a storage conflict each preflight check reads, and its reason.
#: The deploy script keeps the generic data_mount_conflict: after a passing
#: preflight it can only mean the machine changed while setup ran.
_STORAGE_CONFLICTS = (
    ("daemon_storage_default", "daemon_storage_customized"),
    # With installation off, a missing service is Docker not installed as
    # setup runs it: the "docker" reason, given once.
    ("daemon_services_installed", "docker"),
    ("daemon_mounts_compatible", "daemon_mount_conflict"),
    ("daemon_data_releasable", "daemon_data_present"),
)

#: Every failure code the remote scripts in this module print. A node runs them and can print
#: anything in their place, and a code travels verbatim into the operation record, the log and the
#: ops webhook, so only these are believed.
_REMOTE_REASONS = frozenset(
    {
        "data_mount_unavailable",
        "data_mount_conflict",
        "data_mount_failed",
        "prerequisites_update_failed",
        "prerequisites_install_failed",
        "docker_start_failed",
        "kata_install_failed",
        "host_deployment_failed",
        "host_readiness_failed",
        "deployment_identity_conflict",
        "deployment_identity_unreadable",
        "deployment_superseded",
        "host_disk_full",
        "unsafe_deployment_path",
        "invalid_deployment_archive",
        "host_stop_failed",
        "host_quiesce_failed",
        "transfer_failed",
        "host_inventory_unavailable",
        "host_state_unreadable",
        "retained_containers_present",
        "unmanaged_containers_present",
        "orphan_state_present",
    }
)


def _remote_reason(value: object) -> str | None:
    return value if isinstance(value, str) and value in _REMOTE_REASONS else None


def _remote_reasons(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(reason for reason in value if _remote_reason(reason) is not None)


def _check_host_environment(values: dict[str, str | None]) -> None:
    """Refuse a host environment outside the approved security boundary."""
    if (
        any(not name.startswith("AGENT_") and name not in _ALLOWED_NON_AGENT_ENV for name in values)
        or any(name in values for name in _FORBIDDEN_ENV)
        or values.get("AGENT_SANDBOX_BACKEND", "kata") != "kata"
    ):
        raise _invalid_profile("Deployment profile violates the approved host security boundary")
    if any(not values.get(name) for name in _REQUIRED_ENV):
        raise _invalid_profile(
            "Deployment profile is missing required relay, sandbox manager or network settings"
        )


def _check_single_line(values: dict[str, str | None]) -> None:
    """Refuse an environment value Compose's single quotes could not hold literally."""
    for key, environment_value in values.items():
        if (
            not re.fullmatch(r"[A-Z][A-Z0-9_]*", key)
            or environment_value is None
            or any(c in environment_value for c in ("\n", "\r", "'", "\x00"))
        ):
            raise _invalid_profile("Deployment environment must contain single-line values")


def _left_archives(answer: dict[str, Any]) -> LeftArchives:
    """Read what the source says it kept. Its text reaches alerts only as sandbox ids."""
    ids = [str(value) for value in answer.get("sandbox_ids") or ()]
    return LeftArchives(
        first=int(answer.get("first", 0)),
        first_bytes=int(answer.get("first_bytes", 0)),
        sandbox_ids=tuple(value for value in ids if re.fullmatch(r"asbx_[0-9a-f]{32}", value)),
        packed=int(answer.get("packed", 0)),
    )


class SshHostBootstrap:
    """Install and verify the existing host deployment recipe through SSH."""

    def __init__(
        self,
        *,
        transport: SshTransport,
        resolver: SecretResolver,
        sandbox_image: Callable[[str, str], Awaitable[str]] = pin_sandbox_image,
    ) -> None:
        self._transport = transport
        self._resolver = resolver
        self._sandbox_image = sandbox_image

    @staticmethod
    def _connection(node: NodeObservation) -> SshConnection:
        if node.connection is None:
            raise ProviderError(
                "ssh_configuration", "This node has no SSH connection configuration"
            )
        return node.connection

    async def _run(
        self,
        node: NodeObservation,
        script: str,
        params: dict[str, Any],
        *,
        sudo: bool = True,
        stdin: bytes | None = None,
        timeout: float = 30,
    ) -> dict[str, Any]:
        """Run one of our Python scripts on the node and read the JSON object it prints."""
        command = f"python3 -c {shlex.quote(script)} {shlex.quote(json.dumps(params))}"
        text = await self._transport.run(
            self._connection(node),
            "sudo -n " + command if sudo else command,
            stdin=stdin,
            timeout=timeout,
        )
        try:
            value = json.loads(text)
        except ValueError:
            value = None
        if not isinstance(value, dict):
            raise ProviderError("invalid_response", "Remote deployment returned an invalid result")
        return value

    async def preflight(
        self,
        node: NodeObservation,
        profile: DeploymentProfile,
        *,
        deployment: dict[str, Any] | None = None,
    ) -> PreflightResult:
        """Verify identity, prerequisites and selected storage without changing state.

        Only an existing allocation may attest ownership of retained storage.
        """
        data_mount = profile.sandbox_storage_path or profile.data_mount
        parameters: dict[str, Any] = {
            "data_mount": data_mount,
            "install_prerequisites": profile.install_prerequisites,
        }
        if deployment is not None:
            parameters["deployment"] = deployment
        result = await self._run(node, _PREFLIGHT, parameters, sudo=False)
        checks = result.get("checks", {})
        if not isinstance(checks, dict):
            # The machine is the party being checked: its answer is read, never trusted.
            raise ProviderError("invalid_response", "Remote deployment returned an invalid result")
        required = {"supported_os", "architecture", "privileged_deploy", "kvm"}
        if not profile.install_prerequisites:
            required.add("docker")
            # Compose is asked for through sudo: without sudo the answer says
            # nothing about Compose, and privileged_deploy already blocks.
            if checks.get("privileged_deploy") is True:
                required.add("compose")
        blocked = [name for name in sorted(required) if checks.get(name) is not True]
        if data_mount:
            if checks.get("data_mount_available") is not True:
                blocked.append("data_mount_unavailable")
            elif (
                checks.get("privileged_deploy") is True
                and checks.get("data_mount_conflict_free") is not True
            ):
                # Without sudo the daemon stores were never read: that is
                # privileged_deploy's reason, which already blocks, not a conflict.
                # An answer without its parts keeps the generic reason.
                conflicts = [
                    reason for check, reason in _STORAGE_CONFLICTS if checks.get(check) is False
                ] or ["data_mount_conflict"]
                blocked.extend(reason for reason in conflicts if reason not in blocked)
        if node.machine_identity and result.get("machine_identity") != node.machine_identity:
            blocked.append("machine_identity_changed")
        return PreflightResult(
            ready=not blocked,
            operating_system=str(result.get("operating_system", "")),
            architecture=str(result.get("architecture", "")),
            checks=checks,
            blocked_reasons=tuple(blocked),
        )

    @staticmethod
    def _params(
        profile: DeploymentProfile,
        intent: BootstrapIntent,
        *,
        install: bool | None = None,
        activate: bool = True,
        reenroll: bool = False,
    ) -> dict[str, Any]:
        identity = {
            "allocation_id": intent.allocation_id,
            "node_id": intent.node_id,
            "host": intent.host,
            "deployment_sha": profile.deployment_sha,
        }
        if intent.namespace:
            # Only a node that took a Host over records the namespace it
            # inherited, so markers written before rotation existed still match.
            identity["namespace"] = intent.namespace
        if profile.sandbox_storage_path is not None:
            identity["sandbox_storage_path"] = profile.sandbox_storage_path
        return {
            "root": profile.deploy_root,
            "sha": profile.deployment_sha,
            "install": profile.install_prerequisites if install is None else install,
            "activate": activate,
            "reenroll": reenroll,
            "data_mount": profile.sandbox_storage_path or profile.data_mount,
            "project": intent.project,
            "identity": identity,
        }

    async def _trusted_bundle(
        self, profile: DeploymentProfile, bundle: bytes | None = None
    ) -> bytes:
        """Read the stored profile's source bundle, or take the one given, and verify its digest."""
        if bundle is None:
            try:
                bundle = await self._resolver.bundle(profile.source_bundle)
            except ComputeSecretError:
                raise _invalid_profile("Trusted deployment bundle is unavailable") from None
        # Hashing and repacking up to 64 MiB takes seconds, so both run in a
        # thread: the API shares this event loop.
        if (await asyncio.to_thread(hashlib.sha256, bundle)).hexdigest() != profile.source_sha256:
            raise _invalid_profile("Trusted deployment bundle digest differs from its profile")
        return bundle

    async def _archive(
        self,
        profile: DeploymentProfile,
        intent: BootstrapIntent,
        enrollment_token: SecretStr | None,
        *,
        bundle: bytes | None = None,
    ) -> bytes:
        source = await self._trusted_bundle(profile, bundle)
        approved = "stored-profile:"
        if not profile.environment_ref.startswith(approved) or any(
            not ref.startswith(approved) for ref in profile.files.values()
        ):
            raise _invalid_profile("Deployment inputs must use dedicated deployment secrets")
        template = await self._resolver.resolve(profile.environment_ref)
        for key, value in {
            "host": intent.host,
            "node_id": intent.node_id,
            "allocation_id": intent.allocation_id,
            "deploy_root": profile.deploy_root,
            # Lets a template name the image published for exactly this
            # commit, e.g. `...cloud-agent-sandbox:sandbox-{deployment_sha}`,
            # which `_pinned_sandbox_image` turns into the digest it proves.
            "deployment_sha": profile.deployment_sha,
        }.items():
            template = template.replace("{" + key + "}", value)
        values = dict(dotenv_values(stream=io.StringIO(template), interpolate=False))
        _check_host_environment(values)
        if values.get("AGENT_SANDBOX_IMAGE_PULL") == "true":
            values["AGENT_SANDBOX_IMAGE"] = await self._pinned_sandbox_image(
                values.get("AGENT_SANDBOX_IMAGE") or "", profile.deployment_sha
            )
        values.update(
            {
                "COMPOSE_PROJECT": intent.project,
                "AGENT_RUNNER_HOST": intent.host,
                "AGENT_HOST_STATE_ROOT": "/var/lib/cloud-agent/" + intent.host,
                "AGENT_DEPLOYMENT_SHA": profile.deployment_sha,
                "AGENT_SANDBOX_BACKEND": "kata",
                # This host's own, whatever the template says: templates outlive releases.
                "AGENT_SANDBOX_MANAGER_TOKEN": _sandbox_manager_token(intent.host),
            }
        )
        if profile.sandbox_storage_path is not None:
            # Both daemon stores are bound from the selected disk to their
            # standard paths. Sandbox Manager and runner must attest that same daemon.
            values["AGENT_RETAINED_DOCKER_DATA_ROOT"] = "/var/lib/docker"
        # A persisted runner credential takes precedence in the existing host
        # recipe. A retry never deletes that file to spend another token.
        if enrollment_token is not None:
            values["AGENT_ENROLL_TOKEN"] = enrollment_token.get_secret_value()
        else:
            values.pop("AGENT_ENROLL_TOKEN", None)
        _check_single_line(values)
        # Compose's single quotes disable interpolation; shell metacharacters
        # and dollar signs remain literal, never code or an environment lookup.
        env = "".join(f"{key}='{value}'\n" for key, value in values.items()).encode()
        assets: dict[str, bytes] = {".env": env}
        for name, ref in profile.files.items():
            if not name.startswith(".compute-secrets/"):
                raise _invalid_profile("Deployed credential files must be inside .compute-secrets/")
            # OpenSSH refuses a private key without its final newline, which a
            # key pasted into a manual profile can lack.
            assets[name] = ((await self._resolver.resolve(ref)).rstrip() + "\n").encode()
        prefixes = _TUNNEL_PREFIXES + tuple(
            prefix
            for prefix in _OPTIONAL_TUNNEL_PREFIXES
            if values.get(f"{prefix}_SSH_DESTINATION")
        )
        for prefix in prefixes:
            for suffix in ("SSH_KEY", "SSH_KNOWN_HOSTS"):
                path = values.get(f"{prefix}_{suffix}") or ""
                relative = path.removeprefix(profile.deploy_root + "/")
                if relative not in assets or not relative.startswith(".compute-secrets/"):
                    raise _invalid_profile(
                        "Relay credentials must refer to this profile's dedicated deployed files"
                    )
        return await asyncio.to_thread(_repack, source, assets)

    async def _pinned_sandbox_image(self, reference: str, commit: str) -> str:
        """The digest a Host that pulls its sandbox image is given in place of ``reference``.

        Only one whose attestation proves the publish workflow built it from the
        commit being deployed; nothing falls back to the tag.
        """
        try:
            return await self._sandbox_image(reference, commit)
        except ProvenanceRefused as exc:
            raise ProviderError(
                "sandbox_image_unverified",
                f"The sandbox image was not deployed: {exc}",
                retryable=exc.retryable,
            ) from None

    async def deploy(
        self,
        node: NodeObservation,
        profile: DeploymentProfile,
        intent: BootstrapIntent,
        enrollment_token: SecretStr | None,
        *,
        prerequisites: bool | None = None,
        reenroll: bool = False,
        resume: bool = False,
        bundle: bytes | None = None,
    ) -> BootstrapResult:
        """Install the trusted host recipe while retaining its existing safety gates.

        ``prerequisites=False`` skips package and Kata installation on a node staged
        earlier. ``reenroll`` discards the node's persisted Host credential so the
        token enrolls it again. ``resume`` follows a deployment of the same release whose
        answer was lost: if that one put the release into service, nothing is started
        again. ``bundle`` replaces the profile's stored bundle and
        must match the profile's digest.
        """
        if reenroll and enrollment_token is None:
            raise ProviderError("invalid_configuration", "Re-enrollment needs a fresh token")
        params = self._params(
            profile, intent, install=prerequisites, activate=True, reenroll=reenroll
        )
        return await self._deploy(
            node,
            profile,
            {**params, "resume": True} if resume else params,
            intent,
            enrollment_token,
            bundle=bundle,
        )

    async def stage(
        self, node: NodeObservation, profile: DeploymentProfile, intent: BootstrapIntent
    ) -> BootstrapResult:
        """Install prerequisites and the recipe without starting or enrolling a Host."""
        return await self._deploy(
            node, profile, self._params(profile, intent, activate=False), intent, None
        )

    async def _deploy(
        self,
        node: NodeObservation,
        profile: DeploymentProfile,
        params: dict[str, Any],
        intent: BootstrapIntent,
        enrollment_token: SecretStr | None,
        *,
        bundle: bytes | None = None,
    ) -> BootstrapResult:
        preflight = await self.preflight(
            node, profile, deployment={"root": params["root"], "identity": params["identity"]}
        )
        if not preflight.ready:
            return BootstrapResult(
                ready=False,
                host=intent.host,
                deployment_sha=profile.deployment_sha,
                blocked_reasons=preflight.blocked_reasons,
            )
        archive = await self._archive(profile, intent, enrollment_token, bundle=bundle)
        result = await self._run(
            node, _DEPLOY, params, stdin=archive, timeout=profile.deploy_seconds
        )
        advertising = result.get("advertising")
        return BootstrapResult(
            ready=result.get("ready") is True,
            host=intent.host,
            deployment_sha=profile.deployment_sha,
            blocked_reasons=_remote_reasons(result.get("blocked_reasons")),
            advertising=advertising if isinstance(advertising, bool) else None,
        )

    async def readiness(
        self, node: NodeObservation, profile: DeploymentProfile, intent: BootstrapIntent
    ) -> BootstrapResult:
        """Recheck deployment identity and the full host and sandbox manager readiness gates."""
        result = await self._run(
            node, _READINESS, self._params(profile, intent), timeout=profile.timeout_seconds
        )
        return BootstrapResult(
            ready=result.get("ready") is True,
            host=intent.host,
            deployment_sha=profile.deployment_sha,
            blocked_reasons=_remote_reasons(result.get("blocked_reasons")),
        )

    async def inventory(
        self,
        node: NodeObservation,
        profile: DeploymentProfile,
        intent: BootstrapIntent,
        recorded: RecordedHostState | None = None,
    ) -> HostInventory:
        """Read complete Docker and retained state without deleting or adopting it."""
        # The records grow with the Host's history; the command line must not.
        records = (recorded or RecordedHostState()).model_dump_json().encode()
        result = await self._run(
            node, _INVENTORY, self._params(profile, intent), stdin=records, timeout=60
        )
        path = result.get("unreadable")
        return HostInventory.model_validate(
            {
                **result,
                "blocked_reasons": _remote_reasons(result.get("blocked_reasons")),
                "unreadable": path
                if isinstance(path, str) and re.fullmatch(r"/[A-Za-z0-9_./:-]{1,300}", path)
                else "",
            }
        )

    async def quiesce(
        self, node: NodeObservation, profile: DeploymentProfile, intent: BootstrapIntent
    ) -> int:
        """Stop a releasing node's runner and remove the self-test sandboxes it left."""
        result = await self._run(
            node, _QUIESCE, self._params(profile, intent), timeout=_QUIESCE_TIMEOUT_SECONDS
        )
        removed = result.get("probes_removed")
        if result.get("quiesced") is not True or not isinstance(removed, int):
            reason = _remote_reason(result.get("reason"))
            retryable = reason in {None, "host_quiesce_failed"}
            if reason is not None and not retryable and reason in BOOTSTRAP_REASONS:
                # The node was not touched: say what is wrong with it instead.
                raise ProviderError(reason, BOOTSTRAP_REASONS[reason])
            raise ProviderError(
                reason or "host_quiesce_failed",
                "The runner on this server's node could not be stopped."
                + (
                    " The release tries again by itself. If Docker is stopped on the node, as "
                    "after a move to a replacement, start it there."
                    if retryable
                    else ""
                ),
                retryable=retryable,
            )
        return removed

    async def stop(
        self, node: NodeObservation, profile: DeploymentProfile, intent: BootstrapIntent
    ) -> None:
        """Stop the Host stack, its sandboxes and the container daemons, keeping all state."""
        params = {
            **self._params(profile, intent),
            "sandbox_manager_drain_seconds": _SANDBOX_MANAGER_DRAIN_SECONDS,
            "lock_wait_seconds": _STOP_LOCK_WAIT_SECONDS,
        }
        result = await self._run(node, _STOP, params, timeout=_STOP_TIMEOUT_SECONDS)
        if result.get("stopped") is not True:
            reason = _remote_reason(result.get("reason"))
            raise ProviderError(
                reason or "host_stop_failed",
                "The Host could not be stopped",
                retryable=reason == "host_stop_failed",
            )
        if result.get("clean") is False:
            # Its sandboxes may have ended with Docker, not through the sandbox manager.
            logger.warning(
                "compute_host_stop_not_clean",
                extra={"host": intent.host, "allocation_id": intent.allocation_id},
            )

    async def containers_aside(self, node: NodeObservation) -> dict[str, str]:
        """The sandbox of each container whose files a move set aside on the node."""
        found = (await self._run(node, _LIST_ASIDE, {})).get("sandboxes")
        if not isinstance(found, dict):
            raise ProviderError("invalid_response", "The target did not list what lies aside")
        return {str(name): str(sandbox) for name, sandbox in found.items()}

    async def transfer(
        self,
        source: NodeObservation,
        target: NodeObservation,
        target_profile: DeploymentProfile,
        target_intent: BootstrapIntent,
        *,
        final: bool,
        first: bool = False,
        room: int | None = None,
        keep: tuple[str, ...] = (),
        deleted: tuple[str, ...] = (),
    ) -> TransferResult:
        """Copy Docker's and containerd's state, and at last the checkpoint records, to the target.

        The source pushes over its own SSH session with a key made for this transfer
        only, checking the target against the host key this control plane pinned.
        ``first`` empties the staged target's fresh daemons before the copy;
        ``final`` runs on a stopped source and deletes what it no longer has. ``room`` limits, in
        bytes, the archives it takes beside the files that last; by default it takes all. A
        container of ``keep`` that the source lost stays on the target if an earlier copy brought it.
        One of ``deleted`` that lies aside there (``containers_aside``) goes.
        """
        source_connection, target_connection = self._connection(source), self._connection(target)
        if target_connection.host_key:
            target_known = known_hosts_line(
                target_connection.address, target_connection.port, target_connection.host_key
            )
        elif target_connection.known_hosts_ref:
            target_known = await self._resolver.resolve(target_connection.known_hosts_ref)
        else:
            raise ProviderError("ssh_configuration", "The target host key is not verified")
        public_key = (
            await self._transport.run(
                source_connection, "sudo -n sh -c " + shlex.quote(_TRANSFER_KEY)
            )
        ).strip()
        if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]+={0,2} ca-transfer", public_key):
            raise ProviderError("invalid_response", "The source returned an invalid transfer key")
        target_params = self._params(target_profile, target_intent)
        authorize = {
            "key": public_key,
            "source": source_connection.address,
            "first": first,
            "root": target_params["root"],
            "identity": target_params["identity"],
        }
        authorized = await self._run(
            target, _AUTHORIZE_TRANSFER, authorize, sudo=False, timeout=900
        )
        if authorized.get("authorized") is not True:
            raise ProviderError(
                _remote_reason(authorized.get("reason")) or "transfer_failed",
                "The target node cannot receive the Host's state",
            )
        kept: dict[str, Any] = {}
        if keep:
            kept = await self._run(target, _SET_ASIDE, {"containers": keep}, timeout=900)
            if kept.get("set_aside") is not True:
                raise ProviderError("transfer_failed", "The target could not keep its containers")
        push = {
            "address": target_connection.address,
            "port": target_connection.port,
            "user": target_connection.username,
            "final": final,
            "room": room,
            "streams": _TRANSFER_STREAMS,
            "host": target_intent.host,
        }
        started = time.monotonic()
        result = await self._run(
            source,
            _PUSH,
            push,
            stdin=target_known.encode(),
            timeout=_TRANSFER_TIMEOUT_SECONDS,
        )
        if result.get("copied") is not True:
            raise ProviderError(
                "transfer_failed", "Copying the Host's state did not finish", retryable=True
            )
        if final:
            kept = await self._run(
                target, _PUT_BACK, {"containers": keep, "deleted": deleted}, timeout=900
            )
        return TransferResult(
            bytes_transferred=int(result.get("bytes", 0)),
            seconds=round(time.monotonic() - started, 1),
            streams=int(result.get("streams", 1)),
            left=_left_archives(result.get("left") or {}),
            put_back=tuple(name for name in keep if name in (kept.get("back") or ())),
            aside=tuple(name for name in keep if name in (kept.get("aside") or ())),
            gone=tuple(name for name in keep if name in (kept.get("gone") or ())),
            classic_store=kept.get("classic_store") is True,
        )

    async def archive_room(
        self, source: NodeObservation, target: NodeObservation, *, host: str
    ) -> ArchiveRoom:
        """What the final copy writes to the target's system disk, and what is free there."""
        there = await self._run(source, _ARCHIVE_ROOM, {"host": host}, timeout=60)
        here = await self._run(target, _ARCHIVE_ROOM, {"host": host}, timeout=60)
        return ArchiveRoom(
            needed_bytes=int(there["needed"]),
            lasting_bytes=int(there["lasting"]),
            free_bytes=int(here["free"]),
        )

    async def revoke_transfer(
        self, source: NodeObservation | None, target: NodeObservation | None
    ) -> None:
        """Remove the one-off transfer key from both machines; None for one that was released."""
        if target is not None:
            await self._transport.run(self._connection(target), _REVOKE_TRANSFER_TARGET)
        if source is not None:
            await self._transport.run(
                self._connection(source), "sudo -n rm -rf /var/lib/cloud-agent-transfer"
            )

    async def wipe(
        self, node: NodeObservation, profile: DeploymentProfile, intent: BootstrapIntent
    ) -> None:
        """Delete a node's container state after its successor took the Host over."""
        result = await self._run(node, _WIPE, self._params(profile, intent), timeout=1800)
        if result.get("wiped") is not True:
            reason = _remote_reason(result.get("reason"))
            raise ProviderError(
                reason or "wipe_failed",
                "The node's container state could not be removed",
                retryable=reason is None,
            )


# Parallel rsync processes for one copy. A single SSH stream between CloudLab
# sites carries about 30 MB/s; four reached 128 MB/s in the 2026-10-10 drill.
_TRANSFER_STREAMS = 6
_TRANSFER_TIMEOUT_SECONDS = 4 * 3600

# The sandbox manager's drain must end early enough inside the stop's SSH deadline to
# leave time for the lock, the runner, the remaining containers and the daemons.
_STOP_TIMEOUT_SECONDS = 1020
#: How long a stop waits for a deployment whose connection was lost.
_STOP_LOCK_WAIT_SECONDS = 120
#: The runner's own 60 second stop grace, with room for Docker around it.
_QUIESCE_TIMEOUT_SECONDS = 180
_SANDBOX_MANAGER_DRAIN_SECONDS = 600
