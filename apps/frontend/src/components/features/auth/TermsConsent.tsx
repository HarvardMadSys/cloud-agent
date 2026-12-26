'use client';
// The Terms of Service a new account agrees to, read in a dialog over the sign-up form. Only the
// Agree button consents, and an answer belongs to the Terms it was given for: when they change,
// sign-up asks again. Text shown here can be agreed to once its end has been on screen; a link
// elsewhere cannot be measured, and the dialog says so. Statements the deployment asks to confirm
// follow the text, each with its own box, and Agree waits for all of them.
import { useCallback, useEffect, useId, useMemo, useRef, useState, type RefObject } from 'react';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import { DialogCloseButton } from '@/components/ui/DialogCloseButton';
import { ModalLayer } from '@/components/ui/DialogFrame';
import { CheckIcon } from '@/components/ui/icons';
import { SCROLL_AREA, SCROLL_FOCUS } from '@/components/ui/ScrollArea';
import type { ApiSchemas } from '@/lib/api/generated';
import { TermsBody, TermsDates, termsLang, type TextTerms } from './TermsDocument';
import { parseTerms, type ShownTerms } from './termsContent';

type Confirmation = ApiSchemas['SignupConfirmation'];

const NO_CONFIRMATIONS: readonly Confirmation[] = [];
const NONE_CONFIRMED: ReadonlySet<string> = new Set();

type TermsConsentStatus = 'pending' | 'agreed' | 'declined' | 'changed';

interface TermsConsentState {
  terms: ShownTerms;
  confirmations: readonly Confirmation[];
  /** The ids confirmed so far. */
  confirmed: ReadonlySet<string>;
  toggle: (id: string) => void;
  /** Whether every statement is confirmed. */
  complete: boolean;
  agreed: boolean;
  status: TermsConsentStatus;
  open: boolean;
  /** Whether the text's end was on screen, or there is no text to read. */
  reached: boolean;
  opener: RefObject<HTMLButtonElement>;
  show: () => void;
  close: () => void;
  markReached: () => void;
  agree: () => void;
  disagree: () => void;
}

/** The dialog opens by itself once for each version of Terms there is something to read for. */
export function useTermsConsent(
  terms: ShownTerms,
  confirmations: readonly Confirmation[] = NO_CONFIRMATIONS,
): TermsConsentState {
  const [decision, setDecision] = useState<{ key: string; agreed: boolean } | null>(null);
  const [readKey, setReadKey] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const autoOpened = useRef<string | null>(null);
  const [ticked, setTicked] = useState<{ key: string; ids: ReadonlySet<string> } | null>(null);
  const { kind } = terms;
  // A changed statement, like changed Terms, is a new question.
  const key = confirmations.length ? JSON.stringify([terms.key, confirmations]) : terms.key;
  useEffect(() => {
    if (kind === 'none' || autoOpened.current === key) return;
    autoOpened.current = key;
    setOpen(true);
  }, [key, kind]);
  const agreed = decision?.key === key && decision.agreed;
  const reached = kind !== 'text' || readKey === key;
  const confirmed = ticked?.key === key ? ticked.ids : NONE_CONFIRMED;
  const complete = confirmations.every((item) => confirmed.has(item.id));
  let status: TermsConsentStatus = 'pending';
  if (agreed) status = 'agreed';
  else if (decision?.key === key) status = 'declined';
  else if (decision?.agreed) status = 'changed';
  const markReached = useCallback(() => setReadKey(key), [key]);
  return {
    terms,
    confirmations,
    confirmed,
    toggle: (id) => {
      const ids = new Set(confirmed);
      if (!ids.delete(id)) ids.add(id);
      setTicked({ key, ids });
      // Agreeing covered the boxes as they were: a change needs Agree again.
      setDecision(null);
    },
    complete,
    agreed,
    status,
    open,
    reached,
    opener,
    show: () => setOpen(true),
    close: () => setOpen(false),
    markReached,
    agree: () => {
      if (!reached || !complete) return;
      setDecision({ key, agreed: true });
      setOpen(false);
    },
    disagree: () => {
      setDecision({ key, agreed: false });
      setTicked(null);
      setOpen(false);
    },
  };
}

/**
 * Calls `onReached` once the end of the text is on screen. The sentinel is observed against the
 * viewport, so anything clipping it counts; without IntersectionObserver the box's own scroll
 * position decides.
 */
function useEndReached(
  box: RefObject<HTMLElement>,
  end: RefObject<HTMLElement>,
  active: boolean,
  onReached: () => void,
) {
  useEffect(() => {
    const scroller = box.current;
    const sentinel = end.current;
    if (!active || !scroller || !sentinel) return;
    if (typeof IntersectionObserver === 'function') {
      const observer = new IntersectionObserver((entries) => {
        if (entries.some((entry) => entry.isIntersecting)) onReached();
      });
      observer.observe(sentinel);
      return () => observer.disconnect();
    }
    const check = () => {
      if (scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 2) onReached();
    };
    check();
    scroller.addEventListener('scroll', check, { passive: true });
    return () => scroller.removeEventListener('scroll', check);
  }, [box, end, active, onReached]);
}

function ExternalTerms({ url }: { url: string }) {
  const t = useT();
  return (
    <div className="space-y-4 text-[15px] leading-7">
      <p>{t('terms.externalIntro')}</p>
      <a
        className="ui-button ui-button-secondary inline-flex"
        href={url}
        target="_blank"
        rel="noopener noreferrer"
      >
        {t('terms.externalOpen')}
        <span aria-hidden="true">↗</span>
      </a>
    </div>
  );
}

function DialogText({ terms }: { terms: TextTerms }) {
  const model = useMemo(() => parseTerms(terms.text), [terms.text]);
  return (
    <>
      <TermsDates model={model} lang={termsLang(terms)} />
      <div className="mt-5">
        <TermsBody terms={terms} model={model} />
      </div>
    </>
  );
}

function hintFor(consent: TermsConsentState, t: ReturnType<typeof useT>): string {
  if (consent.reached && !consent.complete) return t('terms.confirmHint');
  if (consent.terms.kind === 'url') return t('terms.externalNote');
  if (consent.terms.kind === 'none') return t('terms.noneConsent');
  return consent.reached ? t('terms.reachedEnd') : t('terms.scrollHint');
}

function Confirmations({ consent }: { consent: TermsConsentState }) {
  const { locale, t } = useLocale();
  if (!consent.confirmations.length) return null;
  return (
    <fieldset className="mt-7 min-w-0 border-t border-border pt-5">
      <legend className="float-left mb-3 w-full text-[15.5px] font-semibold text-foreground sm:text-[17px]">
        {t('terms.confirmTitle')}
      </legend>
      <div className="clear-both space-y-2">
        {consent.confirmations.map(({ id, label }) => (
          <label
            key={id}
            className="flex cursor-pointer items-start gap-3 rounded-lg border border-border px-3 py-2.5 text-sm leading-6 text-foreground"
          >
            <input
              type="checkbox"
              className="mt-1 h-4 w-4 shrink-0"
              checked={consent.confirmed.has(id)}
              onChange={() => consent.toggle(id)}
            />
            <span className="min-w-0 break-words">
              {label[locale] ?? label.en ?? Object.values(label)[0]}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function TermsDialog({ consent, scroll }: { consent: TermsConsentState; scroll: { top: number } }) {
  const t = useT();
  const id = useId();
  const box = useRef<HTMLDivElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const { terms } = consent;
  useEndReached(box, end, terms.kind === 'text' && !consent.reached, consent.markReached);
  // Reopening returns to where the reader stopped.
  useEffect(() => {
    if (box.current) box.current.scrollTop = scroll.top;
  }, [scroll]);
  return (
    <ModalLayer
      labelledBy={`${id}-title`}
      describedBy={`${id}-hint`}
      onClose={consent.close}
      initialFocus="[data-terms-text]"
      returnFocus={consent.opener}
      layerClassName="p-2 sm:p-6 [@media(max-height:32rem)]:py-2"
      className="max-w-2xl overflow-hidden rounded-2xl border border-border bg-surface text-foreground shadow-card"
    >
      <div className="flex shrink-0 items-start justify-between gap-4 border-b border-border px-5 pb-4 pt-5 sm:px-8 sm:pt-6 [@media(max-height:32rem)]:py-2.5">
        <h2
          id={`${id}-title`}
          className="font-serif text-2xl font-semibold leading-tight tracking-[-0.02em] sm:text-[28px] [@media(max-height:32rem)]:text-xl"
        >
          {t('terms.title')}
        </h2>
        <DialogCloseButton label={t('terms.close')} onClick={consent.close} />
      </div>
      <div
        ref={box}
        data-terms-text=""
        tabIndex={0}
        role="region"
        aria-label={t('terms.textLabel')}
        onScroll={(event) => {
          scroll.top = event.currentTarget.scrollTop;
        }}
        className={`min-h-[3rem] flex-1 px-5 py-5 sm:px-8 sm:py-6 [@media(max-height:32rem)]:py-3 ${SCROLL_AREA} ${SCROLL_FOCUS}`}
      >
        {terms.kind === 'text' ? (
          <DialogText terms={terms} />
        ) : terms.kind === 'url' ? (
          <ExternalTerms url={terms.url} />
        ) : (
          <p className="text-[15px] leading-7">{t('terms.none')}</p>
        )}
        <div ref={end} aria-hidden="true" className="h-px" />
        <Confirmations consent={consent} />
      </div>
      <div className="flex shrink-0 flex-col gap-3 border-t border-border bg-surface-muted/50 px-5 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-8 [@media(max-height:32rem)]:gap-2 [@media(max-height:32rem)]:py-2.5">
        <p
          id={`${id}-hint`}
          aria-live="polite"
          className="text-[13px] leading-5 text-secondary [@media(max-height:32rem)]:text-xs [@media(max-height:32rem)]:leading-4"
        >
          {hintFor(consent, t)}
        </p>
        <div className="grid grid-cols-2 gap-2 sm:flex sm:shrink-0">
          <button
            type="button"
            className="ui-button ui-button-secondary"
            onClick={consent.disagree}
          >
            {t('terms.disagreeButton')}
          </button>
          <button
            type="button"
            className="ui-button ui-button-primary"
            disabled={!consent.reached || !consent.complete}
            onClick={consent.agree}
          >
            {t('terms.agreeButton')}
          </button>
        </div>
      </div>
    </ModalLayer>
  );
}

const STATUS_KEYS = {
  pending: 'terms.statusPending',
  agreed: 'terms.statusAgreed',
  declined: 'terms.statusDeclined',
  changed: 'terms.statusChanged',
} as const;

function StatusIcon({ agreed }: { agreed: boolean }) {
  return (
    <span
      aria-hidden="true"
      className={`mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full ${agreed ? 'bg-status-success/15 text-status-success' : 'bg-accent/10 text-accent'}`}
    >
      {agreed ? (
        <CheckIcon />
      ) : (
        <svg
          viewBox="0 0 16 16"
          className="h-4 w-4"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
        >
          <path d="M4.5 2.5h5l2.5 2.5v8.5h-7.5zM6.5 7.5h3.5M6.5 10h3.5" strokeLinejoin="round" />
        </svg>
      )}
    </span>
  );
}

export function TermsConsent({ consent }: { consent: TermsConsentState }) {
  const t = useT();
  // One scroll position per version of the Terms, kept while the dialog is closed.
  const { key } = consent.terms;
  const scroll = useMemo(() => ({ top: 0, key }), [key]);
  return (
    <div
      className={`flex flex-wrap items-center gap-3 rounded-xl border p-3.5 ${consent.agreed ? 'border-status-success/40 bg-status-success/[0.06]' : 'border-border bg-surface-muted/60'}`}
    >
      <div className="flex min-w-[12rem] flex-1 items-start gap-3">
        <StatusIcon agreed={consent.agreed} />
        <div className="min-w-0">
          <p className="text-sm font-medium text-foreground">{t('terms.title')}</p>
          <p aria-live="polite" className="mt-0.5 text-[13px] leading-5 text-secondary">
            {t(STATUS_KEYS[consent.status])}
          </p>
        </div>
      </div>
      <button
        ref={consent.opener}
        type="button"
        className="ui-button ui-button-secondary shrink-0"
        onClick={consent.show}
      >
        {consent.agreed ? t('terms.readAgain') : t('terms.read')}
      </button>
      {consent.open && <TermsDialog consent={consent} scroll={scroll} />}
    </div>
  );
}
