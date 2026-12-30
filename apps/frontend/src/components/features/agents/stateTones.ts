import type { StateTone } from '@/design/colors/states';
import type { RunState } from './runState';

/**
 * The colour of a run's state in the task header's status pill: its dot, and the ground under it.
 * A sidebar row's mark takes the same colours (`StatusGlyph`).
 */
export const RUN_STATE_TONES: Record<RunState, StateTone> = {
  queued: 'quiet',
  settingUp: 'live',
  signInWait: 'warning',
  starting: 'live',
  awaitingFirst: 'live',
  thinking: 'live',
  retrying: 'quiet',
  runningTool: 'live',
  answerWait: 'warning',
  finishing: 'live',
  stopping: 'quiet',
  done: 'success',
  stopped: 'quiet',
  signIn: 'warning',
  failed: 'error',
};
