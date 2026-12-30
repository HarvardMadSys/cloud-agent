'use client';
import Link from 'next/link';
import { useState, type CSSProperties, type Ref } from 'react';
import { CopyButton } from '@/components/ui/CopyButton';
import { WarningIcon } from '@/components/ui/icons';
import type { Translator } from '@/lib/i18n/translate';
import { shortId } from '@/lib/shortId';
import { ErrorText } from '@/components/ui/ErrorText';
import { Callout } from '@/components/ui/Callout';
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
    <span
      role="img"
      aria-label={label}
      className="inline-flex h-5 shrink-0 items-center text-status-warning"
    >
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

/** An ID to copy, or to select where the browser lets nothing be copied. */
export function CopyId({
  id,
  t,
  beside = false,
}: {
  id: string;
  t: Translator;
  /** The button is right after the ID, on its line, and not at the far end. */
  beside?: boolean;
}) {
  const [failed, setFailed] = useState(false);
  return (
    <>
      <span
        className={
          beside ? 'flex flex-wrap items-baseline gap-x-2' : 'mt-0.5 flex items-start gap-2'
        }
      >
        <span
          className={`min-w-0 select-all break-all font-mono text-foreground ${beside ? '' : 'flex-1'}`}
        >
          {id}
        </span>
        <CopyButton
          text={id}
          label={t('adminAccounts.identity.copy')}
          copiedLabel={t('adminAccounts.identity.copied')}
          said={t('adminAccounts.identity.copiedId')}
          onCopy={(copied) => setFailed(!copied)}
          aria-label={t('adminAccounts.identity.copyId')}
          className={`ui-focus-ring inline-flex min-h-6 shrink-0 items-center rounded px-1 font-medium text-accent hover:underline [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:min-w-11 [@media(pointer:coarse)]:justify-center ${
            // On a line of text it takes no more height than the line.
            beside ? '-my-1 [@media(pointer:coarse)]:-my-3' : '-my-0.5'
          }`}
        />
      </span>
      {failed && (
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
        <Callout as="span" className="mt-2 block">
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
        </Callout>
      )}
      <span className="mt-2 block text-[12px] font-medium uppercase tracking-wide text-secondary">
        {t('adminAccounts.fact.accountId')}
      </span>
      <CopyId id={id} t={t} />
    </span>
  );
}
