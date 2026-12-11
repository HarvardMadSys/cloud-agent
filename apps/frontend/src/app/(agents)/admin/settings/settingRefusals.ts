import type {
  AdminSettingDefinition,
  AdminSettingValue,
  AgentAdminSettings,
} from '@/lib/api/adminSettings';

import type { SaveRefusal } from './ApplicationSettings';

export type Changes = Record<string, AdminSettingValue | null>;
// `snapshot` is what the review shows as current. It applies only at that
// snapshot's revision, so another admin's later save is never overwritten unseen.
export type Review = {
  changes: Changes;
  reset?: AdminSettingDefinition;
  snapshot: AgentAdminSettings;
};
/** A refused save, with the review whose Apply it answered. */
export type Refused = SaveRefusal & { review: Review };

/**
 * What a review saves: one field's default, or the group's drafts. A group
 * keeps the last refusal of each, so no refusal takes the place of another.
 */
function subject(review: Review): string {
  return review.reset?.key ?? '';
}

/** `refusals` without the ones `answered` picks, or `refusals` itself when it picks none. */
function keep(refusals: Refused[], answered: (refusal: Refused) => boolean): Refused[] {
  const kept = refusals.filter((refusal) => !answered(refusal));
  return kept.length === refusals.length ? refusals : kept;
}

/** Applying `review` asks again what its last refusal refused, and the answer replaces it. */
export function withoutRefusalOf(refusals: Refused[], review: Review): Refused[] {
  return keep(refusals, (refusal) => subject(refusal.review) === subject(review));
}

/** The refusals once the server refused `refused`, in place of its subject's last one. */
export function withRefusal(refusals: Refused[], refused: Refused): Refused[] {
  return [...withoutRefusalOf(refusals, refused.review), refused];
}

/**
 * An edit of `key` answers a refusal that names the field, or of a reset of
 * it, and a refused save of the group's drafts that named no field.
 */
export function afterEdit(refusals: Refused[], key: string): Refused[] {
  return keep(
    refusals,
    ({ setting, review }) =>
      setting === key || (review.reset ? review.reset.key === key : !setting),
  );
}

/**
 * A restored default of `key`, which also drops that field's draft, answers a
 * refusal that names the field, and a refused save of the group's drafts once
 * none of its changes is a draft any more. `drafted` holds the fields that had
 * one when the reset was applied.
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
 * Where each refusal is said, once: in the review it answered while that is
 * open, else at the field the server named, or above the group's actions when
 * it named none of them. Another review open meanwhile moves none of them, so
 * none is said again when it closes. Refusals at one field are said together,
 * one per line; above the group, each is an alert of its own.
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
