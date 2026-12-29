'use client';
// The card opens on hover after a pause, on keyboard focus at once, and on a click or tap on the
// initial (or on the name, when it is a button). Escape closes it wherever focus is, and so does a
// press anywhere else.
import Link from 'next/link';
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type PointerEvent,
  type ReactNode,
  type Ref,
  type RefObject,
} from 'react';
import { useAnchoredPopover } from '@/components/ui/anchoredPopover';
import { useDismissOutside } from '@/components/ui/useDismissOutside';
import type { Translator } from '@/lib/i18n/translate';
import { AccountCard, Initial, SameNameMark, type SameName, type Shown } from './AccountCard';

export const OPEN_DELAY_MS = 300;
export const CLOSE_DELAY_MS = 150;

/**
 * What opened the card. One a click opened stays open until a second click, Escape or a press
 * elsewhere; a click on a card hover or focus opened keeps it.
 */
type Opener = 'hover' | 'focus' | 'click';

/** The card on screen; opening another closes it. */
let shownCard: (() => void) | null = null;

/**
 * Not `useTopLayerEscape`, which gives the trigger focus: closing a card that hover opened leaves
 * focus where it is.
 */
function useCardEscape(
  open: boolean,
  close: () => void,
  card: RefObject<HTMLElement | null>,
  returnFocus: () => void,
) {
  useEffect(() => {
    if (!open) return;
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      // The same key does not also close a dialog or clear a search.
      event.preventDefault();
      event.stopPropagation();
      // Focus in the card would go with it, so it returns to the name.
      const inCard = !!card.current?.contains(document.activeElement);
      close();
      if (inCard) returnFocus();
    };
    document.addEventListener('keydown', onKey, true);
    return () => document.removeEventListener('keydown', onKey, true);
  }, [open, close, card, returnFocus]);
}

function useCardState() {
  const [open, setOpen] = useState(false);
  const timer = useRef<number | undefined>(undefined);
  const pressTimer = useRef<number | undefined>(undefined);
  const wrapper = useRef<HTMLSpanElement>(null);
  const trigger = useRef<HTMLElement>(null);
  const card = useRef<HTMLSpanElement>(null);
  const opener = useRef<Opener | null>(null);
  const pressed = useRef(false);
  const returning = useRef(false);
  const close = useCallback(() => {
    window.clearTimeout(timer.current);
    opener.current = null;
    setOpen(false);
  }, []);
  const show = useCallback(
    (how: Opener) => {
      window.clearTimeout(timer.current);
      if (shownCard && shownCard !== close) shownCard();
      shownCard = close;
      opener.current ??= how;
      setOpen(true);
    },
    [close],
  );
  const returnFocus = useCallback(() => {
    // The name taking focus back is not a keyboard's focus, which would open the card again.
    returning.current = true;
    trigger.current?.focus();
  }, []);
  useDismissOutside(open, [wrapper], close);
  useCardEscape(open, close, card, returnFocus);
  useEffect(
    () => () => {
      window.clearTimeout(timer.current);
      window.clearTimeout(pressTimer.current);
      if (shownCard === close) shownCard = null;
    },
    [close],
  );
  const toggle = () => {
    if (opener.current === 'click') {
      close();
      return;
    }
    show('click');
    opener.current = 'click';
  };
  const handlers = {
    onPointerEnter(event: PointerEvent) {
      if (event.pointerType === 'touch') return;
      window.clearTimeout(timer.current);
      if (!open) timer.current = window.setTimeout(() => show('hover'), OPEN_DELAY_MS);
    },
    onPointerLeave(event: PointerEvent) {
      if (event.pointerType === 'touch') return;
      window.clearTimeout(timer.current);
      if (opener.current === 'click' || wrapper.current?.contains(document.activeElement)) return;
      timer.current = window.setTimeout(close, CLOSE_DELAY_MS);
    },
    onPointerDown() {
      // Focus moves during the press, before this task ends.
      pressed.current = true;
      window.clearTimeout(pressTimer.current);
      pressTimer.current = window.setTimeout(() => {
        pressed.current = false;
      });
    },
    onFocus() {
      // A press's focus is not a keyboard's: the press itself opens the page, or its click opens
      // the card.
      const quiet = pressed.current || returning.current;
      pressed.current = false;
      returning.current = false;
      if (!quiet) show('focus');
    },
  };
  return { open, toggle, wrapper, trigger, card, handlers };
}

const TRIGGER =
  'ui-focus-ring flex min-w-0 items-baseline gap-1.5 overflow-hidden rounded-sm text-left';
/** Moves nothing around it. */
const REACH = '[@media(pointer:coarse)]:-my-3 [@media(pointer:coarse)]:py-3';

/**
 * The way in for touch, where a name only follows its link. Keyboard focus on the name opens the
 * card already, so Tab passes the initial by.
 */
function InitialButton({
  text,
  label,
  open,
  onClick,
}: {
  text: string;
  label: string;
  open: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      tabIndex={-1}
      aria-label={label}
      aria-expanded={open}
      onClick={onClick}
      className="-m-0.5 inline-flex shrink-0 rounded-full p-0.5 [@media(pointer:coarse)]:-m-1.5 [@media(pointer:coarse)]:p-1.5"
    >
      <Initial text={text} />
    </button>
  );
}

export function AccountAnchor({
  id,
  shown,
  href,
  missing,
  state,
  same,
  t,
  lang,
  name,
  nameLabel,
  nameClassName = '',
  badge,
  children,
  reach = false,
  className = '',
}: {
  id: string;
  shown: Shown;
  /** Without one, the name opens the card. */
  href: string | null;
  missing: boolean;
  state: string | null;
  same: SameName | null;
  t: Translator;
  lang?: string;
  name: ReactNode;
  /** Where the name's text alone would not tell it apart. */
  nameLabel?: string;
  nameClassName?: string;
  badge?: ReactNode;
  children?: ReactNode;
  /** A finger's target of 44px, for a list whose rows leave room for it. */
  reach?: boolean;
  className?: string;
}) {
  const { open, toggle, wrapper, trigger, card, handlers } = useCardState();
  const style = useAnchoredPopover(open, trigger, card, { width: 288, preferredHeight: 220 });
  const nameClass = `${TRIGGER} ${reach ? REACH : ''} ${nameClassName}`;
  return (
    <span
      ref={wrapper}
      lang={lang}
      className={`inline-flex min-w-0 max-w-full items-center gap-1.5 align-bottom ${className}`}
      // A page may lift each row's name over its row; the open card goes above them all.
      style={open ? { zIndex: 110 } : undefined}
      {...handlers}
    >
      {href ? (
        <InitialButton
          text={shown.primary}
          label={t('adminAccounts.identity.about', { label: shown.primary })}
          open={open}
          onClick={toggle}
        />
      ) : (
        <Initial text={null} />
      )}
      {href ? (
        <Link
          ref={trigger as Ref<HTMLAnchorElement>}
          href={href}
          aria-label={nameLabel}
          className={nameClass}
        >
          {name}
        </Link>
      ) : (
        <button
          ref={trigger as Ref<HTMLButtonElement>}
          type="button"
          aria-expanded={open}
          aria-label={nameLabel}
          onClick={toggle}
          className={nameClass}
        >
          {name}
        </button>
      )}
      {badge}
      {same && <SameNameMark t={t} />}
      {children}
      {open && (
        <AccountCard
          id={id}
          shown={shown}
          state={state}
          missing={missing}
          same={same}
          t={t}
          style={style}
          cardRef={card}
        />
      )}
    </span>
  );
}
