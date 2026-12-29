export type StatusMark =
  | 'needsYou'
  | 'failed'
  | 'unread'
  | 'running'
  | 'queued'
  | 'done'
  | 'stopped';

/** Each mark's ink, and the one line drawn inside its circle. */
const MARKS: Record<StatusMark, [className: string, line: string]> = {
  needsYou: ['text-status-warning-line', 'M7 4.1v3.4M7 9.8v.01'],
  failed: ['text-status-error-mark', 'm5.2 5.2 3.6 3.6m0-3.6L5.2 8.8'],
  unread: ['text-status-success-mark', 'm4.6 7.2 1.7 1.7 3.1-3.6'],
  running: [
    'animate-spin text-status-info-mark motion-reduce:animate-none',
    'M7 .6A6.4 6.4 0 0 1 13.4 7',
  ],
  queued: ['text-muted', 'M7 4v3.1l1.8 1.1'],
  done: ['text-status-success-mark', 'm4.6 7.2 1.7 1.7 3.1-3.6'],
  stopped: ['text-muted', 'M5.3 5.3h3.4v3.4H5.3Z'],
};

/**
 * A task's status, drawn as one family: a circle of one size with one line in it, in the 1.2px
 * outline of the sidebar's other icons. Amber waits for its owner, vermilion failed, green ended
 * well, blue turns while the task runs, and grey asks for nothing. Say what it means in words
 * beside it.
 */
export function StatusGlyph({ mark }: { mark: StatusMark }) {
  const [className, line] = MARKS[mark];
  return (
    <svg
      className={`h-3.5 w-3.5 shrink-0 ${className}`}
      viewBox="0 0 14 14"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <circle cx="7" cy="7" r="6.4" opacity={mark === 'running' ? 0.3 : 1} />
      <path d={line} />
    </svg>
  );
}
