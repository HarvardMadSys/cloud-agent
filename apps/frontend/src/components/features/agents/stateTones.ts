import type { RunState } from './runState';

/**
 * The colour of a run's state wherever it is drawn: the task header's status
 * pill (`RunStatusPill`) and the sidebar row's icon (`ConversationStatusIcon`),
 * which used to colour stopped differently. A run under way is blue, done is
 * green, stopped is amber and failed is red; a queued run, one being stopped
 * and a conversation with no finished turn are grey. Amber also marks a turn
 * that waits for its owner's sign-in (`waitsForSignIn`), which has not gone
 * wrong.
 */
export type StateTone = 'live' | 'success' | 'warning' | 'error' | 'quiet';

/** A tone as the colour of a glyph drawn in `currentColor`. */
export const TONE_TEXT: Record<StateTone, string> = {
  live: 'text-status-info',
  success: 'text-status-success',
  warning: 'text-status-warning',
  error: 'text-status-error',
  quiet: 'text-muted',
};

/** A tone as the fill of a dot. */
export const TONE_FILL: Record<StateTone, string> = {
  live: 'bg-status-info',
  success: 'bg-status-success',
  warning: 'bg-status-warning',
  error: 'bg-status-error',
  quiet: 'bg-muted',
};

/** The tone of each state the header's pill names. */
export const RUN_STATE_TONES: Record<RunState, StateTone> = {
  queued: 'quiet',
  settingUp: 'live',
  starting: 'live',
  awaitingFirst: 'live',
  thinking: 'live',
  runningTool: 'live',
  finishing: 'live',
  stopping: 'quiet',
  done: 'success',
  stopped: 'warning',
  signIn: 'warning',
  failed: 'error',
};
