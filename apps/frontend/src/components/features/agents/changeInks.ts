/**
 * The inks of a change. Each reads at AA on every surface in both themes
 * (`errorInkContrast.test.ts`).
 */
export const CHANGE_INK = {
  added: 'text-status-success',
  deleted: 'text-status-error',
  modified: 'text-status-warning',
} as const;

/** The lines of a diff, by their marker. Each place sets the room around them. */
export const DIFF_LINE = {
  hunk: 'bg-surface-muted text-muted',
  ctx: 'text-secondary',
  add: 'bg-status-success-tint text-status-success',
  del: 'bg-status-error-tint text-status-error',
} as const;
