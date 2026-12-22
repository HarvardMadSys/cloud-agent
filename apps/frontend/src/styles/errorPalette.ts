/**
 * The error colour's scale, which stands in for Tailwind's `red` (see
 * tailwind.config.ts). It is Tailwind's red turned about 10 degrees toward
 * orange in OKLCH, so an error reads as vermilion beside the crimson accent.
 * Each step keeps the lightness of red's, except 600, which is a little
 * darker so that error text at 600 reads at AA on the 50 tint and on a
 * hovered row.
 */
export const ERROR_SCALE = {
  50: '#FEF2F1',
  100: '#FEE3DE',
  200: '#FECBC3',
  300: '#FCA799',
  400: '#F7745C',
  500: '#EE4A1B',
  600: '#D42800',
  700: '#B82400',
  800: '#982100',
  900: '#7E2003',
  950: '#450C00',
} as const;
