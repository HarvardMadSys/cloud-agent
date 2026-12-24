import toast from 'react-hot-toast';

import type { cancelAgentJob } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import { isActiveJobState } from '../conversationJob';

/**
 * Say so when the turn had ended before its Stop arrived: the message that waited behind it is the
 * next turn by then, and goes on. A toast, since the page moves to that turn.
 */
export function sayIfTooLate(
  answer: Awaited<ReturnType<typeof cancelAgentJob>>,
  t: Translator,
): void {
  if (!isActiveJobState(answer.state) && !answer.cancel_requested) {
    toast(t('conversationPage.stopTooLate'));
  }
}
