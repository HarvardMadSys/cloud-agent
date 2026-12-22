import type {
  AdminSettingDefinition,
  AdminSettingValue,
  AgentAdminSettings,
} from '@/lib/api/adminSettings';

import type { SaveRefusal } from './ApplicationSettings';

export type Changes = Record<string, AdminSettingValue | null>;
// `snapshot` is what the review shows as current. The review applies only at that snapshot's
// revision, so another admin's later save is never overwritten unseen.
export type Review = {
  changes: Changes;
  reset?: AdminSettingDefinition;
  snapshot: AgentAdminSettings;
};
/** A refused save, with the review whose Apply it answered. */
export type Refused = SaveRefusal & { review: Review };

/** One field's default, or the group's drafts. A group keeps the last refusal of each. */
function subject(review: Review): string {
  return review.reset?.key ?? '';
}

function keep(refusals: Refused[], answered: (refusal: Refused) => boolean): Refused[] {
  const kept = refusals.filter((refusal) => !answered(refusal));
  return kept.length === refusals.length ? refusals : kept;
}

/** Applying `review` asks again what its last refusal refused. */
export function withoutRefusalOf(refusals: Refused[], review: Review): Refused[] {
  return keep(refusals, (refusal) => subject(refusal.review) === subject(review));
}

export function withRefusal(refusals: Refused[], refused: Refused): Refused[] {
  return [...withoutRefusalOf(refusals, refused.review), refused];
}

/**
 * An edit of `key` answers a refusal that names the field, or of a reset of it, and a refused save
 * of the group's drafts that named no field.
 */
export function afterEdit(refusals: Refused[], key: string): Refused[] {
  return keep(
    refusals,
    ({ setting, review }) =>
      setting === key || (review.reset ? review.reset.key === key : !setting),
  );
}

/**
 * A restored default also drops the field's draft, so it answers a refusal that names the field,
 * and one of the group's drafts once none of its changes is still drafted. `drafted` holds the
 * fields that had a draft when the reset was applied.
 */
export function afterReset(
  refusals: Refused[],
  key: string,
  drafted: ReadonlySet<string>,
): Refused[] {
  const left = (field: string) => field !== key && drafted.has(field);
  return keep(
    refusals,
    ({ setting, review }) =>
      setting === key ||
      review.reset?.key === key ||
      (!review.reset && !Object.keys(review.changes).some(left)),
  );
}

/**
 * Says each refusal once: in the review it answered while that is open, else at the field the
 * server named, or above the group's actions. Refusals at one field are said together.
 */
export function placeRefusals(
  errors: Record<string, string>,
  refusals: Refused[],
  review: Review | null,
): {
  reviewRefusal: string | null;
  fieldErrors: Record<string, string>;
  groupRefusals: { key: string; message: string }[];
} {
  let reviewRefusal: string | null = null;
  const atFields: Record<string, string[]> = {};
  const groupRefusals: { key: string; message: string }[] = [];
  for (const refusal of refusals) {
    if (refusal.review === review) reviewRefusal = refusal.message;
    else if (refusal.setting) (atFields[refusal.setting] ??= []).push(refusal.message);
    else groupRefusals.push({ key: subject(refusal.review), message: refusal.message });
  }
  const fieldErrors = { ...errors };
  for (const [setting, messages] of Object.entries(atFields)) {
    fieldErrors[setting] = messages.join('\n');
  }
  return { reviewRefusal, fieldErrors, groupRefusals };
}
