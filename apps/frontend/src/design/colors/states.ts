/** The colour of a state in a pill: its dot, and the ground under it. */
export type StateTone = 'live' | 'success' | 'warning' | 'error' | 'quiet';

/** `live` is the ink, which still shows at the faintest of its pulse. */
export const TONE_FILL: Record<StateTone, string> = {
  live: 'bg-status-info',
  success: 'bg-status-success-mark',
  warning: 'bg-status-warning-line',
  error: 'bg-status-error-mark',
  quiet: 'bg-muted',
};

export const TONE_GROUND: Record<StateTone, string> = {
  live: 'bg-status-info-tint',
  success: 'bg-status-success-tint',
  warning: 'bg-status-warning-tint',
  error: 'bg-status-error-tint',
  quiet: 'bg-surface-muted',
};
