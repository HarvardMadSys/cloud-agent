/**
 * The chips that tell kinds apart by hue: a file's kind and its read, write,
 * search and image counts in the context's file activity, and a background
 * command in the commands list. One rule for every hue: the hue's 500 at 15%
 * as the tint, its 800 as the ink in light mode and its 300 in dark mode.
 * Each reads at AA on its tint over every surface, a hovered row's included
 * (5.6:1 or more in light, 6.8:1 or more in dark);
 * `chipInkContrast.test.ts` holds them to it.
 *
 * Slate is the neutral chip, for a text file, a file of no known kind and a
 * read. Its dark tint is the 400 at 20%: slate's 500 at 15% hardly shows on
 * the dark grey surfaces.
 *
 * Each entry is written out in full so that Tailwind finds its classes, and
 * so that the ink test reads each ink beside its own tint.
 */
export const CHIP = {
  sky: 'bg-sky-500/15 text-sky-800 dark:text-sky-300',
  amber: 'bg-amber-500/15 text-amber-800 dark:text-amber-300',
  violet: 'bg-violet-500/15 text-violet-800 dark:text-violet-300',
  pink: 'bg-pink-500/15 text-pink-800 dark:text-pink-300',
  emerald: 'bg-emerald-500/15 text-emerald-800 dark:text-emerald-300',
  teal: 'bg-teal-500/15 text-teal-800 dark:text-teal-300',
  slate: 'bg-slate-500/15 text-slate-800 dark:bg-slate-400/20 dark:text-slate-300',
} as const;

/**
 * A chip's ink without its tint, for a figure in a chip's hue drawn on a
 * surface, such as the command summary's total time and background count:
 * one hue, one shade. The same ink as `CHIP`'s entry, as the test checks.
 */
export const CHIP_INK = {
  sky: 'text-sky-800 dark:text-sky-300',
  amber: 'text-amber-800 dark:text-amber-300',
  violet: 'text-violet-800 dark:text-violet-300',
  pink: 'text-pink-800 dark:text-pink-300',
  emerald: 'text-emerald-800 dark:text-emerald-300',
  teal: 'text-teal-800 dark:text-teal-300',
  slate: 'text-slate-800 dark:text-slate-300',
} as const;
