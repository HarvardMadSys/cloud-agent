'use client';
// What an account has connected, on its own page: the model keys it saved,
// the agent sign-ins kept for its tasks, its GitHub and GitLab connections,
// its MCP connections and its SSH servers. Read-only, and never a secret:
// each one is named by what tells it apart (an MCP key's hint, an SSH key's
// fingerprint). A line says what withdrawing, suspending or closing the
// account does to them, since none of those actions removes one.
import { useEffect, useId, useState, type ReactNode } from 'react';
import { AccountNotice } from '@/components/features/auth/AccountFrame';
import { useLocale } from '@/components/providers/LocaleProvider';
import {
  listAccountCredentials,
  type ConnectedCredential,
  type CredentialKind,
} from '@/lib/api/accountAdmin';
import type { Locale } from '@/lib/i18n/locales';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { getErrorMessage } from '@/lib/utils/errors';

/** The kinds in the order the page lists them, each under its own heading. */
const KINDS: { kind: CredentialKind; label: TranslationKey }[] = [
  { kind: 'model_key', label: 'adminAccounts.credentials.kind.model_key' },
  { kind: 'kept_sign_in', label: 'adminAccounts.credentials.kind.kept_sign_in' },
  { kind: 'github', label: 'adminAccounts.credentials.kind.github' },
  { kind: 'gitlab', label: 'adminAccounts.credentials.kind.gitlab' },
  { kind: 'mcp', label: 'adminAccounts.credentials.kind.mcp' },
  { kind: 'ssh_server', label: 'adminAccounts.credentials.kind.ssh_server' },
];
/** The kinds whose runs record when they were last used. */
const USE_RECORDED: ReadonlySet<CredentialKind> = new Set(['model_key', 'kept_sign_in']);
const LABEL = 'text-[12px] font-medium uppercase tracking-wide text-secondary';

/** A day in the administrator's language, its time on hover, as the page's other days. */
function Day({ value, locale }: { value: string; locale: Locale }) {
  const at = new Date(value);
  return (
    <time dateTime={value} title={at.toLocaleString(locale)}>
      {at.toLocaleDateString(locale)}
    </time>
  );
}

function lastUsed(item: ConnectedCredential, t: Translator, locale: Locale) {
  if (item.last_used_at) return <Day value={item.last_used_at} locale={locale} />;
  return USE_RECORDED.has(item.kind)
    ? t('adminAccounts.credentials.noRun')
    : t('adminAccounts.credentials.notRecorded');
}

function Entry({ item }: { item: ConnectedCredential }) {
  const { locale, t } = useLocale();
  const kept = item.kind === 'kept_sign_in';
  const provider =
    kept && item.provider
      ? t('adminAccounts.credentials.plan', { account: item.provider })
      : item.provider;
  const dates: [string, string, ReactNode][] = [
    [
      t(kept ? 'adminAccounts.credentials.stored' : 'adminAccounts.credentials.added'),
      kept ? t('adminAccounts.credentials.storedHint') : '',
      item.added_at ? <Day value={item.added_at} locale={locale} /> : '—',
    ],
    [
      t('adminAccounts.credentials.lastUsed'),
      t('adminAccounts.credentials.lastUsedHint'),
      lastUsed(item, t, locale),
    ],
  ];
  return (
    <li className="grid gap-x-6 gap-y-1 py-2 sm:grid-cols-[minmax(0,1fr)_auto]">
      <div className="min-w-0 text-[13px]">
        <p className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
          <span className="break-words font-medium text-foreground">{item.name}</span>
          {!item.enabled && (
            <span
              title={t('adminAccounts.credentials.offHint')}
              className="rounded-full bg-surface-muted px-2 py-px text-[12px] text-muted ring-1 ring-inset ring-border"
            >
              {t('adminAccounts.credentials.off')}
            </span>
          )}
        </p>
        {provider && <p className="break-all text-secondary">{provider}</p>}
        {item.identifier && (
          <p className="break-all font-mono text-[12px] text-foreground">{item.identifier}</p>
        )}
      </div>
      {/* Two fixed columns, so the days line up from one entry to the next. */}
      <dl className="grid grid-cols-[7rem_7rem] gap-x-4 text-[12px]">
        {dates.map(([label, hint, value]) => (
          <div key={label} className="min-w-0">
            <dt className="text-secondary">
              {hint ? (
                <span title={hint} className="cursor-help underline decoration-dotted">
                  {label}
                </span>
              ) : (
                label
              )}
            </dt>
            <dd className="tabular-nums text-foreground">{value}</dd>
          </div>
        ))}
      </dl>
    </li>
  );
}

function useCredentials(accountId: string) {
  const [credentials, setCredentials] = useState<ConnectedCredential[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    setCredentials(null);
    setError(null);
    listAccountCredentials(accountId, controller.signal)
      .then((found) => {
        if (!controller.signal.aborted) setCredentials(found.credentials);
      })
      .catch((cause: unknown) => {
        if (!controller.signal.aborted) setError(getErrorMessage(cause));
      });
    return () => controller.abort();
  }, [accountId]);
  return { credentials, error };
}

export function ConnectedCredentials({ accountId }: { accountId: string }) {
  const { t } = useLocale();
  const headingId = useId();
  const { credentials, error } = useCredentials(accountId);
  const groups = KINDS.map(({ kind, label }) => ({
    kind,
    label,
    items: (credentials ?? []).filter((item) => item.kind === kind),
  })).filter((group) => group.items.length > 0);
  return (
    <section aria-labelledby={headingId} className="rounded-lg border border-border bg-surface p-4">
      <h2 id={headingId} className="text-sm font-semibold text-foreground">
        {t('adminAccounts.credentials.title')}
      </h2>
      <p className="mt-1 text-[13px] text-secondary">
        {t('adminAccounts.credentials.description')}
      </p>
      <p className="mt-1 text-[13px] text-foreground">{t('adminAccounts.credentials.lifecycle')}</p>
      {error && (
        <div className="mt-3">
          <AccountNotice error>{error}</AccountNotice>
        </div>
      )}
      {!credentials && !error && (
        <p role="status" className="mt-3 text-[13px] text-muted">
          {t('adminAccounts.credentials.loading')}
        </p>
      )}
      {credentials?.length === 0 && (
        <p className="mt-3 text-[13px] text-secondary">{t('adminAccounts.credentials.none')}</p>
      )}
      {groups.map(({ kind, label, items }) => (
        <div key={kind} className="mt-4">
          <h3 className={LABEL}>
            {t(label)} <span className="tabular-nums">({items.length})</span>
          </h3>
          <ul className="mt-1 divide-y divide-border">
            {items.map((item) => (
              <Entry key={item.id} item={item} />
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}
