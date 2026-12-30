import { LiveDot } from '@/components/ui/LiveDot';
import type { TranslationKey } from '@/lib/i18n/translate';
import { ReasoningMark } from './ReasoningMark';

/**
 * The mark beside what the agent does now: reasoning's own while it thinks, and otherwise a dot, in
 * the blue of everything under way. Either stands in the middle of the place it is given.
 */
export function LiveMark({ said }: { said?: TranslationKey }) {
  if (said === 'liveStatus.waiting') {
    return <ReasoningMark thinking className="ui-icon-in text-accent" />;
  }
  return <LiveDot />;
}
