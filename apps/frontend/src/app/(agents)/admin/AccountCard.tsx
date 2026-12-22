'use client';
import Link from 'next/link';
import type { CSSProperties, Ref } from 'react';
import { useCopy } from '@/components/ui/CopyFeedback';
import { CrossfadeLabel } from '@/components/ui/CrossfadeLabel';
import { WarningIcon } from '@/components/ui/icons';
import type { Translator } from '@/lib/i18n/translate';
import { shortId } from '@/lib/shortId';
import { ErrorText } from '@/components/ui/ErrorText';
import { adminUserHref } from './adminLinks';

export interface SameName {
  total: number;
  accounts: { id: string; label: string }[];
}

export interface Shown {
  primary: string;
  secondary: string | null;
  /** The secondary text is an id, not a name. */
  idOnly: boolean;
}

function otherLabel(other: SameName['accounts'][number]): string {
  return other.label === other.id ? shortId(other.id) : other.label;
}

export function SameNameMark({ t }: { t: Translator }) {
  const label = t('adminAccounts.identity.sameName');
  return (
    <span role="img" aria-label={label} className="inline-flex shrink-0 text-status-warning">
      <WarningIcon size={14} />
    </span>
  );
}

export function Initial({ text }: { text: string | null }) {
  const letter = text ? (Array.from(text.trim())[0] ?? '?').toUpperCase() : '?';
  // Drawn by CSS, so the letter is not part of the text a reader or a copy takes.
  return (
    <span
      aria-hidden="true"
      data-initial={letter}
      className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-surface-muted text-[12px] font-semibold leading-none text-muted ring-1 ring-inset ring-border before:content-[attr(data-initial)]"
    />
  );
}

function CopyId({ id, t }: { id: string; t: Translator }) {
  const { state, copy } = useCopy();
  return (
    <>
      <span className="mt-0.5 flex items-start gap-2">
        <span className="min-w-0 flex-1 select-all break-all font-mono text-foreground">{id}</span>
        <button
          type="button"
          aria-label={t('adminAccounts.identity.copyId')}
          onClick={() => void copy(id)}
          className="ui-focus-ring -my-0.5 inline-flex min-h-6 shrink-0 items-center rounded px-1 font-medium text-accent hover:underline [@media(pointer:coarse)]:min-h-11"
        >
          <CrossfadeLabel id={state === 'copied' ? 'copied' : 'copy'}>
            {t(
              state === 'copied' ? 'adminAccounts.identity.copied' : 'adminAccounts.identity.copy',
            )}
          </CrossfadeLabel>
        </button>
      </span>
      <span role="status" className="sr-only">
        {state === 'copied' ? t('adminAccounts.identity.copiedId') : ''}
      </span>
      {state === 'failed' && (
        <ErrorText as="span" role="alert" className="mt-1 block">
          {t('adminAccounts.identity.copyFailed')}
        </ErrorText>
      )}
    </>
  );
}

export function AccountCard({
  id,
  shown,
  state,
  missing,
  same,
  t,
  style,
  cardRef,
}: {
  id: string;
  shown: Shown;
  /** The account's state when it is not active, in words. */
  state: string | null;
  missing: boolean;
  same: SameName | null;
  t: Translator;
  style: CSSProperties;
  cardRef: Ref<HTMLSpanElement>;
}) {
  const more = same ? same.total - same.accounts.length : 0;
  return (
    <span
      ref={cardRef}
      role="group"
      aria-label={t('adminAccounts.identity.about', { label: shown.primary })}
      // A list whose rows open on a click (People) leaves clicks in the card alone.
      data-account-card=""
      style={style}
      className="z-[110] block w-72 max-w-[calc(100vw-1rem)] whitespace-normal rounded-lg border border-border bg-surface p-3 text-left text-xs font-normal normal-case leading-snug tracking-normal text-foreground shadow-lg"
    >
      <span className="flex min-w-0 items-center gap-2">
        <Initial text={missing ? null : shown.primary} />
        <span className="min-w-0 break-words text-[13px] font-medium">{shown.primary}</span>
      </span>
      {shown.secondary && !shown.idOnly && (
        <span className="mt-1 block break-all text-secondary">{shown.secondary}</span>
      )}
      {state && <span className="mt-1 block font-medium text-status-warning">{state}</span>}
      {missing && (
        <span className="mt-1 block text-secondary">{t('adminAccounts.identity.none')}</span>
      )}
      {same && (
        <span className="mt-2 block rounded-md border border-status-warning/25 bg-status-warning/5 p-2">
          <span className="flex items-center gap-1.5 font-medium">
            <WarningIcon size={14} className="text-status-warning" />
            {t('adminAccounts.identity.sameNameAs')}
          </span>
          {same.accounts.map((other) => (
            <Link
              key={other.id}
              href={adminUserHref(other.id)}
              className="ui-focus-ring mt-1 block break-all rounded text-accent hover:underline"
            >
              {otherLabel(other)}
            </Link>
          ))}
          {more > 0 && (
            <span className="mt-1 block text-muted">
              {t('adminAccounts.identity.sameNameMore', { count: more })}
            </span>
          )}
        </span>
      )}
      <span className="mt-2 block text-[12px] font-medium uppercase tracking-wide text-secondary">
        {t('adminAccounts.fact.accountId')}
      </span>
      <CopyId id={id} t={t} />
    </span>
  );
}
