'use client';
// What an account has connected, a row for each kind. Read-only, and never a secret: each one is
// named by what tells it apart (an MCP key's hint, an SSH key's fingerprint).
import type { ReactNode } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { Disclosure } from '@/components/ui/Disclosure';
import { Fact, Facts } from '@/components/ui/Facts';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { Section } from '@/components/ui/Section';
import { StatusText } from '@/components/ui/StatusText';
import type { ConnectedCredential, CredentialKind } from '@/lib/api/accountAdmin';
import type { TranslationKey } from '@/lib/i18n/translate';
import { useAdminView } from '../adminKept';
import { EMPTY_VALUE } from '../console';
import { ReadNotice } from '../ReadNotice';
import { accountCredentials } from '../reads/users';
import { useAdminRead } from '../useAdminRead';
import { ListedDay } from './ListedTime';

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

function Off() {
  const t = useT();
  return (
    <StatusText tone="neutral">
      <span title={t('adminAccounts.credentials.offHint')}>
        {t('adminAccounts.credentials.off')}
      </span>
    </StatusText>
  );
}

function Day({ value, none }: { value: string | null; none: string }) {
  if (!value) return <span className={EMPTY_VALUE}>{none}</span>;
  return <ListedDay value={value} />;
}

function Entry({ item }: { item: ConnectedCredential }) {
  const t = useT();
  const kept = item.kind === 'kept_sign_in';
  const provider =
    kept && item.provider
      ? t('adminAccounts.credentials.plan', { account: item.provider })
      : item.provider;
  return (
    <li className="space-y-1.5 border-t border-border/60 py-2.5 text-[13px] leading-5">
      <p className="flex flex-wrap items-baseline gap-x-3">
        <span className="font-medium text-foreground [overflow-wrap:anywhere]">{item.name}</span>
        {!item.enabled && <Off />}
      </p>
      {provider && <p className="text-secondary [overflow-wrap:anywhere]">{provider}</p>}
      {item.identifier && (
        <p className="break-all font-mono text-xs leading-5 text-foreground">{item.identifier}</p>
      )}
      <Facts look="inline">
        <Fact
          label={t(kept ? 'adminAccounts.credentials.stored' : 'adminAccounts.credentials.added')}
          tip={kept ? t('adminAccounts.credentials.storedHint') : undefined}
        >
          <Day value={item.added_at} none={t('adminAccounts.credentials.notRecorded')} />
        </Fact>
        <Fact
          label={t('adminAccounts.credentials.lastUsed')}
          tip={t('adminAccounts.credentials.lastUsedHint')}
        >
          <Day
            value={item.last_used_at}
            none={t(
              USE_RECORDED.has(item.kind)
                ? 'adminAccounts.credentials.noRun'
                : 'adminAccounts.credentials.notRecorded',
            )}
          />
        </Fact>
      </Facts>
    </li>
  );
}

/** As a row of `Facts`: what it is, and its value, which goes under it where there is no room. */
function Line({ label, children }: { label: string; children: ReactNode }) {
  return (
    <span className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-6 gap-y-0.5 text-sm leading-5">
      <span className="w-40 shrink-0 text-secondary">{label}</span>
      <span className="flex min-w-0 flex-1 basis-48 flex-wrap items-baseline gap-x-3 text-foreground [overflow-wrap:anywhere]">
        {children}
      </span>
    </span>
  );
}

function Kind({ label, items }: { label: string; items: ConnectedCredential[] }) {
  const t = useT();
  if (items.length === 0)
    return (
      <li className="flex border-b border-border/60 py-2.5">
        <Line label={label}>
          <span className={EMPTY_VALUE}>{t('adminAccounts.none')}</span>
        </Line>
      </li>
    );
  const [only] = items;
  const off = items.filter((item) => !item.enabled).length;
  const several = off
    ? t('adminAccounts.credentials.someOff', { count: items.length, off })
    : items.length;
  return (
    <li className="border-b border-border/60">
      <Disclosure
        chevron="end"
        summaryClassName="min-w-full py-2.5"
        summary={
          <Line label={label}>
            {items.length === 1 ? only.name : several}
            {items.length === 1 && !only.enabled && <Off />}
          </Line>
        }
      >
        <ul>
          {items.map((item) => (
            <Entry key={item.id} item={item} />
          ))}
        </ul>
      </Disclosure>
    </li>
  );
}

export function ConnectedCredentials({
  accountId,
  onDenied,
}: {
  accountId: string;
  onDenied: () => void;
}) {
  const t = useT();
  const { data, error, stale, retry } = useAdminRead(
    useAdminView(accountCredentials, accountId),
    0,
    onDenied,
  );
  const credentials = data?.credentials;
  return (
    <Section
      title={t('adminAccounts.credentials.title')}
      about={t('adminAccounts.credentials.about')}
    >
      <ReadNotice translated error={error} stale={stale} onRetry={retry} className="py-2" />
      {!credentials && !error && (
        <LoadingLine className="py-2.5 text-sm">
          {t('adminAccounts.credentials.loading')}
        </LoadingLine>
      )}
      {credentials?.length === 0 && (
        <p className={`py-2.5 text-sm leading-5 ${EMPTY_VALUE}`}>{t('adminAccounts.none')}</p>
      )}
      {credentials && credentials.length > 0 && (
        <ul>
          {KINDS.map(({ kind, label }) => (
            <Kind
              key={kind}
              label={t(label)}
              items={credentials.filter((item) => item.kind === kind)}
            />
          ))}
        </ul>
      )}
    </Section>
  );
}
