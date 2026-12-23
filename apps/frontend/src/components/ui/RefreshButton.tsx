import { RefreshIcon } from './icons';

/** Reads a page or a list again. Its label is its name and its hover text. */
export function RefreshButton({
  label = 'Refresh',
  busy = false,
  onClick,
  className = '',
}: {
  label?: string;
  /** While a read is under way it does nothing, but keeps the focus. */
  busy?: boolean;
  onClick: () => void;
  className?: string;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-disabled={busy}
      onClick={() => {
        if (!busy) onClick();
      }}
      className={`ui-icon-button ui-button-ghost ui-button-held shrink-0 ${className}`}
    >
      <RefreshIcon />
    </button>
  );
}
