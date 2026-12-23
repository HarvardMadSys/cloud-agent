/**
 * The inks of a change. Each reads at AA on every surface in both themes
 * (`errorInkContrast.test.ts`).
 */
export const CHANGE_INK = {
  added: 'text-status-success',
  deleted: 'text-red-600 dark:text-red-400',
  modified: 'text-amber-800 dark:text-amber-400',
} as const;

/** The lines of a diff, by their marker. Each place sets the room around them. */
export const DIFF_LINE = {
  hunk: 'bg-surface-muted text-muted',
  ctx: 'text-secondary',
  add: 'bg-emerald-50 text-status-success dark:bg-emerald-500/10',
  del: 'bg-red-50 text-status-error dark:bg-red-500/10',
} as const;
