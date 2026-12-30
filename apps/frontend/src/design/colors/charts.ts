/** The bars of charts by day, meters and maps. Blue is turns and tokens, gold is money. */

/** What a meter or a dial measures. */
export const RESOURCE_FILL = {
  turns: 'bg-data-turns',
  cpu: 'bg-data-cpu',
  memory: 'bg-data-memory',
  storage: 'bg-data-lease',
} as const;
export type Resource = keyof typeof RESOURCE_FILL;

/** The same as a thin line over time, which the lighter fills are too pale for. */
export const RESOURCE_LINE = {
  cpu: { line: 'stroke-hue-teal', area: 'fill-hue-teal-tint', dot: 'fill-hue-teal' },
  memory: { line: 'stroke-hue-plum', area: 'fill-hue-plum-tint', dot: 'fill-hue-plum' },
  stale: {
    line: 'stroke-status-warning-line',
    area: 'fill-status-warning-tint',
    dot: 'fill-status-warning-line',
  },
} as const;

/** Where the time of an operation went: the whole, a stage, and one that ran inside a stage. */
export const STAGE_FILL = {
  whole: 'bg-border-strong',
  stage: 'bg-status-info-mark',
  inside: 'bg-ramp-3',
  failed: 'bg-status-error-mark',
} as const;

/** A share close to its limit, whatever it is a share of. */
export const HIGH_FILL = 'bg-status-warning-mark';

/** The time a server's lease has left. */
export const LEASE_FILL = 'bg-data-lease';

/**
 * A day's bar at rest, and `shown`: the day that is read out, or the one under the pointer. A day
 * covered in part is outlined, inside the bar so that it adds no height.
 */
export const DAY_BAR = {
  work: {
    rest: 'bg-data-turns group-hover:bg-ramp-6',
    shown: 'bg-ramp-6',
    partial:
      'outline outline-2 -outline-offset-2 outline-data-turns bg-ramp-1 group-hover:outline-ramp-6 group-hover:bg-ramp-2',
    partialShown: 'outline outline-2 -outline-offset-2 outline-ramp-6 bg-ramp-2',
  },
  cost: {
    rest: 'bg-data-cost group-hover:bg-data-cost-shown',
    shown: 'bg-data-cost-shown',
    partial:
      'outline outline-2 -outline-offset-2 outline-data-cost bg-data-cost-part group-hover:outline-data-cost-shown',
    partialShown: 'outline outline-2 -outline-offset-2 outline-data-cost-shown bg-data-cost-part',
  },
} as const;
export type DayMeasure = keyof typeof DAY_BAR;

/** The whole of a day behind the part of it that one user or model used. */
export const DAY_WHOLE = {
  work: {
    ground: 'bg-ramp-1',
    rest: 'border-ramp-3 group-hover:border-ramp-6',
    shown: 'border-ramp-6',
  },
  cost: {
    ground: 'bg-data-cost-part',
    rest: 'border-data-cost group-hover:border-data-cost-shown',
    shown: 'border-data-cost-shown',
  },
} as const;

/** Days of a heatmap, from none to the most. */
export const HEATMAP = [
  'bg-surface-muted',
  'bg-ramp-2',
  'bg-ramp-3',
  'bg-ramp-5',
  'bg-ramp-6',
] as const;

/** The classes of a day's bar; none for a day with nothing to draw. */
export function dayBar(
  shown: boolean,
  partial: boolean,
  height: number,
  measure: DayMeasure = 'work',
): string {
  if (height <= 0) return '';
  const { rest, shown: read, partial: part, partialShown } = DAY_BAR[measure];
  if (partial) return shown ? partialShown : part;
  return shown ? read : rest;
}
