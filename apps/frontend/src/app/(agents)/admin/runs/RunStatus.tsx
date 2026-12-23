import { StatusText, type StatusTone } from '@/components/ui/StatusText';

const TONES: Record<string, StatusTone> = {
  succeeded: 'success',
  failed: 'error',
  running: 'info',
  queued: 'neutral',
  cancelled: 'neutral',
};

/**
 * A session's or a turn's state in a list: the word, with a dot in front that
 * repeats it in colour. The word is the API's own, shown with a capital.
 */
export function RunStatus({ state }: { state: string }) {
  return (
    <StatusText tone={TONES[state] ?? 'neutral'}>
      <span className="capitalize">{state}</span>
    </StatusText>
  );
}
