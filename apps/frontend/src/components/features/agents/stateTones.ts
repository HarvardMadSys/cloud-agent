import type { RunState } from './runState';

/**
 * The colour of a run's state in the task header's status pill: its dot, and the ground under it.
 * A sidebar row's mark takes the same colours (`StatusGlyph`).
 */
type StateTone = 'live' | 'success' | 'warning' | 'error' | 'quiet';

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

export const RUN_STATE_TONES: Record<RunState, StateTone> = {
  queued: 'quiet',
  settingUp: 'live',
  signInWait: 'warning',
  starting: 'live',
  awaitingFirst: 'live',
  thinking: 'live',
  runningTool: 'live',
  answerWait: 'warning',
  finishing: 'live',
  stopping: 'quiet',
  done: 'success',
  stopped: 'quiet',
  signIn: 'warning',
  failed: 'error',
};
