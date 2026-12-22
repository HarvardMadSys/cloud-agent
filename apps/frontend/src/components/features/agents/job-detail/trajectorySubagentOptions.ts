import type { Translator } from '@/lib/i18n/translate';
import { activityTitle } from '../conversation/ToolActivityDetails';
import { turnActivityOverview } from '../conversation/activityOverview';
import type { ConversationTurnDescription } from '../conversation/conversationTurnNavigation';

type Turn = Pick<ConversationTurnDescription, 'jobId' | 'displayNo' | 'events'>;

/** Every turn's subagents, in turn order, as options of the "Show steps from" picker. */
export function trajectorySubagentOptions(
  turns: Turn[],
  t: Translator,
): { value: string; label: string }[] {
  return turns.flatMap((turn) =>
    turnActivityOverview(turn.events).subagents.map((agent) => ({
      value: JSON.stringify([turn.jobId, agent.key]),
      label: `${t('turnNavigation.turn', { turn: turn.displayNo })} · ${
        agent.activity.description ?? activityTitle(t, agent.activity.title)
      }`,
    })),
  );
}
