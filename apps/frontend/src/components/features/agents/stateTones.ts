import type { RunState } from './runState';

/**
 * The colour of a run's state wherever it is drawn: the task header's status pill and the sidebar
 * row's icon.
 */
type StateTone = 'live' | 'success' | 'warning' | 'error' | 'quiet';

export const TONE_TEXT: Record<StateTone, string> = {
  live: 'text-status-info',
  success: 'text-status-success',
  warning: 'text-status-warning',
  error: 'text-status-error',
  quiet: 'text-muted',
};

export const TONE_FILL: Record<StateTone, string> = {
  live: 'bg-status-info',
  success: 'bg-status-success',
  warning: 'bg-status-warning',
  error: 'bg-status-error',
  quiet: 'bg-muted',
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
  stopped: 'warning',
  signIn: 'warning',
  failed: 'error',
};
