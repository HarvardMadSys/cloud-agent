import { StatusText, type StatusTone } from '@/components/ui/StatusText';

const TONES: Record<string, StatusTone> = {
  succeeded: 'success',
  failed: 'error',
  running: 'info',
  queued: 'neutral',
  cancelled: 'neutral',
};

/** What the console calls the states that the API has another word for. */
const WORDS: Record<string, string> = { succeeded: 'Done', queued: 'Waiting' };

/** A task's or a turn's state: the word, with a dot in front that repeats it in colour. */
export function RunStatus({ state }: { state: string }) {
  return (
    <StatusText tone={TONES[state] ?? 'neutral'}>
      <span className="whitespace-nowrap capitalize">{WORDS[state] ?? state}</span>
    </StatusText>
  );
}
