'use client';

// The Servers page's own notices, under its heading: a failed first read with
// its retry, what the last action did, and a warning when the server new
// sandboxes go to has gone quiet. Each is a line of text in its status colour.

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
      {error && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm leading-6 text-status-error">
          <span className="min-w-0 break-words">{error}</span>
          <button
            type="button"
            onClick={onRetry}
            className="ui-focus-ring shrink-0 rounded font-medium underline underline-offset-2"
          >
            Retry
          </button>
        </div>
      )}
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
