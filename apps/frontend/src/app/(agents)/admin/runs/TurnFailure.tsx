import type { AdminRunFailure, AdminRunFailureReason } from '@/lib/api/adminRuns';

/** Each reason the turn API can give, in the words an admin reads it in. */
const REASONS: Record<AdminRunFailureReason, string> = {
  agent_error:
    'The agent stopped on an error it reported, such as its model provider refusing a request.',
  agent_exited: 'The agent exited before it finished the turn.',
  setup_failed: 'The environment’s setup script failed.',
  timed_out: 'The turn ran past the agent’s time limit and was stopped.',
  repository_too_large: 'The repository is larger than the server’s import limit.',
  site_misconfigured:
    'This site’s setup does not let the turn run, for example connected tools on a server without a tool relay.',
  sign_in_required: 'The agent is not signed in to its owner’s subscription in this session.',
  sandbox_failed: 'The sandbox failed while the turn ran.',
  agent_missing: 'The agent is not installed on the server that ran the turn.',
  dispatch_failed: 'The server could not start the turn.',
  host_error: 'The server hit an unexpected error while it ran the turn.',
  sandbox_not_restored: 'The session’s sandbox could not be restored.',
  finalization_expired: 'The agent finished, but the server did not record the end in time.',
  server_lost: 'The server stopped reporting on the turn before it finished.',
  unrecognized: 'Its stored reason is not one this page can name.',
  not_recorded: 'No reason was recorded.',
};

/** The exit code, and what the one an admin meets most often means. */
function exitNote(code: number | null | undefined): string {
  if (typeof code !== 'number') return '';
  if (code === 137) {
    return ' It exited with code 137: the system killed it, often for running out of memory.';
  }
  return ` It exited with code ${code}.`;
}

/**
 * Why a failed turn ended, as far as admin pages may say. The stored message
 * and the agent's last output stay with the owner: they can quote the owner's
 * prompt and code, so the turn API names only the kind of failure.
 */
export function TurnFailure({ failure }: { failure: AdminRunFailure }) {
  return (
    <section
      aria-labelledby="turn-failure-heading"
      className="mt-5 rounded-xl border border-red-200 bg-red-50 px-5 py-4 text-sm dark:border-red-500/25 dark:bg-red-500/10"
    >
      <h3 id="turn-failure-heading" className="font-medium text-red-800 dark:text-red-300">
        Why it failed
      </h3>
      <p className="mt-1 text-red-700 dark:text-red-400">
        {REASONS[failure.reason] ?? REASONS.unrecognized}
        {exitNote(failure.exit_code)}
      </p>
      <p className="mt-2 text-xs text-gray-600 dark:text-gray-400">
        Admin pages do not show the failure message or the agent’s last output, because they can
        quote the owner’s prompt and code. The owner sees the message in the task.
      </p>
    </section>
  );
}
