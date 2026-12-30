// The settings of which one has to have more than another. What does not fit is said at the one
// that was changed, with the value of the other. The control plane checks the same as it saves.
import type {
  Change,
  SettingField,
  ValueReader,
  ValueRef,
} from '@/components/features/admin/values/types';
import { idOf, valueInLine } from '@/components/features/admin/values/words';

export interface Order {
  more: ValueRef;
  less: ValueRef;
  /** They may have the same too. */
  orAsMuch?: boolean;
}

/** `named` is where the keys of a renewal policy are: those of auto-scaling, or of one lease. */
export function renewalOrders(named: (key: string) => ValueRef): Order[] {
  const ask = named('renew_before_seconds');
  const sandboxes = named('stop_new_groups_before_seconds');
  return [
    { more: named('extend_to_horizon_seconds'), less: ask },
    { more: ask, less: sandboxes },
    { more: sandboxes, less: named('stop_claims_before_seconds'), orAsMuch: true },
  ];
}

/** As `tests/unit/test_web_words.py` finds them in the pages of the control plane. */
const APPLICATION: [less: string, more: string][] = [
  ['goals.arm_after_seconds', 'goals.stalled_after_seconds'],
  ['attachments.max_file_bytes', 'attachments.max_total_bytes'],
  ['attachments.max_total_bytes', 'attachments.max_user_bytes'],
  ['skills.max_skill_bytes', 'skills.max_selection_bytes'],
  ['goals.wakeup_backoff_seconds', 'goals.wakeup_backoff_max_seconds'],
];
const ofApplication = (key: string): ValueRef => ({ document: 'application', key });
export const APPLICATION_ORDERS: Order[] = APPLICATION.map(([less, more]) => ({
  more: ofApplication(more),
  less: ofApplication(less),
  orAsMuch: true,
}));

const TIMES = new Set(['seconds', 'minutes', 'hours', 'days']);

/** `Must be shorter than Ask before the end, which is 4 hours.` */
function inWords(other: SettingField, value: number, { mustBe, orAsMuch }: Side): string {
  const [more, less] = TIMES.has(other.unit ?? '') ? ['longer', 'shorter'] : ['more', 'less'];
  const [wanted, refused] = mustBe === 'more' ? [more, less] : [less, more];
  const rule = orAsMuch ? `not be ${refused}` : `be ${wanted}`;
  return `Must ${rule} than ${other.label}, which is ${valueInLine(other, value)}.`;
}
interface Side {
  mustBe: 'more' | 'less';
  orAsMuch?: boolean;
}

/** At each changed setting that does not fit, by its `idOf`, the one nearest to its value. */
export function outOfOrder(
  orders: Order[],
  changes: Change[],
  fields: SettingField[],
  valueOf: ValueReader,
): Record<string, string> {
  const changed = new Set(changes.map(idOf));
  const nearest = new Map<string, { apart: number; message: string }>();
  for (const { more, less, orAsMuch } of orders) {
    const [high, low] = [Number(valueOf(more)), Number(valueOf(less))];
    const crossed = orAsMuch ? high < low : high <= low;
    if (!crossed) continue;
    const say = (at: ValueRef, other: ValueRef, value: number, mustBe: Side['mustBe']) => {
      const field = fields.find((one) => idOf(one) === idOf(other));
      const apart = low - high;
      if (!field || !changed.has(idOf(at)) || (nearest.get(idOf(at))?.apart ?? Infinity) <= apart)
        return;
      nearest.set(idOf(at), { apart, message: inWords(field, value, { mustBe, orAsMuch }) });
    };
    say(more, less, low, 'more');
    say(less, more, high, 'less');
  }
  return Object.fromEntries([...nearest].map(([id, { message }]) => [id, message]));
}
