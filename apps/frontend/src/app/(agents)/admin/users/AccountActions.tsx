'use client';
// One administrator decision on one account, at the version the administrator
// read: the waiting-list review and the account's state (suspend, restore,
// close, reopen), as HybridInference's approve/reject/update/delete/resume. The
// console calls the stored `delete` Close account and `resume` Reopen account;
// erasing a closed account is the only permanent delete. Withdrawing access,
// suspending, closing and erasing say what they reach before they apply.
import { useId, useRef, useState } from 'react';
import { ConfirmInline } from '@/components/ui/ConfirmInline';
import { Select } from '@/components/ui/Select';
import { useT } from '@/components/providers/LocaleProvider';
import { updateAccount, type AccountAction, type AccountEntry } from '@/lib/api/accounts';
import { eraseAccount, type ErasureResult } from '@/lib/api/accountAdmin';
import type { TranslationKey } from '@/lib/i18n/translate';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { EmptyState } from '@/components/ui/EmptyState';
import { DETAIL_COLUMN, FORM_HELP, FORM_STACK, STACK_LABEL, Notice } from '../console';
import { SECTION_HEADING, Section } from '@/components/ui/Section';
import { ENDS_ACCESS, ImpactList, stillStopping, useAccountImpact } from './AccountImpact';
import { ActionComparison } from './ActionComparison';
import { FLAT_CONFIRMATION, RESULT_NOTE } from './detail';
import { accountLabel } from './naming';
import { OwnedTeams } from './OwnedTeams';
import { TypedConfirmation } from '../TypedConfirmation';

const LABELS: Record<AccountAction, TranslationKey> = {
  approve: 'adminAccounts.action.approve',
  reject: 'adminAccounts.action.reject',
  revoke: 'adminAccounts.action.revoke',
  suspend: 'adminAccounts.action.suspend',
  restore: 'adminAccounts.action.restore',
  grant_admin: 'adminAccounts.action.grantAdmin',
  revoke_admin: 'adminAccounts.action.revokeAdmin',
  delete: 'adminAccounts.action.delete',
  resume: 'adminAccounts.action.resume',
};

const EXPLANATIONS: Partial<Record<AccountAction, TranslationKey>> = {
  suspend: 'adminAccounts.explain.suspend',
  revoke: 'adminAccounts.explain.revoke',
  reject: 'adminAccounts.explain.reject',
  revoke_admin: 'adminAccounts.explain.revokeAdmin',
  grant_admin: 'adminAccounts.explain.grantAdmin',
  delete: 'adminAccounts.explain.delete',
  resume: 'adminAccounts.explain.resume',
};

// Administrator email addresses (Admin → Settings → Accounts) make a listed,
// proven address administrator again at sign-in, so the service refuses to
// withdraw what the list would hand back; the address leaves the list first.
const UNDONE_BY_ADMIN_LIST: ReadonlySet<AccountAction> = new Set([
  'revoke',
  'reject',
  'revoke_admin',
]);

// Steps that take something from the account. Each is asked once more, with
// the account named, so a row opened only to read it is never one click from
// cutting its owner off.
export const TAKES_AWAY: ReadonlySet<AccountAction> = new Set([
  'reject',
  'revoke',
  'revoke_admin',
  'suspend',
  'delete',
]);

function verified(account: AccountEntry): boolean {
  return account.identity?.identity_verified ?? account.email_verified;
}

export function actionsFor(account: AccountEntry): AccountAction[] {
  if (account.status === 'deleted') return account.erased_at ? [] : ['resume'];
  if (account.status === 'suspended') return ['restore', 'delete'];
  const actions: AccountAction[] = [];
  if (verified(account) && account.waitlist.status !== 'approved') actions.push('approve');
  if (account.waitlist.status === 'pending') actions.push('reject');
  if (account.waitlist.status === 'approved')
    actions.push('revoke', account.is_admin ? 'revoke_admin' : 'grant_admin');
  actions.push('suspend', 'delete');
  return actions;
}

export const SUMMARY = RESULT_NOTE;

/** A count of things an erasure left, in the right number, or nothing for none. */
function counted(
  t: ReturnType<typeof useT>,
  count: number,
  one: TranslationKey,
  other: TranslationKey,
) {
  return count === 0 ? '' : t(count === 1 ? one : other, { count });
}

/** The objects of one kind left in the bucket, by key. */
function RetainedKeys({ label, keys }: { label: string; keys: string[] }) {
  if (keys.length === 0) return null;
  return (
    <ul className="list-disc pl-5 font-mono text-xs" aria-label={label}>
      {keys.map((key) => (
        <li key={key} className="break-all">
          {key}
        </li>
      ))}
    </ul>
  );
}

/** What an erasure removed and what it left for the operator, object keys included. */
export function ErasureSummary({ result }: { result: ErasureResult }) {
  const t = useT();
  const rows = Object.values(result.deleted).reduce((sum, count) => sum + count, 0);
  const teams = result.deleted_teams ?? [];
  const environments = result.handed_environments ?? [];
  const archives = result.retained_archives;
  const snapshots = result.retained_snapshots;
  const parts = [
    t(rows === 1 ? 'adminAccounts.erase.rowsOne' : 'adminAccounts.erase.rows', { count: rows }),
    counted(t, archives.length, 'adminAccounts.erase.archivesOne', 'adminAccounts.erase.archives'),
    counted(
      t,
      snapshots.length,
      'adminAccounts.erase.snapshotsOne',
      'adminAccounts.erase.snapshots',
    ),
    counted(t, teams.length, 'adminAccounts.erase.teamsOne', 'adminAccounts.erase.teams'),
    counted(
      t,
      environments.length,
      'adminAccounts.erase.environmentsOne',
      'adminAccounts.erase.environments',
    ),
  ].filter(Boolean);
  return (
    <div className="space-y-1">
      <p>{parts.join(' ')}</p>
      <RetainedKeys label={t('adminAccounts.erase.archiveList')} keys={archives} />
      <RetainedKeys label={t('adminAccounts.erase.snapshotList')} keys={snapshots} />
    </div>
  );
}

function Explanation({ action }: { action: AccountAction }) {
  const t = useT();
  const key = EXPLANATIONS[action];
  if (!key) return null;
  const listed = UNDONE_BY_ADMIN_LIST.has(action) ? ` ${t('adminAccounts.explain.listed')}` : '';
  return <p className={FORM_HELP}>{`${t(key)}${listed}`}</p>;
}

export function ActionEditor({
  account,
  onDone,
  onCancel,
  onErased,
}: {
  account: AccountEntry;
  onDone: () => void;
  onCancel: () => void;
  /** Where an erasure's result goes; shown here when the page keeps none. */
  onErased?: (result: ErasureResult) => void;
}) {
  const t = useT();
  const actions = actionsFor(account);
  // No action comes ready, not even an approval: the administrator may have
  // opened the row only to read it, and every admin action menu starts on
  // "Choose an action…" with its button held until one is chosen.
  const [action, setAction] = useState<AccountAction | ''>('');
  const [confirming, setConfirming] = useState(false);
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [stale, setStale] = useState(false);
  const submitting = useRef(false);
  async function apply() {
    if (submitting.current || stale || !action) return;
    submitting.current = true;
    setBusy(true);
    setError(null);
    try {
      await updateAccount(account, action, reason.trim());
      onDone();
    } catch (cause) {
      if (cause instanceof APIError && cause.code === 'version_conflict') {
        setStale(true);
        setError(t('adminAccounts.stale'));
      } else setError(getErrorMessage(cause));
    } finally {
      submitting.current = false;
      setConfirming(false);
      setBusy(false);
    }
  }
  function choose(next: AccountAction | '') {
    setAction(next);
    setConfirming(false);
  }
  const label = accountLabel(account, t);
  return (
    // The region keeps the name it has always had; its heading is what it is
    // for. Erasing, which only a closed account offers, is its last block.
    <section className={DETAIL_COLUMN} aria-label={t('adminAccounts.reviewOf', { label })}>
      <div className="min-w-0">
        <div className="border-b border-border pb-2">
          <h2 className={SECTION_HEADING}>{t('adminAccounts.heading.decision')}</h2>
        </div>
        <div className="space-y-3 pt-3">
          {actions.length === 0 ? (
            <EmptyState>{t('adminAccounts.erasedNothing')}</EmptyState>
          ) : (
            <div>
              <div className={FORM_STACK}>
                <label className={STACK_LABEL} htmlFor="account-action">
                  {t('adminAccounts.actionLabel')}
                </label>
                <div className="min-w-0 space-y-2">
                  <Select<AccountAction | ''>
                    id="account-action"
                    value={action}
                    onValueChange={choose}
                    placeholder={t('adminAccounts.chooseAction')}
                    options={actions.map((value) => ({ value, label: t(LABELS[value]) }))}
                    disabled={busy || stale}
                  />
                  {action && <Explanation action={action} />}
                </div>
              </div>
              {(action === 'reject' || action === 'revoke') && (
                <div className={FORM_STACK}>
                  <label className={STACK_LABEL} htmlFor="review-reason">
                    {t('adminAccounts.reasonLabel')}
                  </label>
                  <textarea
                    id="review-reason"
                    className="ui-input w-full"
                    rows={3}
                    maxLength={2000}
                    value={reason}
                    onChange={(e) => setReason(e.target.value)}
                    disabled={busy || stale}
                  />
                </div>
              )}
            </div>
          )}
          {!account.erased_at && <ActionComparison />}
          {error && <Notice error>{error}</Notice>}
          <ActionButtons
            accountId={account.id}
            action={action}
            confirming={confirming}
            offered={actions.length > 0}
            busy={busy}
            stale={stale}
            label={label}
            onApply={() => void apply()}
            onConfirm={setConfirming}
            onCancel={onCancel}
          />
        </div>
      </div>
      {account.status === 'deleted' && !account.erased_at && (
        <ErasePanel account={account} onDone={onDone} onErased={onErased} />
      )}
    </section>
  );
}

/**
 * Permanent erasure of a closed account: what its checks refuse on and what it
 * settles, counted, then its id typed out again confirms it, the phrase the
 * service itself checks.
 */
function ErasePanel({
  account,
  onDone,
  onErased,
}: {
  account: AccountEntry;
  onDone: () => void;
  onErased?: (result: ErasureResult) => void;
}) {
  const t = useT();
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ErasureResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [reload, setReload] = useState(0);
  // Counted again after a refusal or a handover, which change what erasure
  // waits for, and every few seconds while its work is still being stopped.
  const [recount, setRecount] = useState(0);
  const id = useId();
  const counted = useAccountImpact(account.id, true, reload + recount, stillStopping);
  async function erase(typed: string) {
    setBusy(true);
    setError(null);
    try {
      const erased = await eraseAccount(account.id, typed);
      if (onErased) onErased(erased);
      else setResult(erased);
      onDone();
    } catch (cause) {
      setError(getErrorMessage(cause));
      // A refusal may name teams to hand over: show them as they are now.
      setReload((value) => value + 1);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Section id={`${id}-erase`} title={t('adminAccounts.erase.title')}>
      <div className="space-y-4">
        {/* Teams are handed over first, outside the confirmation they would otherwise submit. */}
        <OwnedTeams
          accountId={account.id}
          reload={reload}
          onHandedOver={() => setRecount((value) => value + 1)}
        />
        <ImpactList impact={counted.impact} error={counted.error} action="erase" />
        <div className={FLAT_CONFIRMATION}>
          <TypedConfirmation
            label={t('adminAccounts.erase.title')}
            consequence={t('adminAccounts.erase.explain')}
            warning={t('adminAccounts.erase.unrecoverable')}
            prompt={t('adminAccounts.erase.confirm')}
            phrase={account.id}
            confirm={t('adminAccounts.erase.button')}
            busy={busy}
            onConfirm={(typed) => void erase(typed)}
          />
        </div>
        {error && <Notice error>{error}</Notice>}
        {result && (
          <div role="status" className={SUMMARY}>
            <ErasureSummary result={result} />
          </div>
        )}
      </div>
    </Section>
  );
}

/**
 * Apply, or, for a step that takes something away, ask once more first; one
 * that ends the account's access also says what that stops.
 */
function ActionButtons({
  accountId,
  action,
  confirming,
  offered,
  busy,
  stale,
  label,
  onApply,
  onConfirm,
  onCancel,
}: {
  accountId: string;
  action: AccountAction | '';
  confirming: boolean;
  offered: boolean;
  busy: boolean;
  stale: boolean;
  label: string;
  onApply: () => void;
  onConfirm: (confirming: boolean) => void;
  onCancel: () => void;
}) {
  const t = useT();
  const takes = !!action && TAKES_AWAY.has(action);
  const ends = !!action && ENDS_ACCESS.has(action);
  const counted = useAccountImpact(accountId, confirming && ends);
  if (action && confirming) {
    return (
      // A step that loses data for good asks for typed confirmation instead.
      <ConfirmInline
        title={t('adminAccounts.confirmAction', { action: t(LABELS[action]), label })}
        confirmLabel={busy ? t('adminAccounts.applying') : t(LABELS[action])}
        cancelLabel={t('adminAccounts.confirm.back')}
        busy={busy}
        held={counted.loading}
        onConfirm={onApply}
        onCancel={() => onConfirm(false)}
      >
        {ends && <ImpactList impact={counted.impact} error={counted.error} action={action} />}
      </ConfirmInline>
    );
  }
  return (
    <div className="flex flex-wrap gap-2 pt-1">
      {offered && (
        <button
          className={`ui-button ${takes ? 'ui-button-danger' : 'ui-button-primary'}`}
          disabled={busy || stale || !action}
          onClick={() => (takes ? onConfirm(true) : onApply())}
        >
          {busy
            ? t('adminAccounts.applying')
            : t(action ? LABELS[action] : 'adminAccounts.chooseFirst')}
        </button>
      )}
      <button className="ui-button ui-button-secondary" disabled={busy} onClick={onCancel}>
        {t('adminAccounts.close')}
      </button>
    </div>
  );
}
