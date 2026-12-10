import type { BlockedReason, ServerCheck } from '@/lib/api/compute';

// What to run, and on which machine, for the reasons a new machine most often
// fails. Every other reason's own text says what to change. The user, path and
// address come from the form or from a server already added, and the server
// accepts none of them with shell syntax in it. The machine is named because a
// terminal is as likely to be open on the one running Cloud Agent.
function fixFor(
  code: string,
  user: string,
  path: string,
  server: string,
): { label: string; commands: string } | null {
  const sudo = `Run on ${server}, as an account that can already use sudo`;
  if (code === 'privileged_deploy') {
    // A malformed file in /etc/sudoers.d stops sudo for every user, so the
    // rule is validated first and only then installed, already read-only.
    return {
      label: `${sudo}:`,
      commands: [
        'rule=$(mktemp)',
        `echo '${user} ALL=(ALL) NOPASSWD:ALL' > "$rule"`,
        'sudo visudo -cf "$rule" && sudo install -m 0440 -o root -g root "$rule" /etc/sudoers.d/90-cloud-agent',
      ].join('\n'),
    };
  }
  if (code === 'data_mount_unavailable' && path) {
    return {
      label: `To bind a folder on the system disk, run on ${server}:`,
      commands: [
        `sudo mkdir -p ${path}`,
        `echo '${path} ${path} none bind 0 0' | sudo tee -a /etc/fstab`,
        'sudo systemctl daemon-reload',
        `sudo mount ${path}`,
      ].join('\n'),
    };
  }
  if (code === 'daemon_data_present') {
    // Moved aside, never deleted: dated .old folders keep the old containers
    // and images until the administrator removes them. The data can be in
    // /var/lib or in the sandbox storage's own folders. A store an earlier
    // setup left mounted is unmounted first, since a mount point cannot be
    // renamed. A link is moved, never followed, and a store that is not there
    // is skipped, so the commands can run again. They stop Docker, so they act
    // only where the sandbox storage is mounted, as it is on every machine
    // this reason is reported for, and change nothing anywhere else. sudo
    // reads the mount even where the storage's parent folder is closed to the
    // account.
    const storage = path || '<path>';
    return {
      label: `${sudo}. The commands stop Docker and containerd there:`,
      commands: [
        `if sudo mountpoint -q ${storage}; then`,
        '  sudo systemctl stop docker.socket docker containerd',
        '  for store in /var/lib/docker /var/lib/containerd; do',
        '    if [ ! -L "$store" ] && mountpoint -q "$store"; then sudo umount "$store"; fi',
        '  done',
        `  for store in /var/lib/docker /var/lib/containerd ${storage}/docker ${storage}/containerd; do`,
        '    if sudo test -e "$store"; then sudo mv "$store" "$store.old-$(date +%Y%m%d%H%M%S)"; fi',
        '  done',
        'else',
        `  echo 'Nothing changed: ${storage} is not mounted on this machine. Run this on ${server}.'`,
        'fi',
      ].join('\n'),
    };
  }
  return null;
}

// Each reason, with what to run on the server for those that have commands.
export function ServerFixes({
  reasons,
  user,
  path,
  address,
}: {
  reasons: BlockedReason[];
  user: string;
  path: string;
  address?: string | null;
}) {
  const server = address || 'the server';
  return (
    <ul className="list-disc space-y-2 pl-5">
      {reasons.map((reason) => {
        const fix = fixFor(reason.code, user, path, server);
        return (
          <li key={reason.code}>
            {reason.message}
            {fix && (
              <>
                <span className="mt-1 block">{fix.label}</span>
                <pre className="mt-1 overflow-x-auto rounded-lg bg-white p-3 font-mono text-[11px] leading-relaxed text-gray-700 ring-1 ring-inset ring-gray-200 dark:bg-gray-950 dark:text-gray-300 dark:ring-white/10">
                  <code>{fix.commands}</code>
                </pre>
              </>
            )}
          </li>
        );
      })}
    </ul>
  );
}

// A failed check of an existing machine, with the values it checked.
export interface FailedServerCheck {
  check: ServerCheck;
  address: string;
  user: string;
  path: string;
}

// Nothing was added, and the form keeps its values for the next try.
export default function ServerCheckNotice({ failed }: { failed: FailedServerCheck | null }) {
  if (!failed) return null;
  const { check, address, user, path } = failed;
  return (
    <div
      role="alert"
      className="space-y-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-500/25 dark:bg-amber-500/10 dark:text-amber-200"
    >
      <p className="font-medium">
        {check.reachable
          ? `${address} is not ready for server setup. Nothing was added.`
          : `Cloud Agent could not check ${address}. Nothing was added.`}
      </p>
      <ServerFixes
        reasons={check.blocked_reasons}
        user={user || '<user>'}
        path={path}
        address={address}
      />
      <p>Fix the server, then press Add server again: it checks again first.</p>
    </div>
  );
}
