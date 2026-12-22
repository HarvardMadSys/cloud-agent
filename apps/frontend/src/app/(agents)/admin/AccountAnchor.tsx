'use client';
// The parts every admin page draws around an account's name: its initial,
// which opens the account's card on a tap, the name, the mark for a name
// another account also has, and the card with the full id. `AccountName` draws
// the name from what is known of the account; People's rows draw their own
// name, in their own columns, around the same parts.
//
// The card opens on hover after a pause, on keyboard focus at once, and on a
// click or tap on the initial (or on the name, when it is a button). Escape
// closes it wherever focus is, and so does a press anywhere else.
import Link from 'next/link';
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FocusEvent,
  type PointerEvent,
  type ReactNode,
  type Ref,
  type RefObject,
} from 'react';
import { useAnchoredPopover } from '@/components/ui/anchoredPopover';
import type { Translator } from '@/lib/i18n/translate';
import { AccountCard, Initial, SameNameMark, type SameName, type Shown } from './AccountCard';

/** How long the pointer rests on a name before its card opens, and may take to reach it. */
export const OPEN_DELAY_MS = 300;
export const CLOSE_DELAY_MS = 150;

/**
 * What opened the card. One a click opened stays open until a second click,
 * Escape or a press elsewhere; a click on a card hover or focus opened keeps it.
 */
type Opener = 'hover' | 'focus' | 'click';

/** The card on screen; opening another closes it. */
let shownCard: (() => void) | null = null;

/** While the card is open: Escape closes it, and so does a press outside the name and card. */
function useDismiss(
  open: boolean,
  close: () => void,
  wrapper: RefObject<HTMLElement | null>,
  card: RefObject<HTMLElement | null>,
  returnFocus: () => void,
) {
  useEffect(() => {
    if (!open) return;
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      // The card goes first: the same key does not also close a dialog or clear a search.
      event.preventDefault();
      event.stopPropagation();
      // Focus in the card would go with it, so it returns to the name; focus
      // anywhere else, the name included, stays where it is.
      const inCard = !!card.current?.contains(document.activeElement);
      close();
      if (inCard) returnFocus();
    };
    const onPress = (event: globalThis.PointerEvent) => {
      if (!wrapper.current?.contains(event.target as Node | null)) close();
    };
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('pointerdown', onPress, true);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      document.removeEventListener('pointerdown', onPress, true);
    };
  }, [open, close, wrapper, card, returnFocus]);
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
  useDismiss(open, close, wrapper, card, returnFocus);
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
      // A press's focus is not a keyboard's: the press itself opens the page,
      // or its click opens the card. Nor is the name taking focus back.
      const quiet = pressed.current || returning.current;
      pressed.current = false;
      returning.current = false;
      if (!quiet) show('focus');
    },
    onBlur(event: FocusEvent) {
      if (!wrapper.current?.contains(event.relatedTarget as Node | null)) close();
    },
  };
  return { open, toggle, wrapper, trigger, card, handlers };
}

const TRIGGER =
  'ui-focus-ring flex min-w-0 items-baseline gap-1.5 overflow-hidden rounded-sm text-left';

/**
 * The initial as a button, the way in for touch, where a name only follows
 * its link. Keyboard focus on the name opens the card already, so Tab passes
 * the initial by.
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
      // A larger target than the circle it draws, without moving what is beside it.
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
  className = '',
}: {
  /** The account's full id, which the card shows. */
  id: string;
  /** How the page names the account, which the card repeats. */
  shown: Shown;
  /** The account's page, which the name links to; without one, the name opens the card. */
  href: string | null;
  /** No account has the id now. */
  missing: boolean;
  /** The account's state when it cannot act, in words, for the card. */
  state: string | null;
  same: SameName | null;
  t: Translator;
  lang?: string;
  /** What the name says. */
  name: ReactNode;
  /** The name's accessible name, where its text alone would not tell it apart. */
  nameLabel?: string;
  nameClassName?: string;
  /** Between the name and the same-name mark, such as People's Admin badge. */
  badge?: ReactNode;
  /** After the mark, such as the account's state. */
  children?: ReactNode;
  className?: string;
}) {
  const { open, toggle, wrapper, trigger, card, handlers } = useCardState();
  const style = useAnchoredPopover(open, trigger, card, { width: 288, preferredHeight: 220 });
  const nameClass = `${TRIGGER} ${nameClassName}`;
  return (
    <span
      ref={wrapper}
      lang={lang}
      className={`inline-flex min-w-0 max-w-full items-center gap-1.5 align-bottom ${className}`}
      // A page that lifts the name over its row (Usage, the audit log) lifts each
      // row's name alike; the open card's name goes above them all.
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
