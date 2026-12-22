/**
 * The inks of a change. Each reads at AA on every surface in both themes
 * (`errorInkContrast.test.ts`).
 */
export const CHANGE_INK = {
  added: 'text-status-success',
  deleted: 'text-red-600 dark:text-red-400',
  modified: 'text-amber-800 dark:text-amber-400',
} as const;
