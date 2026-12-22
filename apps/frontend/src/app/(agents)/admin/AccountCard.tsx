'use client';
// What `AccountName` shows about an account on hover, keyboard focus or a tap:
// its name and how it signs in, its state when it cannot act, the other
// accounts with the same name, and its full id with a Copy button. The card
// follows its name in the document, so Tab moves from the name into the card.
import Link from 'next/link';
import { useEffect, useRef, useState, type CSSProperties, type Ref } from 'react';
import type { Translator } from '@/lib/i18n/translate';
import { shortId } from '@/lib/shortId';
import { adminUserHref } from './adminLinks';

/** Other accounts with an account's name: how many, and the first few. */
export interface SameName {
  total: number;
  accounts: { id: string; label: string }[];
}

/** How an account is named on the page: its name, then what it signs in with. */
export interface Shown {
  primary: string;
  secondary: string | null;
  /** The secondary text is an id, not a name. */
  idOnly: boolean;
}

/** An account's sign-in label as a link's text: the end of its id when the id is all it has. */
function otherLabel(other: SameName['accounts'][number]): string {
  return other.label === other.id ? shortId(other.id) : other.label;
}

function WarningIcon({ className }: { className: string }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 20 20" fill="currentColor" className={className}>
      <path
        fillRule="evenodd"
        d="M8.485 2.495c.673-1.167 2.357-1.167 3.03 0l6.28 10.875c.673 1.167-.17 2.625-1.516 2.625H3.72c-1.347 0-2.189-1.458-1.515-2.625L8.485 2.495zM10 6a.75.75 0 01.75.75v3.5a.75.75 0 01-1.5 0v-3.5A.75.75 0 0110 6zm0 9a1 1 0 100-2 1 1 0 000 2z"
        clipRule="evenodd"
      />
    </svg>
  );
}

/** The small mark beside a name another account also has; the card says whose. */
export function SameNameMark({ t }: { t: Translator }) {
  const label = t('adminAccounts.identity.sameName');
  return (
    <span role="img" aria-label={label} className="inline-flex shrink-0 text-status-warning">
      <WarningIcon className="h-3.5 w-3.5" />
    </span>
  );
}

/** The account's first letter in a circle, where the page has no picture of it. */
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
  const [copied, setCopied] = useState<boolean | 'failed'>(false);
  const reset = useRef<number | undefined>(undefined);
  // The card can close while the clipboard is still writing: what the write
  // says afterwards is for a card no longer there.
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      window.clearTimeout(reset.current);
    };
  }, []);
  const copy = async () => {
    window.clearTimeout(reset.current);
    try {
      await navigator.clipboard.writeText(id);
      if (!mounted.current) return;
      setCopied(true);
      reset.current = window.setTimeout(() => setCopied(false), 1500);
    } catch {
      if (mounted.current) setCopied('failed');
    }
  };
  return (
    <>
      <span className="mt-0.5 flex items-start gap-2">
        <span className="min-w-0 flex-1 select-all break-all font-mono text-foreground">{id}</span>
        <button
          type="button"
          aria-label={t('adminAccounts.identity.copyId')}
          onClick={() => void copy()}
          className="ui-focus-ring -my-0.5 inline-flex min-h-6 shrink-0 items-center rounded px-1 font-medium text-accent hover:underline [@media(pointer:coarse)]:min-h-11"
        >
          {t(copied === true ? 'adminAccounts.identity.copied' : 'adminAccounts.identity.copy')}
        </button>
      </span>
      <span role="status" className="sr-only">
        {copied === true ? t('adminAccounts.identity.copiedId') : ''}
      </span>
      {copied === 'failed' && (
        <span role="alert" className="mt-1 block text-status-error">
          {t('adminAccounts.identity.copyFailed')}
        </span>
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
  /** The account's full id. */
  id: string;
  shown: Shown;
  /** The account's state when it is not active, in words. */
  state: string | null;
  /** No account has the id now. */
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
            <WarningIcon className="h-3.5 w-3.5 shrink-0 text-status-warning" />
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
