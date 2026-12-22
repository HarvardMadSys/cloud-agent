/**
 * The inks of a change: what it adds, deletes or modifies, in the line counts
 * and status labels of the git panel, the changed-files stack, the workspace
 * files and the context's file activity. Each reads at AA on every surface in
 * both themes; `errorInkContrast.test.ts` holds them to it. An addition is the
 * success token, the green of the app's other added lines and done marks.
 */
export const CHANGE_INK = {
  added: 'text-status-success',
  deleted: 'text-red-600 dark:text-red-400',
  modified: 'text-amber-800 dark:text-amber-400',
} as const;
