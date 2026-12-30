'use client';
// One account in full, as its row opens it under the row in People and as its
// own page shows it: who it is and how it came in (with the other accounts
// that have an applicant's name), the decision to take, the administrator's
// notes, its own cap on running turns, and its sign-in and audit history.
import { useId } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import type { ErasureResult } from '@/lib/api/accountAdmin';
import { Section } from '@/components/ui/Section';
import { DETAIL_COLUMN } from '../console';
import { ActionEditor } from './AccountActions';
import { AccountNotes, SignInHistory } from './AccountDetails';
import { RunningTurnsCap } from './RunningTurnsCap';
import { SameNameNotice } from './SameNameNotice';
import { AccountFacts } from './AccountFacts';

export function AccountPanel({
  account,
  onClose,
  onDone,
  onErased,
  onSaved,
}: {
  account: AccountEntry;
  /** Close: the row folds up, the page returns to People. */
  onClose: () => void;
  /** After an action applied; the account is read again. */
  onDone: () => void;
  /** Where an erasure's result goes; the account is read again after it. */
  onErased: (result: ErasureResult) => void;
  /** After the notes or the cap on running turns were saved. */
  onSaved: () => void;
}) {
  const t = useT();
  const factsId = useId();
  return (
    <div className="grid gap-x-12 gap-y-9 lg:grid-cols-2">
      <div className={DETAIL_COLUMN}>
        <SameNameNotice account={account} />
        <Section id={factsId} title={t('adminAccounts.heading.details')}>
          <AccountFacts account={account} />
        </Section>
        <ActionEditor
          key={`${account.id}:${account.waitlist.version}`}
          account={account}
          onCancel={onClose}
          onErased={onErased}
          onDone={onDone}
        />
      </div>
      <div className={DETAIL_COLUMN}>
        <AccountNotes account={account} onSaved={onSaved} />
        <RunningTurnsCap account={account} onSaved={onSaved} />
        <SignInHistory account={account} />
      </div>
    </div>
  );
}
