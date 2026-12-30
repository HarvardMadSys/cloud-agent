'use client';
// Erasing a closed account for good: what it waits for and what it settles, counted, then the
// account's ID typed out, which the service checks too; and what an erasure left behind.
import Link from 'next/link';
import { useId, useState, type FormEvent } from 'react';
import toast from 'react-hot-toast';
import { useAdminDictionary, useT } from '@/components/providers/LocaleProvider';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { FormField } from '@/components/ui/FormField';
import type { AccountEntry } from '@/lib/api/accounts';
import { eraseAccount, type ErasureResult } from '@/lib/api/accountAdmin';
import type { TranslationKey } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { useMountedRef } from '@/lib/useMountedRef';
import { getErrorMessage } from '@/lib/utils/errors';
import { Notice, LIST_LINK } from '../console';
import { ActionComparison } from './ActionComparison';
import { accountNow, answered, AnswerLost } from './answer';
import { ImpactList, leftOnRemovedHosts, stillStopping, useAccountImpact } from './AccountImpact';
import { useLostAnswer, Whom } from './DecisionDialog';
import { accountLabel, accountName } from './naming';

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

/** What an erasure removed, and what it left for the operator in storage and on removed servers. */
export function ErasureSummary({ result }: { result: ErasureResult }) {
  const t = useT();
  useAdminDictionary();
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
      {leftOnRemovedHosts(t, result.left_on_removed_hosts ?? []).map((text) => (
        <p key={text} className="break-words">
          {text}
        </p>
      ))}
    </div>
  );
}

/** With the way to the Audit log, which has the keys of what was kept: no summary shows them here. */
function WithRecord({ account, children }: { account: AccountEntry; children: string }) {
  const t = useT();
  return (
    <>
      {children}{' '}
      <Link
        href={`/admin/audit?${new URLSearchParams({ user: account.id })}`}
        className={LIST_LINK}
      >
        {t('adminAccounts.erase.record')}
      </Link>
    </>
  );
}
/** Long enough to read it and to follow its link. */
const RESULT_MS = 10_000;

export function EraseDialog({
  account,
  onClose,
  onErased,
  onRefused,
}: {
  account: AccountEntry;
  onClose: () => void;
  onErased: (result: ErasureResult) => void;
  /** The refusal may name teams to hand over: they are to be read again. */
  onRefused: () => void;
}) {
  const t = useT();
  useAdminDictionary();
  const id = useId();
  const [typed, setTyped] = useState('');
  const { busy, error, run } = useAction();
  // Counted again after a refusal, and every few seconds while its work is still being stopped.
  const [refusals, setRefusals] = useState(0);
  const impact = useAccountImpact(account.id, true, refusals, stillStopping);
  const matches = typed.trim() === account.id;
  const lost = useLostAnswer();

  const mounted = useMountedRef();
  const label = accountName(account) ?? accountLabel(account, t);

  async function erase() {
    let erased: ErasureResult;
    try {
      erased = await answered((signal) => eraseAccount(account.id, typed.trim(), signal));
    } catch (cause) {
      const now = cause instanceof AnswerLost ? await accountNow(account.id) : undefined;
      if (!mounted.current) {
        const said = now === undefined ? `${label}: ${getErrorMessage(cause)}` : lost.words(now);
        return void toast.error(
          now?.erased_at ? <WithRecord account={account}>{said}</WithRecord> : said,
          { duration: RESULT_MS },
        );
      }
      setRefusals((value) => value + 1);
      onRefused();
      if (now === undefined) throw cause;
      return lost.setNow(now);
    }
    if (mounted.current) return onErased(erased);
    // Its page has been left, and nothing else would say that it is done.
    toast.success(
      <WithRecord account={account}>{t('adminAccounts.erase.done', { label })}</WithRecord>,
      { duration: RESULT_MS },
    );
  }
  function submit(event: FormEvent) {
    event.preventDefault();
    if (matches && !busy) void run(erase);
  }

  return (
    <DialogFrame
      size="2xl"
      title={t('adminAccounts.erase.title')}
      closeLabel={t('adminAccounts.many.cancel')}
      closeButton={false}
      onClose={onClose}
      busy={busy !== false}
      initialFocus="button[data-cancel]"
      onSubmit={submit}
      footer={
        <>
          <Button data-cancel="" held={busy !== false} onClick={onClose}>
            {t('adminAccounts.many.cancel')}
          </Button>
          <Button
            look="danger"
            type="submit"
            busy={busy !== false}
            disabled={!matches || Boolean(lost.now?.erased_at)}
          >
            {t('adminAccounts.erase.button')}
          </Button>
        </>
      }
    >
      <div className="space-y-4 text-sm leading-6 text-secondary">
        <div className="space-y-1">
          <Whom account={account} />
          <p>{t('adminAccounts.erase.explain')}</p>
          <p className="font-medium text-status-error">{t('adminAccounts.erase.unrecoverable')}</p>
        </div>
        <ImpactList impact={impact.impact} error={impact.error} action="erase" />
        <ActionComparison />
        <FormField label={t('adminAccounts.erase.confirm')}>
          {(control) => (
            <>
              <code
                id={`${id}-phrase`}
                className="block select-all break-all font-mono text-sm text-foreground"
              >
                {account.id}
              </code>
              <input
                {...control}
                className="ui-input w-full font-mono"
                aria-describedby={`${id}-phrase`}
                autoComplete="off"
                autoCapitalize="off"
                spellCheck={false}
                value={typed}
                disabled={busy !== false}
                onChange={(event) => setTyped(event.target.value)}
              />
            </>
          )}
        </FormField>
        {(error ?? lost.text) && (
          <Notice error>
            {!error && lost.text && lost.now?.erased_at ? (
              <WithRecord account={account}>{lost.text}</WithRecord>
            ) : (
              (error ?? lost.text)
            )}
          </Notice>
        )}
      </div>
    </DialogFrame>
  );
}
