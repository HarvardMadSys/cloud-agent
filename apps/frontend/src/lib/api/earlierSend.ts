import { APIError } from '@/lib/utils/errors';
import type { ThreadMessageRequest, ThreadMessageResultApi } from './pendingMessages';

/** Whether a message runs on what `request` names; what `request` leaves out is not compared. */
function runsAsAsked({ pending, job }: ThreadMessageResultApi, request: ThreadMessageRequest) {
  const { model, model_connection_id, reasoning_effort, skill_ids } = request;
  const made = pending ?? job;
  if (!made) return false;
  const level = pending ? pending.reasoning_effort : (job?.reasoning_effort ?? 'auto');
  const skills = pending ? pending.skill_ids : job?.skills?.map((skill) => skill.id);
  const ids = (list?: readonly number[] | null) => list && [...list].sort((a, b) => a - b).join();
  return (
    (model == null ||
      (made.model === model &&
        (made.model_connection_id ?? null) === (model_connection_id ?? null))) &&
    (reasoning_effort == null || level === reasoning_effort) &&
    (skill_ids == null || ids(skills) === ids(skill_ids))
  );
}

/**
 * The message an earlier send with a lost answer made, from a `409 idempotency_conflict`; `null`
 * if that was another one. One that runs on other choices is `message_already_arrived`: this
 * request has not been sent, and the next one is a new message.
 */
export async function readEarlierSend(
  conflict: Response,
  request: ThreadMessageRequest,
): Promise<(() => ThreadMessageResultApi) | null> {
  const body = (await conflict.json()) as {
    detail?: { error?: { made?: ThreadMessageResultApi } };
  };
  const made = body.detail?.error?.made;
  if (!made) return null;
  return () => {
    if (runsAsAsked(made, request)) return made;
    throw new APIError('message_already_arrived', 'This message had already arrived.', 409, {
      made,
    });
  };
}
