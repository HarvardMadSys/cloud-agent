'use client';
// One account in full, as its row opens it under the row in People and as its
// own page shows it: who it is and how it came in (with the other accounts
// that have an applicant's name), the decision to take, the administrator's
// notes, its own cap on running turns, and its sign-in and audit history.
import type { AccountEntry } from '@/lib/api/accounts';
import type { ErasureResult } from '@/lib/api/accountAdmin';
import { ActionEditor } from './AccountActions';
import { AccountNotes, SignInHistory } from './AccountDetails';
import { RunningTurnsCap } from './RunningTurnsCap';
import { SameNameNotice } from './SameNameNotice';
import { AccountFacts } from './UserTable';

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
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <div className="min-w-0 space-y-4">
        <SameNameNotice account={account} />
        <div className="rounded-lg border border-border bg-surface p-4">
          <AccountFacts account={account} />
        </div>
        <ActionEditor
          key={`${account.id}:${account.waitlist.version}`}
          account={account}
          onCancel={onClose}
          onErased={onErased}
          onDone={onDone}
        />
      </div>
      <div className="min-w-0 space-y-3 self-start rounded-lg border border-border bg-surface p-4">
        <AccountNotes account={account} onSaved={onSaved} />
        <RunningTurnsCap account={account} onSaved={onSaved} />
        <SignInHistory account={account} />
      </div>
    </div>
  );
}
