import { Status, type StatusTone } from '../console';

const TONES: Record<string, StatusTone> = {
  succeeded: 'good',
  failed: 'bad',
  running: 'active',
  queued: 'off',
  cancelled: 'off',
};

/**
 * A session's or a turn's state in a list: the word, with a dot in front that
 * repeats it in colour. The word is the API's own, shown with a capital.
 */
export function RunStatus({ state }: { state: string }) {
  return (
    <Status tone={TONES[state] ?? 'off'}>
      <span className="capitalize">{state}</span>
    </Status>
  );
}
