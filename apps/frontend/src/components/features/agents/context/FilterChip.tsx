import type { ReactNode } from 'react';

/** One choice of a list's filter. */
export function FilterChip({
  active,
  title,
  onClick,
  children,
}: {
  active: boolean;
  title?: string;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      title={title}
      onClick={onClick}
      className={`ui-focus-ring inline-flex items-center gap-1 whitespace-nowrap rounded-md border px-2 py-1 text-xs tabular-nums [@media(pointer:coarse)]:min-h-11 ${
        active
          ? 'border-accent bg-surface font-medium text-foreground'
          : 'border-border text-muted hover:bg-surface-hover'
      }`}
    >
      {children}
    </button>
  );
}
