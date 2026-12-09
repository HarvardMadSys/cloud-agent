import type { ServerCheck } from '@/lib/api/compute';

// What to run on the machine for the two reasons a new machine most often
// fails. Every other reason's own text says what to change. The user and path
// passed the form's and the server's validation before the check ran, so
// neither can carry shell syntax.
function commandsFor(code: string, user: string, path: string): string | null {
  if (code === 'privileged_deploy') {
    // A malformed file in /etc/sudoers.d stops sudo for every user, so the
    // rule is validated first and only then installed, already read-only.
    return [
      'rule=$(mktemp)',
      `echo '${user} ALL=(ALL) NOPASSWD:ALL' > "$rule"`,
      'sudo visudo -cf "$rule" && sudo install -m 0440 -o root -g root "$rule" /etc/sudoers.d/90-cloud-agent',
    ].join('\n');
  }
  if (code === 'data_mount_unavailable' && path) {
    return [
      `sudo mkdir -p ${path}`,
      `echo '${path} ${path} none bind 0 0' | sudo tee -a /etc/fstab`,
      'sudo systemctl daemon-reload',
      `sudo mount ${path}`,
    ].join('\n');
  }
  return null;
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
      <ul className="list-disc space-y-2 pl-5">
        {check.blocked_reasons.map((reason) => {
          const commands = commandsFor(reason.code, user || '<user>', path);
          return (
            <li key={reason.code}>
              {reason.message}
              {commands && (
                <>
                  <span className="mt-1 block">
                    {reason.code === 'data_mount_unavailable'
                      ? 'To bind a folder on the system disk, run on the server:'
                      : 'Run on the server, as an account that can already use sudo:'}
                  </span>
                  <pre className="mt-1 overflow-x-auto rounded-lg bg-white p-3 font-mono text-[11px] leading-relaxed text-gray-700 ring-1 ring-inset ring-gray-200 dark:bg-gray-950 dark:text-gray-300 dark:ring-white/10">
                    <code>{commands}</code>
                  </pre>
                </>
              )}
            </li>
          );
        })}
      </ul>
      <p>Fix the server, then press Add server again: it checks again first.</p>
    </div>
  );
}
