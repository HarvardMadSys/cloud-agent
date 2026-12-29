import type { AdminRunFailure, AdminRunFailureReason } from '@/lib/api/adminRuns';
import { About } from '@/components/ui/About';
import { Callout } from '@/components/ui/Callout';
import { WarningIcon } from '@/components/ui/icons';

/** Each reason the turn API can give, in the words an admin reads it in. */
const REASONS: Record<AdminRunFailureReason, string> = {
  agent_error:
    'The agent stopped on an error it reported, such as its model provider refusing a request.',
  agent_server_failed:
    'The agent’s own server process stopped answering or failed during the turn.',
  agent_exited: 'The agent exited before it finished the turn.',
  setup_failed: 'The environment’s setup script failed.',
  timed_out: 'The turn ran past the agent’s time limit and was stopped.',
  repository_too_large: 'The repository is larger than the server’s import limit.',
  site_misconfigured:
    'This site’s setup does not let the turn run, for example connected tools on a server without a tool relay.',
  sign_in_required: 'The agent is not signed in to its owner’s subscription in this session.',
  sandbox_failed: 'The sandbox failed while the turn ran.',
  sandbox_service_silent:
    'The server’s sandbox service stopped responding before the turn finished. The server’s log has the cause, as “run failed”.',
  sandbox_not_prepared:
    'The sandbox could not be prepared, so the agent never received the message. The server’s log has the cause, as “run failed”.',
  sandbox_processes_full:
    'The sandbox was at its limit of processes and threads, so the agent never received the message.',
  sandbox_disk_full: 'The sandbox was at its disk limit, so the agent never received the message.',
  agent_not_started:
    'The agent could not be started in the sandbox, so it never received the message. The server’s log has the cause, as “run failed”.',
  agent_missing: 'The agent is not installed on the server that ran the turn.',
  dispatch_failed: 'The server could not start the turn.',
  host_error: 'The server hit an unexpected error while it ran the turn.',
  sandbox_not_restored: 'The session’s sandbox could not be restored.',
  finalization_expired: 'The agent finished, but the server did not record the end in time.',
  interrupted:
    'The agent, its sandbox or the server’s sandbox manager was cut short during the turn. The session can go on.',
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
    <Callout
      tone="error"
      role="group"
      aria-label="Why it failed"
      className="flex items-start gap-2.5 text-sm leading-5"
    >
      <WarningIcon size={14} className="mt-[3px] shrink-0 text-status-error" />
      <p className="min-w-0">
        {REASONS[failure.reason] ?? REASONS.unrecognized}
        {exitNote(failure.exit_code)}{' '}
        <About name="the failure">
          The failure message and the agent’s last output are not shown here, because they can quote
          the owner’s prompt and code. The owner sees the message in the task.
        </About>
      </p>
    </Callout>
  );
}
