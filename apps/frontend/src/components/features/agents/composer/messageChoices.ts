import type {
  PendingMessageApi,
  ThreadMessageRequest,
  ThreadMessageResultApi,
} from '@/lib/api/pendingMessages';
import { listSkills, type SelectedSkillApi } from '@/lib/api/skills';
import type { Translator } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { AUTO_EFFORT, effortLabel } from '@/components/features/agents/models/effort';
import { modelRequest, type ModelChoice } from './modelSource';

/**
 * The model, source and reasoning level a composer's message is sent with: all of what it shows.
 * The server fills a field left out from the turn that ran just before the message, which can be
 * one that this tab has not seen.
 */
export function messageModel(
  choice: ModelChoice,
  effort: string,
): Pick<ThreadMessageRequest, 'model' | 'model_connection_id' | 'reasoning_effort'> {
  return {
    ...(choice.model ? modelRequest(choice) : {}),
    reasoning_effort: effort || AUTO_EFFORT,
  };
}

/** Whether two selections name the same skills, in any order. */
export function sameSkills(a: readonly number[], b: readonly number[]): boolean {
  const ids = (selection: readonly number[]) => [...new Set(selection)].sort().join();
  return ids(a) === ids(b);
}

/**
 * The skills a message is sent with: the owner's pick, or those the composer shows when a waiting
 * message names others, which this one would inherit. Left out otherwise: an inherited skill is
 * kept as it was, also when its owner has deleted it since. One that is gone cannot be named, and
 * the server would refuse the message, so it is dropped.
 */
export async function messageSkills(
  chosen: readonly SelectedSkillApi[] | null,
  shown: readonly SelectedSkillApi[],
  waiting: readonly Pick<PendingMessageApi, 'skill_ids'>[],
): Promise<Pick<ThreadMessageRequest, 'skill_ids'>> {
  const ids = (chosen ?? shown).map((skill) => skill.id);
  if (chosen !== null) return { skill_ids: ids };
  const others = waiting.some(
    ({ skill_ids: named }) => named != null && named.join() !== ids.join(),
  );
  if (!others) return {};
  if (!ids.length) return { skill_ids: [] };
  const library = await listSkills().catch(() => null);
  const kept = library && new Set(library.map((skill) => skill.id));
  return { skill_ids: kept ? ids.filter((id) => kept.has(id)) : ids };
}

/** What to say of a send whose message had already arrived with other choices; `null` of others. */
export function alreadyArrivedText(cause: unknown, t: Translator): string | null {
  if (!(cause instanceof APIError) || cause.code !== 'message_already_arrived') return null;
  const made = cause.details?.made as ThreadMessageResultApi | undefined;
  const { model, reasoning_effort: level } = made?.pending ?? made?.job ?? {};
  if (!model) return t('transcript.alreadyArrived');
  const setup = level && level !== AUTO_EFFORT ? `${model} · ${effortLabel(level, t)}` : model;
  return t('transcript.alreadyArrivedOn', { setup });
}
