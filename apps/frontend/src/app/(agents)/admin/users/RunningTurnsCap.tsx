'use client';
// How many turns one account may run at once: the deployment's default, no
// limit, or a number of its own. A lower number stops nothing that runs.
import { useId, useState } from 'react';
import { FIELD_HINT } from '@/components/ui/FormField';
import { useT } from '@/components/providers/LocaleProvider';
import { Select } from '@/components/ui/Select';
import { saveRunningTurns } from '@/lib/api/accountAdmin';
import type { AccountEntry, RunningTurns, RunningTurnsMode } from '@/lib/api/accounts';
import { getErrorMessage } from '@/lib/utils/errors';
import { Section } from '@/components/ui/Section';
import { FORM_ACTIONS, Notice } from '../console';

/** As the control plane accepts. */
const MAX_LIMIT = 10_000;

/** The number typed, or null when it is not one the control plane accepts. */
function wholeLimit(typed: string): number | null {
  const value = /^\d+$/.test(typed.trim()) ? Number(typed) : 0;
  return value >= 1 && value <= MAX_LIMIT ? value : null;
}

export function RunningTurnsCap({
  account,
  onSaved,
}: {
  account: AccountEntry;
  onSaved: () => void;
}) {
  if (!account.running_turns || account.erased_at) return null;
  // Remounted at each version, so the form shows what was last saved.
  return (
    <CapForm
      key={`${account.id}:${account.waitlist.version}`}
      account={account}
      saved={account.running_turns}
      onSaved={onSaved}
    />
  );
}

function CapForm({
  account,
  saved,
  onSaved,
}: {
  account: AccountEntry;
  saved: RunningTurns;
  onSaved: () => void;
}) {
  const t = useT();
  const id = useId();
  const [mode, setMode] = useState<RunningTurnsMode>(saved.mode);
  const [typed, setTyped] = useState(saved.limit === null ? '' : String(saved.limit));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const limit = wholeLimit(typed);
  const changed = mode !== saved.mode || (mode === 'limited' && limit !== saved.limit);
  const ready = changed && (mode !== 'limited' || limit !== null);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      if (mode !== 'limited') await saveRunningTurns(account, { mode });
      else if (limit !== null) await saveRunningTurns(account, { mode, limit });
      onSaved();
    } catch (cause) {
      setError(getErrorMessage(cause));
    } finally {
      setBusy(false);
    }
  }

  return (
    // The section's heading is the field's label, so the limit is named once.
    <Section
      id={`${id}-heading`}
      title={
        <label id={`${id}-label`} htmlFor={`${id}-mode`}>
          {t('adminAccounts.runningTurns.label')}
        </label>
      }
    >
      <div className="flex flex-wrap gap-2 pt-1">
        <Select
          id={`${id}-mode`}
          className="ui-input min-w-[12rem] flex-1"
          aria-labelledby={`${id}-label`}
          aria-describedby={`${id}-hint`}
          value={mode}
          onValueChange={setMode}
          options={[
            {
              value: 'default',
              label:
                saved.default_limit === null
                  ? t('adminAccounts.runningTurns.defaultUnlimited')
                  : t('adminAccounts.runningTurns.default', { limit: saved.default_limit }),
            },
            { value: 'unlimited', label: t('adminAccounts.runningTurns.unlimited') },
            { value: 'limited', label: t('adminAccounts.runningTurns.limited') },
          ]}
        />
        {mode === 'limited' && (
          <input
            type="number"
            className="ui-input w-28"
            min={1}
            max={MAX_LIMIT}
            step={1}
            aria-label={t('adminAccounts.runningTurns.limit')}
            aria-invalid={typed !== '' && limit === null}
            aria-describedby={`${id}-hint`}
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
          />
        )}
      </div>
      <p id={`${id}-hint`} className={`mt-2 ${FIELD_HINT}`}>
        {mode === 'limited' && typed !== '' && limit === null
          ? t('adminAccounts.runningTurns.range', { max: MAX_LIMIT })
          : t('adminAccounts.runningTurns.hint')}
      </p>
      {error && <Notice error>{error}</Notice>}
      <div className={FORM_ACTIONS}>
        <button
          className="ui-button ui-button-secondary"
          disabled={busy || !ready}
          onClick={() => void save()}
        >
          {t('adminAccounts.runningTurns.save')}
        </button>
      </div>
    </Section>
  );
}
