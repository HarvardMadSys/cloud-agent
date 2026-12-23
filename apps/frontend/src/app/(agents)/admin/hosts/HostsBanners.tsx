'use client';

// The Servers page's own notices, under its heading: a failed first read with
// its retry, what the last action did, and a warning when the server new
// sandboxes go to has gone quiet. Each is a line of text in its status colour.

import { RetryNotice } from '@/components/ui/RetryNotice';
import { useLiveClock } from '@/lib/liveClock';

import { Notice, WARNING_TEXT } from '../console';
import { liveAgeSeconds } from './capacity';
import { formatAge } from './format';

interface QuietServer {
  host: string;
  /** How long it had been silent when the page read it, at `readAtMs` on the monotonic clock. */
  secondsSinceSeen: number;
  readAtMs: number;
}

/** Counts up by itself, so that the page around it is not drawn again every second. */
function QuietAge({ secondsSinceSeen, readAtMs }: QuietServer) {
  return useLiveClock((nowMs) => formatAge(liveAgeSeconds(secondsSinceSeen, nowMs - readAtMs)));
}

export default function HostsBanners({
  error,
  onRetry,
  notice,
  quiet,
}: {
  error: string | null;
  onRetry: () => void;
  notice: string | null;
  /** The pinned server, when it has stopped reporting. */
  quiet: QuietServer | undefined;
}) {
  return (
    <>
      {error && <RetryNotice className="text-sm" message={error} label="Retry" onRetry={onRetry} />}
      {notice && <Notice>{notice}</Notice>}
      {quiet && (
        <p className={WARNING_TEXT}>
          {quiet.host} last reported <QuietAge {...quiet} />. New chats may be unavailable. Existing
          retained chats stay on their owning server.
        </p>
      )}
    </>
  );
}
