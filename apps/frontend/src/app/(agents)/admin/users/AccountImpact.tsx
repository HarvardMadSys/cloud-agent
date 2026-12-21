'use client';
// What withdrawing access, suspending, closing or erasing an account would
// reach, counted when its confirmation opens (GET /v1/admin/accounts/{id}/impact).
// Every count shows, a zero as "No running turns", so the administrator sees
// that it was checked. Erasing lists what its own checks refuse on, marked,
// and what it settles.
import { useEffect, useState } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import type { AccountAction } from '@/lib/api/accounts';
import { getAccountImpact, type AccountImpact } from '@/lib/api/accountAdmin';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { getErrorMessage } from '@/lib/utils/errors';

/** The actions that end the account's access, whose confirmation shows what that stops. */
export const ENDS_ACCESS: ReadonlySet<AccountAction> = new Set(['revoke', 'suspend', 'delete']);

/** One counted line: its words for none, one and any other number, and its count. */
interface Count {
  none: TranslationKey;
  one: TranslationKey;
  other: TranslationKey;
  count: (impact: AccountImpact) => number;
  /** A count above zero refuses erasure until it is settled. */
  blocks?: boolean;
}

/** A key whose dictionary also has its `…None` and `…One` forms. */
type CountedKey = {
  [K in TranslationKey]: `${K}None` extends TranslationKey
    ? `${K}One` extends TranslationKey
      ? K
      : never
    : never;
}[TranslationKey];

function counted(
  key: CountedKey,
  count: (impact: AccountImpact) => number,
  blocks?: boolean,
): Count {
  // The type above guarantees both forms are in the dictionary.
  return {
    none: `${key}None` as TranslationKey,
    one: `${key}One` as TranslationKey,
    other: key,
    count,
    blocks,
  };
}

const ENDING: Count[] = [
  counted('adminAccounts.impact.running', (i) => i.running_turns),
  counted('adminAccounts.impact.queued', (i) => i.queued_turns),
  counted('adminAccounts.impact.sandboxes', (i) => i.live_sandboxes),
  counted('adminAccounts.impact.environment', (i) => i.environment_runs + i.environment_actions),
  counted('adminAccounts.impact.waiting', (i) => i.waiting_messages),
  counted('adminAccounts.impact.goals', (i) => i.active_goals),
];
/** Suspending and closing end its sign-ins; withdrawing access does not. */
const SIGN_OUT = counted('adminAccounts.impact.sessions', (i) => i.sessions);
const TEAMS: Count[] = [
  counted('adminAccounts.impact.teamsAlone', (i) => i.teams_alone),
  counted('adminAccounts.impact.teamsShared', (i) => i.teams_shared),
];
const ERASING: Count[] = [
  counted('adminAccounts.impact.erase.sandboxes', (i) => i.sandboxes, true),
  counted('adminAccounts.impact.erase.hosts', (i) => i.unsettled_environment_runs, true),
  counted('adminAccounts.impact.erase.shared', (i) => i.teams_shared, true),
  counted('adminAccounts.impact.erase.alone', (i) => i.teams_alone),
  counted('adminAccounts.impact.erase.environments', (i) => i.team_environments),
  counted('adminAccounts.impact.erase.archives', (i) => i.retained_archives),
];

interface Line {
  text: string;
  blocks: boolean;
}

function line(t: Translator, impact: AccountImpact, entry: Count): Line {
  const count = entry.count(impact);
  const key = count === 0 ? entry.none : count === 1 ? entry.one : entry.other;
  return { text: t(key, { count }), blocks: !!entry.blocks && count > 0 };
}

/** Erasure waits for the account's work: its turns, then the termination pass. */
function workLine(t: Translator, impact: AccountImpact): Line {
  const turns = impact.running_turns + impact.queued_turns;
  if (turns > 0)
    return {
      text: t(
        turns === 1 ? 'adminAccounts.impact.erase.workOne' : 'adminAccounts.impact.erase.work',
        { count: turns },
      ),
      blocks: true,
    };
  if (impact.termination_open || impact.resident_chats > 0)
    return { text: t('adminAccounts.impact.erase.workStopping'), blocks: true };
  return { text: t('adminAccounts.impact.erase.workNone'), blocks: false };
}

/** The lines for `action` (an access-ending action), or for erasing. */
export function impactLines(
  t: Translator,
  impact: AccountImpact,
  action: AccountAction | 'erase',
): Line[] {
  if (action === 'erase')
    return [workLine(t, impact), ...ERASING.map((entry) => line(t, impact, entry))];
  const ending = action === 'revoke' ? ENDING : [...ENDING, SIGN_OUT];
  return [...ending, ...TEAMS].map((entry) => line(t, impact, entry));
}

/**
 * The account's impact, read once each time `active` turns on or `version`
 * changes; `null` until it is read, and while it is not active.
 */
export function useAccountImpact(accountId: string, active: boolean, version = 0) {
  const [impact, setImpact] = useState<AccountImpact | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    setError(null);
    getAccountImpact(accountId, controller.signal)
      .then(setImpact)
      .catch((cause: unknown) => {
        if (!controller.signal.aborted) setError(getErrorMessage(cause));
      });
    return () => {
      controller.abort();
      setImpact(null);
    };
  }, [accountId, active, version]);
  return { impact, error, loading: active && !impact && !error };
}

/** The counted lines for `action`, or that they are being counted or could not be. */
export function ImpactList({
  impact,
  error,
  action,
}: {
  impact: AccountImpact | null;
  error: string | null;
  action: AccountAction | 'erase';
}) {
  const t = useT();
  if (error)
    return (
      <p className="text-sm text-status-error">
        {t('adminAccounts.impact.failed', { message: error })}
      </p>
    );
  if (!impact)
    return (
      <p role="status" className="text-sm text-muted">
        {t('adminAccounts.impact.loading')}
      </p>
    );
  const title = t('adminAccounts.impact.title');
  return (
    <div className="space-y-1">
      <p className="text-xs font-medium text-muted">{title}</p>
      <ul aria-label={title} className="list-disc space-y-0.5 pl-5 text-sm">
        {impactLines(t, impact, action).map(({ text, blocks }) => (
          <li key={text} className={blocks ? 'font-medium text-status-warning' : undefined}>
            {text}
          </li>
        ))}
      </ul>
    </div>
  );
}
