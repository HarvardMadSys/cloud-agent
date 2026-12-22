/**
 * Stands in for Tailwind's `red`, turned about 10 degrees toward orange in OKLCH so that an error
 * does not read as the crimson accent. 600 is a little darker than red's, to read at AA on the 50
 * tint and a hovered row.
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
