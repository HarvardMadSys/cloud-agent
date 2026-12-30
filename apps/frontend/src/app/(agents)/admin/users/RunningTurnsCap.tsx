'use client';
// How many turns one account may run at once: the deployment's default, no
// limit, or a number of its own. A lower number stops nothing that runs.
import { useId, useState } from 'react';
import { FIELD_HINT } from '@/components/ui/FormField';
import { useT } from '@/components/providers/LocaleProvider';
import { Select } from '@/components/ui/Select';
import { saveRunningTurns } from '@/lib/api/accountAdmin';
import type { AccountEntry, RunningTurns, RunningTurnsMode } from '@/lib/api/accounts';
import { useAction } from '@/lib/useAction';
import { Section } from '@/components/ui/Section';
import { FORM_ACTIONS, Notice } from '../console';
import { useTellUnsaved, type TellUnsaved } from './unsaved';

/** As the control plane accepts. */
const MAX_LIMIT = 10_000;

/** The number typed, or null when it is not one the control plane accepts. */
function wholeLimit(typed: string): number | null {
  const value = /^\d+$/.test(typed.trim()) ? Number(typed) : 0;
  return value >= 1 && value <= MAX_LIMIT ? value : null;
}

export function RunningTurnsCap({
  account,
  ...form
}: {
  account: AccountEntry;
  onSaved: () => void;
  tellUnsaved: TellUnsaved;
}) {
  const saved = account.running_turns;
  if (!saved || account.erased_at) return null;
  // Remounted at each limit, so the form shows what was last saved. Another change of the account,
  // such as a decision, leaves what is entered.
  return (
    <CapForm
      key={`${account.id}:${saved.mode}:${saved.limit}`}
      account={account}
      saved={saved}
      {...form}
    />
  );
}

function CapForm({
  account,
  saved,
  onSaved,
  tellUnsaved,
}: {
  account: AccountEntry;
  saved: RunningTurns;
  onSaved: () => void;
  tellUnsaved: TellUnsaved;
}) {
  const t = useT();
  const id = useId();
  const [mode, setMode] = useState<RunningTurnsMode>(saved.mode);
  const [typed, setTyped] = useState(saved.limit === null ? '' : String(saved.limit));
  const { busy, error, run } = useAction();
  const limit = wholeLimit(typed);
  const changed = mode !== saved.mode || (mode === 'limited' && limit !== saved.limit);
  useTellUnsaved(tellUnsaved, 'adminAccounts.runningTurns.label', changed);
  const outOfRange = mode === 'limited' && typed !== '' && limit === null;
  const ready = changed && (mode !== 'limited' || limit !== null);

  async function save() {
    if (mode !== 'limited') await saveRunningTurns(account, { mode });
    else if (limit !== null) await saveRunningTurns(account, { mode, limit });
    onSaved();
  }

  return (
    // The section's heading names the field, so the limit is named once.
    <Section
      id={`${id}-heading`}
      title={t('adminAccounts.runningTurns.label')}
      about={t('adminAccounts.runningTurns.about')}
    >
      <div className="flex flex-wrap gap-2 pt-1">
        <Select
          className="ui-input min-w-[12rem] flex-1"
          aria-labelledby={`${id}-heading`}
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
            aria-invalid={outOfRange}
            aria-describedby={outOfRange ? `${id}-range` : undefined}
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
          />
        )}
      </div>
      {outOfRange && (
        <p id={`${id}-range`} className={`mt-2 ${FIELD_HINT}`}>
          {t('adminAccounts.runningTurns.range', { max: MAX_LIMIT })}
        </p>
      )}
      {error && <Notice error>{error}</Notice>}
      <div className={FORM_ACTIONS}>
        <button
          className="ui-button ui-button-secondary ui-button-held"
          disabled={!ready}
          aria-disabled={busy}
          onClick={() => void run(save)}
        >
          {t('adminAccounts.runningTurns.save')}
        </button>
      </div>
    </Section>
  );
}
