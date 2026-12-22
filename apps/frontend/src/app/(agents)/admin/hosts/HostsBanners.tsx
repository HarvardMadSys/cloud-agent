'use client';

// The Servers page's own notices, under its heading: a failed first read with
// its retry, what the last action did, and a warning when the server new
// sandboxes go to has gone quiet.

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
        <div className="flex items-center justify-between gap-4 rounded-lg border border-status-error/20 bg-status-error/5 px-4 py-3 text-sm text-status-error">
          <span>{error}</span>
          <button type="button" onClick={onRetry} className="shrink-0 font-medium hover:underline">
            Retry
          </button>
        </div>
      )}
      {notice && (
        <div
          className="rounded-lg bg-surface-muted px-4 py-3 text-sm text-foreground"
          role="status"
        >
          {notice}
        </div>
      )}
      {quiet && (
        <div className="rounded-lg border border-status-warning/20 bg-status-warning/5 px-4 py-3 text-sm text-status-warning">
          {quiet.host} last reported {quiet.age}. New chats may be unavailable. Existing retained
          chats stay on their owning server.
        </div>
      )}
    </>
  );
}
