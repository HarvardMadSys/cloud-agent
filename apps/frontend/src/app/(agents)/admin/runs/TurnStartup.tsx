import Link from 'next/link';

import { Bone } from '@/components/ui/Bone';
import type { AdminAttempt } from '@/lib/api/adminRuns';
import type { AdminStartup } from '@/lib/api/adminStartups';
import { usePoll } from '@/lib/usePoll';

import { useAdminView } from '../adminKept';
import { DETAIL_LINK, EMPTY_VALUE } from '../console';
import { startupHref } from '../measurements/measurementLink';
import { StartupDuration, StartupResult } from '../measurements/startups/startupParts';
import { turnStartups } from '../reads/startups';
import { useAdminRead } from '../useAdminRead';

/** How often they are read again until the latest run has started. */
const STARTING_MS = 5_000;

/** One run's startup, linked to its stages. */
function Startup({ of }: { of: AdminStartup }) {
  return (
    <>
      <Link
        className={DETAIL_LINK}
        href={startupHref(of.job_id, of.attempt_id)}
        title="From a server taking the turn to the prompt reaching the agent. Opens its stages."
      >
        {of.duration_ms === null ? 'Stages' : <StartupDuration of={of} />}
      </Link>
      {of.state === 'done' ? null : (
        <span className="ml-2">
          <StartupResult state={of.state} />
        </span>
      )}
    </>
  );
}

/**
 * How long each run of the turn took to start, in the order they ran, from one read. Each has its
 * line from the first, so that the answer moves nothing.
 */
export function TurnStartup({
  jobId,
  attempts,
  live,
  refreshKey,
  onDenied,
}: {
  jobId: string;
  /** The turn's runs, the latest first. */
  attempts: AdminAttempt[];
  /** Whether the turn is not over. */
  live: boolean;
  refreshKey: number;
  onDenied: () => void;
}) {
  const view = useAdminView(turnStartups, jobId);
  const { data, error, replace } = useAdminRead(view, refreshKey, onDenied);
  const byRun = new Map(data?.startups.map((startup) => [startup.attempt_id, startup]));
  const latest = byRun.get(attempts[0]?.attempt_id);
  const starting = live && data !== null && (!latest || latest.state === 'open');
  usePoll(
    async (signal) => {
      // One that fails leaves what is shown, and the next one is not far.
      const now = await view.read().catch(() => null);
      if (now && !signal.aborted) replace(now);
    },
    starting ? STARTING_MS : null,
  );
  const startupOf = ({ attempt_id }: AdminAttempt) => {
    const startup = byRun.get(attempt_id);
    if (startup) return <Startup of={startup} />;
    if (data)
      return (
        <span className={EMPTY_VALUE}>
          {live && attempt_id === attempts[0]?.attempt_id ? 'Not recorded yet' : 'Not recorded'}
        </span>
      );
    if (error === null) return <Bone className="inline-block h-2.5 w-14" />;
    return (
      <span className={EMPTY_VALUE} title={error}>
        Unavailable
      </span>
    );
  };
  return [...attempts].reverse().map((attempt) => (
    <span key={attempt.attempt_id} className="block">
      {attempts.length > 1 ? (
        <span className="mr-2 text-secondary">Run {attempt.attempt_no}</span>
      ) : null}
      {startupOf(attempt)}
    </span>
  ));
}
