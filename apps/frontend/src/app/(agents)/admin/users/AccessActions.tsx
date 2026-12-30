'use client';
// The actions on one account, at the head of its page. For an application that waits, Decline and
// Approve access; for any other account one menu. Each asks once more before it applies.
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useT } from '@/components/providers/LocaleProvider';
import { Button } from '@/components/ui/Button';
import { MenuButton } from '@/components/ui/MenuButton';
import { RowMenu, type RowMenuItem } from '@/components/ui/RowMenu';
import type { AccountAction, AccountEntry } from '@/lib/api/accounts';
import type { ErasureResult } from '@/lib/api/accountAdmin';
import { DecisionDialog } from './DecisionDialog';
import { actionsFor, LABELS, mayErase, toDecide } from './decisions';
import { EraseDialog } from './Erasure';
import { accountLabel } from './naming';

export function AccessActions({
  account,
  own,
  place,
  onDone,
  onChanged,
  onErased,
  onClosed,
}: {
  account: AccountEntry;
  /** It is the one of the administrator who looks at it. */
  own: boolean;
  /**
   * Where the buttons stand, null until that is there; without it, right here. They may move from
   * one place to another while a question is open, which keeps what is typed into it.
   */
  place?: HTMLElement | null;
  onDone: (action: AccountAction) => void;
  /** The account, or what erasing it waits for, is not as it was: it is to be read again. */
  onChanged: () => void;
  onErased: (result: ErasureResult) => void;
  /** The question is closed, and has given the focus back to its button if that is still there. */
  onClosed: () => void;
}) {
  const t = useT();
  // The account as it was when the question was asked, whatever is read while it is open.
  const [asked, setAsked] = useState<{ account: AccountEntry; action: AccountAction | 'erase' }>();
  const ask = (action: AccountAction | 'erase') => setAsked({ account, action });
  const close = () => setAsked(undefined);
  const closed = useRef(onClosed);
  useEffect(() => {
    closed.current = onClosed;
  });
  useEffect(() => {
    if (!asked) return undefined;
    return () => closed.current();
  }, [asked]);
  const actions = actionsFor(account, own);
  const deciding = toDecide(account);
  const items: RowMenuItem[] = actions
    .filter((action) => !deciding || (action !== 'approve' && action !== 'reject'))
    .map((action) => ({
      label: t(LABELS[action]),
      onSelect: () => ask(action),
      destructive: action === 'delete',
      separated: action === 'delete',
    }));
  if (mayErase(account))
    items.push({
      label: t('adminAccounts.erase.title'),
      onSelect: () => ask('erase'),
      destructive: true,
      separated: true,
    });
  const buttons = (
    <>
      {deciding && (
        <>
          {actions.includes('reject') && (
            <Button className="max-[480px]:flex-1" onClick={() => ask('reject')}>
              {t('adminAccounts.many.reject')}
            </Button>
          )}
          {actions.includes('approve') && (
            <Button look="primary" className="max-[480px]:flex-1" onClick={() => ask('approve')}>
              {t(LABELS.approve)}
            </Button>
          )}
          <RowMenu
            label={t('adminAccounts.moreActions', { label: accountLabel(account, t) })}
            items={items}
          />
        </>
      )}
      {!deciding && items.length > 0 && (
        <MenuButton label={t('adminAccounts.changeAccess')} items={items} iconOnPhone />
      )}
    </>
  );
  return (
    <>
      {place === undefined ? buttons : place && createPortal(buttons, place)}
      {asked && asked.action !== 'erase' && (
        <DecisionDialog
          account={asked.account}
          action={asked.action}
          onClose={close}
          onChanged={onChanged}
          onDone={(action) => {
            close();
            onDone(action);
          }}
        />
      )}
      {asked?.action === 'erase' && (
        <EraseDialog
          account={asked.account}
          onClose={close}
          onRefused={onChanged}
          onErased={(result) => {
            close();
            onErased(result);
          }}
        />
      )}
    </>
  );
}
