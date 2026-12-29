/**
 * Stands in for Tailwind's `red`, turned about 10 degrees toward orange in OKLCH so that an error
 * does not read as the crimson accent. 600 is a little darker than red's, to read at AA on the 50
 * tint and a hovered row.
 */
export const ERROR_SCALE = {
  50: '#FDEEEA',
  100: '#FEE3DE',
  200: '#FECBC3',
  300: '#FBBBAA',
  400: '#F79A82',
  500: '#DE5E45',
  600: '#BE3C1E',
  700: '#B02A0C',
  800: '#8E2109',
  900: '#751D0B',
  950: '#450C00',
} as const;
