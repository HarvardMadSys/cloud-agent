import { StatusText } from '@/components/ui/StatusText';
import type { AdminStartup, StartupState } from '@/lib/api/adminStartups';

import { milliseconds } from '../present';
import { STATE_NAMES, STATE_NOTES, STATE_TONES } from './startupNames';

/** How a startup stands. One that ended well is quiet. */
export function StartupResult({ state }: { state: StartupState }) {
  const word = <span title={STATE_NOTES[state]}>{STATE_NAMES[state]}</span>;
  if (state === 'done') return <span className="text-secondary">{word}</span>;
  return <StatusText tone={STATE_TONES[state]}>{word}</StatusText>;
}

export function StartupDuration({ of }: { of: Pick<AdminStartup, 'duration_ms'> }) {
  const { display, exact } = milliseconds(of.duration_ms);
  return (
    <span className="whitespace-nowrap" title={exact ?? 'It has no end.'}>
      {display}
    </span>
  );
}
