'use client';

// The Servers page's own notices, under its heading: a failed first read with
// its retry, what the last action did, and a warning when the server new
// sandboxes go to has gone quiet. Each is a line of text in its status colour.

import { RetryNotice } from '@/components/ui/RetryNotice';

import { Notice, WARNING_TEXT } from '../console';

export default function HostsBanners({
  error,
  onRetry,
  notice,
  quiet,
}: {
  error: string | null;
  onRetry: () => void;
  notice: string | null;
  /** The pinned server, when it has stopped reporting, and how long ago it last did. */
  quiet: { host: string; age: string } | undefined;
}) {
  return (
    <>
      {error && <RetryNotice className="text-sm" message={error} label="Retry" onRetry={onRetry} />}
      {notice && <Notice>{notice}</Notice>}
      {quiet && (
        <p className={WARNING_TEXT}>
          {quiet.host} last reported {quiet.age}. New chats may be unavailable. Existing retained
          chats stay on their owning server.
        </p>
      )}
    </>
  );
}
