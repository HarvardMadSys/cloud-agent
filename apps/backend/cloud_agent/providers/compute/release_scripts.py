"""The two scripts a node runs before its resources are released.

Both run as root through :class:`~cloud_agent.providers.compute.host_bootstrap.SshHostBootstrap`,
which owns the SSH command line and the answers. ``_QUIESCE`` stops the
releasing node's runner and removes the self-test sandboxes and runtime
download work it left; ``_INVENTORY`` then reads everything Docker and the
Host's state still hold.
Real Docker runs both in ``tests/external/test_host_release_real_docker.py``.
"""

from __future__ import annotations

from cloud_agent.providers.compute.keep_scripts import KEPT, THERE

# Whether a node's identity file names a deployment, whatever its release. An update
# commits its release to the file before the control plane has seen the Host serve it, so
# a release that asked for the recorded one could never give back a node whose update did
# not finish. ``_STOP``, ``_WIPE`` and the check of a transfer's target ask for the exact
# file. A deployment that was cut off before it put its file in place left it as ``.new``, and
# nothing else.
_SAME_DEPLOYMENT = (
    THERE
    + r"""
def deployment_identity_matches(stored, identity):
    # The release stamp may advance for this same owner. Every other field,
    # including an optional namespace or storage path, still has to match.
    if not isinstance(stored, dict) or not isinstance(identity, dict) or not stored or not identity:
        return False
    def owner(value):
        return {key: value[key] for key in value if key != 'deployment_sha'}
    return owner(stored) == owner(identity)
def another_deployment(root, identity):
    # Why this node is not this deployment's, or None. A file that cannot be read proves no
    # owner. It has a reason of its own, because repeating the command does not help.
    marker = root / '.compute-identity.json'
    try:
        if not there(root) or all(path.name == marker.name + '.new' for path in root.iterdir()):
            return None
        if not there(marker) or marker.is_symlink() or not marker.is_file():
            return 'deployment_identity_conflict'
        stored = json.loads(marker.read_text())
    except (OSError, ValueError):
        return 'deployment_identity_unreadable'
    return None if deployment_identity_matches(stored, identity) else 'deployment_identity_conflict'
"""
)

# A runner that stops when its credential is refused would, under its restart
# policy, start again and qualify the machine on a fresh self-test sandbox each
# time; the inventory would count one that is running. `docker stop` marks the
# runner stopped on purpose, so nothing starts it again short of a redeploy.
# The sandbox manager keeps running: the release still removes through it.
# A self-test sandbox carries its own label in this deployment's namespace and
# runs no one's chat; one its runner was stopped in the middle of is removed.
# So is the install and check work of a runtime download the runner was
# stopped in (``RuntimeDownloads``, which only the runner runs), as that runner
# would remove it on its next start: Docker finds it by this deployment's work
# label, which nothing else carries (a kept version's image empties it).
# `probes_removed` stays the count of self-tests only.
_QUIESCE = (
    _SAME_DEPLOYMENT
    + r"""
import json, shutil, subprocess, sys
from pathlib import Path
params = json.loads(sys.argv[1])
root = Path(params['root'])
def answer(**fields):
    print(json.dumps(fields))
    raise SystemExit(0)
refused = another_deployment(root, params['identity'])
if refused:
    answer(quiesced=False, reason=refused)
if not shutil.which('docker'):
    answer(quiesced=True, probes_removed=0)
project = params.get('project') or 'ca-' + params['identity']['node_id'].replace('-', '').lower()
quiet = {'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}
def listed(*filters):
    return subprocess.check_output(['docker', 'ps', '-q', '--no-trunc', *filters], stderr=subprocess.DEVNULL, text=True).split()
runner = ('--filter', 'label=com.docker.compose.project=' + project, '--filter', 'label=com.docker.compose.service=runner')
probe = (
    '-a', '--filter', 'label=org.freeinference.chat-probe-created',
    '--filter', 'label=org.freeinference.chat-sandbox=true',
    '--filter', 'label=org.freeinference.sandbox-namespace=' + project,
    '--filter', 'label=org.freeinference.chat-runtime=preflight',
)
work = ('-a', '--filter', 'label=org.freeinference.runtime-download.work=' + project)
try:
    running = listed(*runner)
    if running:
        subprocess.check_call(['docker', 'stop', '-t', '60', *running], **quiet)
    if listed(*runner):
        answer(quiesced=False, reason='host_quiesce_failed')
    probes = listed(*probe)
    if probes:
        subprocess.check_call(['docker', 'rm', '--force', *probes], **quiet)
    found = listed(*work)
    if found:
        subprocess.check_call(['docker', 'rm', '--force', *found], **quiet)
except (subprocess.SubprocessError, OSError):
    answer(quiesced=False, reason='host_quiesce_failed')
answer(quiesced=True, probes_removed=len(probes))
"""
)

_INVENTORY = (
    _SAME_DEPLOYMENT
    + r"""
import hashlib, json, re, shutil, stat, subprocess, sys
from pathlib import Path
params = json.loads(sys.argv[1])
root = Path(params['root'])
result = {'complete': False, 'retained_containers': 0, 'container_ids': [], 'unknown_containers': 0, 'orphan_state': False, 'blocked_reasons': []}
def unreadable(error):
    # Nothing is known of what is there, so the node is not empty. Repeating the scan does not help,
    # except when a file went away while it was read, or a command failed.
    if isinstance(error, FileNotFoundError) or not str(error.filename or '').startswith('/'):
        result['blocked_reasons'].append('host_inventory_unavailable')
    else:
        result['unreadable'] = str(error.filename)
        result['blocked_reasons'].append('host_state_unreadable')
def below(directory):
    # Path.rglob passes over a directory it cannot read.
    try:
        found = sorted(directory.iterdir())
    except FileNotFoundError:
        return
    for path in found:
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            continue
        yield path
        if stat.S_ISDIR(mode):
            yield from below(path)
refused = another_deployment(root, params['identity'])
if refused:
    result['blocked_reasons'].append(refused)
elif not shutil.which('docker'):
    try:
        result['orphan_state'] = any(there(Path(p)) for p in ('/var/lib/docker', '/var/lib/containerd', '/var/lib/cloud-agent', '/var/lib/hybridinference'))
        result['complete'] = not result['orphan_state']
    except OSError as error:
        unreadable(error)
else:
    def output(args):
        return subprocess.check_output(args, stderr=subprocess.DEVNULL, text=True).strip()
    try:
        # One listing, labels and all: a container removed between a list and
        # a separate inspect of it would fail the whole read.
        listing = output(['docker', 'ps', '-a', '--no-trunc', '--format',
                          '{"id":{{json .ID}},'
                          '"sandbox":{{json (.Label "org.freeinference.chat-sandbox")}},'
                          '"project":{{json (.Label "com.docker.compose.project")}}}'])
        project = params.get('project') or 'ca-' + params['identity']['node_id'].replace('-', '').lower()
        containers = set()
        for line in listing.splitlines():
            labels = json.loads(line)
            containers.add(labels['id'])
            if labels['sandbox'] == 'true':
                result['retained_containers'] += 1
                result['container_ids'].append(labels['id'])
            elif labels['project'] != project:
                result['unknown_containers'] += 1
        networks = output(['docker', 'network', 'ls', '-q', '--filter', 'label=org.freeinference.chat-sandbox-network=true'])
        volumes = output(['docker', 'volume', 'ls', '-q'])
        state_root = Path('/var/lib/cloud-agent')
        state = state_root / params['identity']['host']
        # Only this exact deployment's enrollment credential and flock file
        # are inert. Another host, nested same-named file, or a symlink can
        # hide retained state and must never be excused by its basename.
        inert = {state / 'credential', state / '.enroll.lock'}
        # Besides them, only receipts the control plane recorded exactly: the
        # latest checkpoint of each sandbox (its data is in object storage),
        # each confirmed removal of a container a moved group left behind, each
        # finished deletion of a sandbox, and each aborted request for one that
        # was then deleted or removed. An erased account leaves no record of its
        # checkpoints and removals, and a checkpoint may never have been
        # recorded: these are excused by the recorded end of their sandbox.
        # The refusals to create a deleted sandbox hold no data. Anything else
        # in the archive state, finished or not, still counts.
        archives = state / 'sandbox-archives'
        recorded = json.loads(sys.stdin.read() or '{}')
        def digest(value):
            return hashlib.sha256(str(value).encode()).hexdigest()
        checkpoints = {digest(sandbox): expected for sandbox, expected in (recorded.get('checkpoints') or {}).items()}
        def by_directory(requests):
            return {digest(request): dict(expected, request_id=request) for request, expected in (requests or {}).items()}
        removals, deletions = by_directory(recorded.get('removals')), by_directory(recorded.get('deletions'))
        aborts = by_directory(recorded.get('aborted'))
        erased = recorded.get('erased') or {}
        # Deleted for good, here or on another server: the last generation of
        # each sandbox, and the same by digest.
        gone = {**{done['sandbox_id']: done['generation'] for done in deletions.values()}, **erased, **(recorded.get('deleted') or {})}
        ends = {digest(sandbox): generation for sandbox, generation in gone.items()}
        def receipt(path):
            try:
                value = json.loads(path.read_text())
            except (OSError, ValueError):
                return None
            return value if isinstance(value, dict) else None
        def names(directory):
            return set() if directory.is_symlink() else {p.name for p in directory.iterdir()}
        def identified(expected, archive_key):
            return {
                'thread_id': expected['thread_id'], 'request_id': expected['request_id'],
                'generation': expected['generation'], 'container_id': expected['container_id'],
                'archive_key': archive_key,
            }
        def discarded(directory, expected):
            # The two receipts the Sandbox Manager's discard leaves, exactly as
            # it writes them for this request: the container it removed, or one
            # it proved already absent.
            started, finished = receipt(directory / 'discard.json'), receipt(directory / 'discarded.json')
            identity = identified(expected, '')
            if started is None or started.get('identity') != identity:
                return False
            if started.get('target_absent') is True:
                return (
                    started == {'identity': identity, 'sandbox_id': expected['sandbox_id'], 'target_absent': True}
                    and finished == {'identity': identity, 'sandbox_id': expected['sandbox_id']}
                )
            spec = started.get('spec')
            return (
                set(started) == {'identity', 'spec'} and isinstance(spec, dict)
                and spec.get('sandbox_id') == expected['sandbox_id']
                and spec.get('generation') == expected['generation']
                and finished == {'identity': identity}
            )
        def packed(directory, present, expected):
            # What packing and sending a deletion's archive records, as far as
            # it got: the archive's receipt, or None when a file differs.
            identity, prepared = identified(expected, expected['archive_key']), receipt(directory / 'prepare.json')
            if prepared is None or set(prepared) != {'identity', 'spec', 'receipt', 'parts'} or prepared['identity'] != identity:
                return None
            spec, archive, parts = prepared['spec'], prepared['receipt'], prepared['parts']
            if not all(isinstance(value, dict) for value in (spec, archive, parts)) or not isinstance(parts.get('part_sha256s'), list):
                return None
            if spec.get('sandbox_id') != expected['sandbox_id'] or spec.get('generation') != expected['generation']:
                return None
            if set(archive) != {'request_id', 'container_id', 'archive_key', 'sha256', 'size_bytes'}:
                return None
            if any(archive[key] != identity[key] for key in ('request_id', 'container_id', 'archive_key')):
                return None
            whole = list(range(1, len(parts['part_sha256s']) + 1))
            sent = receipt(directory / 'sent.json') if 'sent.json' in present else {}
            if sent is None or any(not isinstance(accepted, list) or any(part not in whole for part in accepted) for accepted in sent.values()):
                return None
            if 'upload.json' in present and (whole not in sent.values() or receipt(directory / 'upload.json') != {'receipt': archive}):
                return None
            return archive
        def given_up(directory, present, expected):
            # What a request for an archive leaves once the archive was given
            # up, at whichever step: its receipts, and no part of the archive.
            if not present <= {'prepare.json', 'sent.json', 'upload.json', 'abort.json'}:
                return False
            ended = {'identity': identified(expected, expected['archive_key'])}
            if present - {'abort.json'}:
                archive = packed(directory, present, expected)
                if archive is None:
                    return False
                ended = {'receipt': archive}
            return 'abort.json' not in present or receipt(directory / 'abort.json') == ended
        def deleted(directory, expected):
            # Every receipt of a finished deletion and nothing else: no archive
            # or root filesystem still on the disk, and no step left out.
            present = names(directory)
            if expected['archived']:
                if present != {'prepare.json', 'sent.json', 'upload.json', 'commit.json', 'deleted.json'}:
                    return False
                archive = packed(directory, present, expected)
                return (
                    archive is not None
                    and archive['sha256'] == expected['sha256'] and archive['size_bytes'] == expected['size_bytes']
                    and receipt(directory / 'commit.json') == receipt(directory / 'deleted.json') == {'receipt': archive}
                )
            # The request may have begun as one for an archive that was given up.
            return discarded(directory, expected) and given_up(directory, present - {'discard.json', 'discarded.json'}, expected)
        def aborted(directory, expected):
            # The request deleted nothing itself. Its container must be gone,
            # and a later deletion or removal of the same sandbox recorded.
            present = names(directory)
            ended = [*removals.values(), *({'sandbox_id': sandbox, 'generation': generation} for sandbox, generation in gone.items())]
            return (
                'abort.json' in present and given_up(directory, present, expected)
                and expected['container_id'] not in containers
                and any(other['sandbox_id'] == expected['sandbox_id'] and other['generation'] >= expected['generation'] for other in ended)
            )
        def forgotten(directory):
            # The finished removal of a container left behind, whose record was
            # erased with the account. The receipts must name the sandbox.
            started = receipt(directory / 'discard.json') or {}
            identity, spec = started.get('identity'), started.get('spec')
            if not isinstance(identity, dict) or type(identity.get('generation')) is not int:
                return False
            sandbox = spec.get('sandbox_id') if isinstance(spec, dict) else started.get('sandbox_id')
            expected = {key: identity.get(key) for key in ('thread_id', 'request_id', 'generation', 'container_id')}
            return (
                names(directory) == {'discard.json', 'discarded.json'}
                and directory.name == digest(expected['request_id'])
                and isinstance(sandbox, str) and expected['generation'] <= erased.get(sandbox, -1)
                and expected['container_id'] not in containers
                and discarded(directory, dict(expected, sandbox_id=sandbox))
            )
        def outlived(path):
            # A checkpoint receipt with another record or none. The Host writes
            # one only once the checkpoint is in object storage. Its container
            # must be gone, and the sandbox deleted for good or a container of
            # it removed here, of that generation or a later one.
            # A removed container was left behind by a move. The sandbox moved
            # only with a recorded checkpoint of this server that holds its last
            # settled turn, and it was started from that one elsewhere. So a
            # receipt that was refused names nothing newer.
            value = receipt(path) or {}
            sandbox, generation = value.get('sandbox_id'), value.get('generation')
            if not all(isinstance(value.get(key), str) and value[key] for key in ('sandbox_id', 'container_id', 'object_key', 'version_id')):
                return False
            if type(generation) is not int or digest(sandbox) != path.stem or value['container_id'] in containers:
                return False
            left = [done['generation'] for done in removals.values() if done['sandbox_id'] == sandbox]
            return generation <= max([ends.get(path.stem, -1), *left])
        def unfinished(name):
            # A checkpoint still owed, or a write of either file cut short. It
            # may tell of a checkpoint that was never stored, so only the end of
            # the sandbox for good excuses it, with no sandbox left here.
            owner = re.fullmatch(r'([0-9a-f]{64})\.owed\.json|\.([0-9a-f]{64})(?:\.owed)?\.json\.\w+\.tmp', name)
            return owner is not None and (owner[1] or owner[2]) in ends and not result['retained_containers']
        def accounted(path):
            if path.parent == archives / 'checkpoints' and unfinished(path.name):
                return True
            if path.parent == archives / 'checkpoints' and path.suffix == '.json':
                # The latest checkpoint the control plane holds for that
                # sandbox from this Host, every recorded field the same.
                expected, value = checkpoints.get(path.stem), receipt(path)
                return (
                    expected is not None and value is not None
                    and all(key in value and value[key] == expected[key] for key in expected)
                ) or outlived(path)
            if path.parent == archives / 'deleted-sandboxes':
                # The Sandbox Manager's refusal to create a deleted sandbox. It
                # names one this Host held no container of. A write that was cut
                # short left a temporary file, and that deletion was not answered.
                if re.fullmatch(r'\.[0-9a-f]{64}\.json\.\w+\.tmp', path.name):
                    return True
                value = receipt(path)
                return (
                    value is not None and set(value) == {'sandbox_id', 'generation'}
                    and path.name == digest(value['sandbox_id']) + '.json'
                )
            if path.parent.parent == archives and path.parent.name in removals:
                return names(path.parent) == {'discard.json', 'discarded.json'} and discarded(path.parent, removals[path.parent.name])
            if path.parent.parent == archives and path.parent.name in deletions:
                return deleted(path.parent, deletions[path.parent.name])
            if path.parent.parent == archives and path.parent.name in aborts:
                return aborted(path.parent, aborts[path.parent.name])
            return path.parent.parent == archives and forgotten(path.parent)
        paths = list(below(state_root))
        unexpected = state_root.is_symlink() or any(p.is_symlink() or (not p.is_dir() and p not in inert and not accounted(p)) for p in paths)
        legacy = Path('/var/lib/hybridinference')
        # Files of containers that Docker could not take back after a move.
        kept = Path('/var/lib/containerd/KEPT')
        result['orphan_state'] = bool(networks or volumes or unexpected or any(there(p) and any(p.iterdir()) for p in (legacy, kept)))
        result['complete'] = True
    except (subprocess.SubprocessError, ValueError, KeyError, TypeError):
        result['blocked_reasons'].append('host_inventory_unavailable')
    except OSError as error:
        unreadable(error)
if result['retained_containers']:
    result['blocked_reasons'].append('retained_containers_present')
if result['unknown_containers']:
    result['blocked_reasons'].append('unmanaged_containers_present')
if result['orphan_state']:
    result['blocked_reasons'].append('orphan_state_present')
print(json.dumps(result))
"""
).replace("KEPT", KEPT)
