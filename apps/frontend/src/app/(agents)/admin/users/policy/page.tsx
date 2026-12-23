'use client';
// Sign-up policy, adapted from HybridInference dashboard/admin/SignupPolicySection
// and admin/login_events: the signup domain allowlist (exact domains, or
// `*.` for subdomains) that the `domains` approval policy approves, and the
// retention of sign-in records. The switches themselves are in
// Admin → Settings → Accounts.
import { useCallback, useState, type FormEvent } from 'react';
import { FormField } from '@/components/ui/FormField';
import { DisclosingSlot } from '@/components/ui/Disclosing';
import { MovingRows } from '@/components/ui/MovingRows';
import { useT } from '@/components/providers/LocaleProvider';
import {
  addSignupDomain,
  purgeLoginEvents,
  removeSignupDomain,
  type SignupDomains,
} from '@/lib/api/accountAdmin';
import { getErrorMessage } from '@/lib/utils/errors';
import { Section } from '@/components/ui/Section';
import { BackLink } from '@/components/ui/BackLink';
import { PageHeader } from '@/components/ui/PageHeader';
import { useAdminView } from '../../adminKept';
import { AdminNavigation } from '../../AdminNavigation';
import { ADMIN_PAGE } from '../../adminPage';
import { signupDomains } from '../../reads/users';
import { DETAIL_COLUMN, PAGE_STACK, Notice } from '../../console';
import { useAdminRead } from '../../measurements/useAdminRead';
import { AdminRequired } from '../../shared';
import { TypedConfirmation } from '../../TypedConfirmation';
import { FLAT_CONFIRMATION } from '../detail';

function DomainList({ onDenied }: { onDenied: () => void }) {
  const t = useT();
  const {
    data: domains,
    error: readError,
    stale,
    replace,
  } = useAdminRead(useAdminView(signupDomains), 0, onDenied);
  const [entry, setEntry] = useState('');
  const [changeError, setChangeError] = useState<string | null>(null);
  const error = changeError ?? readError;
  const [busy, setBusy] = useState(false);
  async function change(action: () => Promise<SignupDomains>) {
    setBusy(true);
    setChangeError(null);
    try {
      replace(await action());
      setEntry('');
    } catch (cause) {
      setChangeError(getErrorMessage(cause));
    } finally {
      setBusy(false);
    }
  }
  function add(event: FormEvent) {
    event.preventDefault();
    void change(() => addSignupDomain(entry.trim()));
  }
  const empty = domains?.domains.length === 0;
  return (
    <Section
      id="signup-domains"
      title={t('adminAccounts.policy.domains')}
      description={
        domains?.approval_policy === 'domains'
          ? empty
            ? t('adminAccounts.policy.domainsEmpty')
            : t('adminAccounts.policy.domainsListed')
          : t('adminAccounts.policy.manual')
      }
    >
      {error && (
        <div className="pb-3">
          <Notice error>
            {error} {stale && !changeError && t('adminAccounts.previousRead')}
          </Notice>
        </div>
      )}
      <form className="flex flex-wrap gap-2 pt-1" onSubmit={add}>
        <input
          className="ui-input min-w-[14rem] flex-1"
          aria-label={t('adminAccounts.policy.domainToAdd')}
          placeholder={t('adminAccounts.policy.domainExample')}
          maxLength={256}
          value={entry}
          onChange={(e) => setEntry(e.target.value)}
        />
        <button className="ui-button ui-button-primary" disabled={busy || !entry.trim()}>
          {t('adminAccounts.policy.addDomain')}
        </button>
      </form>
      <MovingRows
        as="ul"
        rows={domains && domains.domains.map((row) => `${row.domain}:${row.is_wildcard}`)}
        className="mt-3 text-sm leading-5"
      >
        {domains?.domains.map((row) => (
          <li
            key={`${row.domain}:${row.is_wildcard}`}
            className="flex items-center justify-between gap-2 border-t border-border/60 py-1.5"
          >
            <code className="break-all text-foreground">
              {row.is_wildcard ? `*.${row.domain}` : row.domain}
            </code>
            <button
              className="ui-button ui-button-ghost"
              disabled={busy}
              aria-label={t('adminAccounts.policy.removeDomain', {
                domain: row.is_wildcard ? `*.${row.domain}` : row.domain,
              })}
              onClick={() => void change(() => removeSignupDomain(row))}
            >
              {t('adminAccounts.policy.remove')}
            </button>
          </li>
        ))}
      </MovingRows>
    </Section>
  );
}

function SignInRetention() {
  const t = useT();
  const [days, setDays] = useState('90');
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  function ask(event: FormEvent) {
    event.preventDefault();
    setMessage(null);
    setConfirming(true);
  }
  async function purge() {
    setConfirming(false);
    setError(null);
    try {
      const result = await purgeLoginEvents({ olderThanDays: Number(days) });
      const count = result.deleted;
      const key = count === 1 ? 'adminAccounts.policy.purgedOne' : 'adminAccounts.policy.purged';
      setMessage(t(key, { count }));
    } catch (cause) {
      setError(getErrorMessage(cause));
    }
  }
  // The days as asked about, the same digits the administrator types again.
  const asked = String(Number(days));
  const one = asked === '1';
  return (
    // The page's last section: what it deletes is gone for good.
    <Section
      id="signin-records"
      title={t('adminAccounts.policy.records')}
      description={t('adminAccounts.policy.recordsExplain')}
    >
      {error && (
        <div className="pb-3">
          <Notice error>{error}</Notice>
        </div>
      )}
      {message && (
        <p role="status" className="pb-3 text-sm leading-6 text-status-success">
          {message}
        </p>
      )}
      <form onSubmit={ask}>
        <FormField layout="row" label={t('adminAccounts.policy.olderThan')}>
          {(control) => (
            <span className="flex flex-wrap items-center gap-2">
              <input
                {...control}
                className="ui-input w-24"
                type="number"
                required
                min={1}
                max={36500}
                value={days}
                onChange={(e) => setDays(e.target.value)}
              />
              <button className="ui-button ui-button-secondary" disabled={confirming}>
                {t('adminAccounts.policy.purge')}
              </button>
            </span>
          )}
        </FormField>
      </form>
      <DisclosingSlot>
        {confirming ? (
          // Deleted records are gone for good: the number of days, typed out
          // again, enables the red button.
          <div className={`pt-3 ${FLAT_CONFIRMATION}`}>
            <TypedConfirmation
              label={t('adminAccounts.policy.records')}
              consequence={
                one
                  ? t('adminAccounts.policy.purgeConfirmOne')
                  : t('adminAccounts.policy.purgeConfirm', { days: asked })
              }
              warning={t('adminAccounts.history.unrecoverable')}
              prompt={t('adminAccounts.policy.typePrompt')}
              phrase={asked}
              confirm={
                one
                  ? t('adminAccounts.policy.deleteOlderOne')
                  : t('adminAccounts.policy.deleteOlder', { days: asked })
              }
              cancel={t('adminAccounts.confirm.keep')}
              autoFocus
              onConfirm={() => void purge()}
              onCancel={() => setConfirming(false)}
            />
          </div>
        ) : null}
      </DisclosingSlot>
    </Section>
  );
}

export default function AccountPolicyPage() {
  const t = useT();
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  if (denied) return <AdminRequired />;
  return (
    <div className="min-w-0 flex-1 overflow-y-auto bg-surface">
      <section className={`${ADMIN_PAGE} ${PAGE_STACK}`}>
        <PageHeader
          back={<BackLink href="/admin/users">{t('adminAccounts.back')}</BackLink>}
          title={t('adminAccounts.tool.policy')}
          description={t('adminAccounts.policy.description')}
        />
        <AdminNavigation current="users" />
        <div className={`${DETAIL_COLUMN} max-w-3xl`}>
          <DomainList onDenied={onDenied} />
          <SignInRetention />
        </div>
      </section>
    </div>
  );
}
