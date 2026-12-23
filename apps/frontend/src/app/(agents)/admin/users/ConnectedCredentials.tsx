'use client';
// What an account has connected, on its own page: the model keys it saved,
// the agent sign-ins kept for its tasks, its GitHub and GitLab connections,
// its MCP connections and its SSH servers. Read-only, and never a secret:
// each one is named by what tells it apart (an MCP key's hint, an SSH key's
// fingerprint). A line says what withdrawing, suspending or closing the
// account does to them, since none of those actions removes one.
import { StatusText } from '@/components/ui/StatusText';
import { useEffect, useId, useState, type ReactNode } from 'react';
import { useLocale } from '@/components/providers/LocaleProvider';
import {
  listAccountCredentials,
  type ConnectedCredential,
  type CredentialKind,
} from '@/lib/api/accountAdmin';
import type { Locale } from '@/lib/i18n/locales';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { getErrorMessage } from '@/lib/utils/errors';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { EmptyState } from '@/components/ui/EmptyState';
import { EMPTY_VALUE, Notice } from '../console';
import { Section } from '@/components/ui/Section';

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
const LABEL = 'text-xs font-semibold leading-5 text-secondary';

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
  return (
    <span className={EMPTY_VALUE}>
      {USE_RECORDED.has(item.kind)
        ? t('adminAccounts.credentials.noRun')
        : t('adminAccounts.credentials.notRecorded')}
    </span>
  );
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
      item.added_at ? (
        <Day value={item.added_at} locale={locale} />
      ) : (
        <span className={EMPTY_VALUE}>—</span>
      ),
    ],
    [
      t('adminAccounts.credentials.lastUsed'),
      t('adminAccounts.credentials.lastUsedHint'),
      lastUsed(item, t, locale),
    ],
  ];
  return (
    <li className="grid gap-x-6 gap-y-1 border-b border-border/60 py-2.5 last:border-b-0 sm:grid-cols-[minmax(0,1fr)_auto]">
      <div className="min-w-0 text-sm leading-5">
        <p className="flex flex-wrap items-center gap-x-3 gap-y-0.5">
          <span className="break-words font-medium text-foreground">{item.name}</span>
          {!item.enabled && (
            <span className="text-xs">
              <StatusText tone="neutral">
                <span title={t('adminAccounts.credentials.offHint')}>
                  {t('adminAccounts.credentials.off')}
                </span>
              </StatusText>
            </span>
          )}
        </p>
        {provider && <p className="break-all text-xs leading-5 text-secondary">{provider}</p>}
        {item.identifier && (
          <p className="break-all font-mono text-xs leading-5 text-foreground">{item.identifier}</p>
        )}
      </div>
      {/* Two fixed columns, so the days line up from one entry to the next. */}
      <dl className="grid grid-cols-[7rem_7rem] gap-x-4 text-xs leading-5">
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
    <Section
      id={headingId}
      title={t('adminAccounts.credentials.title')}
      description={t('adminAccounts.credentials.description')}
    >
      <p className="text-sm leading-5 text-foreground">
        {t('adminAccounts.credentials.lifecycle')}
      </p>
      {error && (
        <div className="mt-3">
          <Notice error>{error}</Notice>
        </div>
      )}
      {!credentials && !error && (
        <LoadingLine className="mt-3 text-sm">{t('adminAccounts.credentials.loading')}</LoadingLine>
      )}
      {credentials?.length === 0 && (
        <EmptyState className="mt-3 text-sm">{t('adminAccounts.credentials.none')}</EmptyState>
      )}
      {groups.map(({ kind, label, items }) => (
        <div key={kind} className="mt-5">
          <h3 className={LABEL}>
            {t(label)} <span className="font-normal tabular-nums text-muted">({items.length})</span>
          </h3>
          <ul className="mt-1 border-t border-border/60">
            {items.map((item) => (
              <Entry key={item.id} item={item} />
            ))}
          </ul>
        </div>
      ))}
    </Section>
  );
}
