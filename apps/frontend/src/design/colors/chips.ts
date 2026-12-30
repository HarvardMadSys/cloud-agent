/** The chips that tell kinds apart by hue, each hue's ink on its own tint. */
export const CHIP = {
  blue: 'bg-status-info-tint text-status-info',
  gold: 'bg-hue-gold-tint text-hue-gold',
  plum: 'bg-hue-plum-tint text-hue-plum',
  rose: 'bg-hue-rose-tint text-hue-rose',
  green: 'bg-status-success-tint text-status-success',
  teal: 'bg-hue-teal-tint text-hue-teal',
  graphite: 'bg-hue-graphite-tint text-hue-graphite',
} as const;

/** A chip's ink without its tint, for a figure in a chip's hue drawn on a surface. */
export const CHIP_INK = {
  blue: 'text-status-info',
  gold: 'text-hue-gold',
  plum: 'text-hue-plum',
  rose: 'text-hue-rose',
  green: 'text-status-success',
  teal: 'text-hue-teal',
  graphite: 'text-hue-graphite',
} as const;
