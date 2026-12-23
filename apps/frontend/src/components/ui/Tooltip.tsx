'use client';

import {
  Children,
  cloneElement,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type FocusEvent,
  type MouseEvent,
  type PointerEvent,
  type ReactElement,
  type Ref,
} from 'react';
import { createPortal } from 'react-dom';
import { pageLanguage, popoverContainer } from './anchoredPopover';
import { assignRef } from './menuParts';
import { isComposingText } from '@/lib/keyboardShortcuts';

export const TOOLTIP_DELAY_MS = 500;
/** After a tooltip hides, how long the next one shows without the delay. */
const SKIP_DELAY_MS = 300;
/** Time the pointer has to cross from the control onto its tooltip. */
const LEAVE_GRACE_MS = 100;
const GAP_PX = 6;
const MARGIN_PX = 8;

interface TooltipState {
  timer: number | undefined;
  hovering: boolean;
  focused: boolean;
  expanded: boolean;
  /** Opened by a touch press, so the next press anywhere hides it. */
  touched: boolean;
  /** Shown without the fade, as the next of a row read in one pass. */
  instant: boolean;
  show: (instant?: boolean) => void;
  hide: () => void;
}

/** The one tooltip on screen. */
let shown: TooltipState | null = null;
/** When the pointer last left a tooltip's control. */
let leftAt = Number.NEGATIVE_INFINITY;

/**
 * Escape hides the tooltip on screen and does nothing else. The listener is
 * added once at module load, so it runs before every page's own capture
 * handlers and the press never also stops a run or closes a dialog.
 */
function hideOnEscape(event: KeyboardEvent) {
  if (!shown || event.key !== 'Escape' || isComposingText(event)) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  shown.hide();
}

if (typeof window !== 'undefined') window.addEventListener('keydown', hideOnEscape, true);

function keyboardFocus(element: Element): boolean {
  try {
    return element.matches(':focus-visible');
  } catch {
    // A browser that cannot tell shows no tooltip for focus.
    return false;
  }
}

export type TooltipSide = 'above' | 'below';

/** On the `side` asked for when it fits, else the side with more room. */
function placeBelow(roomAbove: number, roomBelow: number, needed: number, side?: TooltipSide) {
  if (side === 'below' && roomBelow >= needed) return true;
  if (side === 'above' && roomAbove >= needed) return false;
  return roomBelow >= roomAbove;
}

/**
 * Placed inside the viewport, measured from where the tooltip lands at (0, 0),
 * so a transformed ancestor does not offset it.
 */
function place(trigger: HTMLElement | null, tip: HTMLElement | null, side?: TooltipSide) {
  if (!trigger || !tip) return;
  const anchor = trigger.getBoundingClientRect();
  const viewport = window.visualViewport;
  const left0 = viewport?.offsetLeft ?? 0;
  const top0 = viewport?.offsetTop ?? 0;
  const width = viewport?.width ?? window.innerWidth;
  const height = viewport?.height ?? window.innerHeight;
  tip.style.left = '0px';
  tip.style.top = '0px';
  const origin = tip.getBoundingClientRect();
  const below = placeBelow(
    anchor.top - top0,
    top0 + height - anchor.bottom,
    origin.height + GAP_PX + MARGIN_PX,
    side,
  );
  const top = below ? anchor.bottom + GAP_PX : anchor.top - GAP_PX - origin.height;
  const centred = anchor.left + anchor.width / 2 - origin.width / 2;
  const left = Math.max(
    left0 + MARGIN_PX,
    Math.min(centred, left0 + width - MARGIN_PX - origin.width),
  );
  tip.style.left = `${left - origin.left}px`;
  tip.style.top = `${top - origin.top}px`;
}

interface TriggerProps {
  'aria-label'?: string;
  'aria-describedby'?: string;
  'aria-expanded'?: boolean | 'true' | 'false';
  'aria-haspopup'?: boolean | string;
  onPointerEnter?: (event: PointerEvent<HTMLElement>) => void;
  onPointerLeave?: (event: PointerEvent<HTMLElement>) => void;
  onPointerDown?: (event: PointerEvent<HTMLElement>) => void;
  onClick?: (event: MouseEvent<HTMLElement>) => void;
  onFocus?: (event: FocusEvent<HTMLElement>) => void;
  onBlur?: (event: FocusEvent<HTMLElement>) => void;
}

function useTooltipState() {
  const [open, setOpen] = useState(false);
  const state = useRef<TooltipState | null>(null);
  if (state.current === null) {
    const self: TooltipState = {
      timer: undefined,
      hovering: false,
      focused: false,
      expanded: false,
      touched: false,
      instant: false,
      show(instant) {
        window.clearTimeout(self.timer);
        if (self.expanded) return;
        if (shown && shown !== self) shown.hide();
        // Decided as it appears, and kept while it shows: a class that came
        // later would play the fade on a tooltip already there.
        if (shown !== self) self.instant = instant === true;
        shown = self;
        setOpen(true);
      },
      hide() {
        window.clearTimeout(self.timer);
        self.touched = false;
        if (shown === self) shown = null;
        setOpen(false);
      },
    };
    state.current = self;
  }
  return [open, state.current] as const;
}

/**
 * A short label for one control, shown on hover and keyboard focus.
 * Wrap a single element that has an accessible name of its own. When `content`
 * is that `aria-label` the tooltip is hidden from assistive technology;
 * otherwise it becomes the control's `aria-describedby` and stays in the
 * document while hidden. A touch shows it only with `onTouch`, for a control whose press does
 * nothing but say why. `shortcut` is only drawn: the control's
 * `aria-keyshortcuts` gives the keys.
 */
export function Tooltip({
  content,
  side,
  shortcut,
  onTouch = false,
  children,
}: {
  content: string;
  /** The side to show on when it fits. */
  side?: TooltipSide;
  shortcut?: string;
  /** A touch press opens it, until the next press anywhere. */
  onTouch?: boolean;
  children: ReactElement;
}) {
  const id = useId();
  const child = Children.only(children) as ReactElement<TriggerProps>;
  const props = child.props;
  const childRef = (child as unknown as { ref?: Ref<HTMLElement> }).ref;
  const trigger = useRef<HTMLElement | null>(null);
  const tip = useRef<HTMLDivElement>(null);
  const pressedByTouch = useRef(false);
  const [open, self] = useTooltipState();
  const [layer, setLayer] = useState<{ container: HTMLElement | null; lang?: string }>({
    container: null,
  });
  const describes = content !== props['aria-label'];
  // A control's open popup covers what the tooltip says; a plain disclosure
  // keeps its tooltip.
  const popup = props['aria-haspopup'] !== undefined && String(props['aria-haspopup']) !== 'false';
  const expanded = popup && (props['aria-expanded'] === true || props['aria-expanded'] === 'true');
  const visible = open && !expanded;

  const ref = useCallback(
    (element: HTMLElement | null) => {
      trigger.current = element;
      assignRef(childRef, element);
    },
    [childRef],
  );

  useEffect(() => {
    setLayer({
      container: popoverContainer(trigger.current),
      lang: pageLanguage(trigger.current),
    });
    return () => {
      window.clearTimeout(self.timer);
      if (shown === self) shown = null;
    };
  }, [self]);

  // Escape must never be spent on a tooltip that an open popup keeps hidden.
  useLayoutEffect(() => {
    self.expanded = expanded;
    if (expanded) self.hide();
  }, [expanded, self]);

  useLayoutEffect(() => {
    if (!visible) return undefined;
    const follow = () => place(trigger.current, tip.current, side);
    follow();
    window.addEventListener('resize', follow);
    window.addEventListener('scroll', follow, true);
    return () => {
      window.removeEventListener('resize', follow);
      window.removeEventListener('scroll', follow, true);
    };
  }, [visible, content, side, shortcut]);

  // What it explained is over.
  useEffect(() => {
    if (!onTouch && self.touched) self.hide();
  }, [onTouch, self]);

  useEffect(() => {
    if (!visible) return undefined;
    const pressed = () => {
      if (self.touched) self.hide();
    };
    window.addEventListener('pointerdown', pressed, true);
    return () => window.removeEventListener('pointerdown', pressed, true);
  }, [visible, self]);

  const hideUnlessHeld = () => {
    if (!self.hovering && !self.focused) self.hide();
  };
  const leave = () => {
    self.hovering = false;
    window.clearTimeout(self.timer);
    if (shown !== self) return;
    leftAt = Date.now();
    self.timer = window.setTimeout(hideUnlessHeld, LEAVE_GRACE_MS);
  };

  const wrapped = cloneElement(child, {
    ref,
    'aria-describedby': describes
      ? [props['aria-describedby'], id].filter(Boolean).join(' ')
      : props['aria-describedby'],
    onPointerEnter(event: PointerEvent<HTMLElement>) {
      props.onPointerEnter?.(event);
      if (event.pointerType === 'touch') return;
      self.hovering = true;
      window.clearTimeout(self.timer);
      if (shown !== null || Date.now() - leftAt < SKIP_DELAY_MS) self.show(true);
      else self.timer = window.setTimeout(() => self.show(), TOOLTIP_DELAY_MS);
    },
    onPointerLeave(event: PointerEvent<HTMLElement>) {
      props.onPointerLeave?.(event);
      if (event.pointerType !== 'touch') leave();
    },
    onPointerDown(event: PointerEvent<HTMLElement>) {
      props.onPointerDown?.(event);
      pressedByTouch.current = event.pointerType === 'touch';
      self.hide();
    },
    onClick(event: MouseEvent<HTMLElement>) {
      props.onClick?.(event);
      const byTouch = pressedByTouch.current;
      pressedByTouch.current = false;
      if (!onTouch || !byTouch) {
        self.hide();
        return;
      }
      self.show();
      self.touched = true;
    },
    onFocus(event: FocusEvent<HTMLElement>) {
      props.onFocus?.(event);
      if (!keyboardFocus(event.currentTarget)) return;
      self.focused = true;
      self.show();
    },
    onBlur(event: FocusEvent<HTMLElement>) {
      props.onBlur?.(event);
      self.focused = false;
      if (!self.hovering) self.hide();
    },
  } as TriggerProps & { ref: Ref<HTMLElement> });

  return (
    <>
      {wrapped}
      {layer.container &&
        (visible || describes) &&
        createPortal(
          <div
            ref={tip}
            id={id}
            role="tooltip"
            lang={layer.lang}
            hidden={!visible}
            aria-hidden={describes ? undefined : true}
            onPointerEnter={() => {
              self.hovering = true;
              window.clearTimeout(self.timer);
            }}
            onPointerLeave={leave}
            // It fades in each time it is shown, except straight after
            // another one. Opacity only: it is placed by measuring its box.
            className={`${self.instant ? '' : 'ui-enter '}fixed left-0 top-0 z-[110] w-max max-w-[min(18rem,calc(100vw-1rem))] rounded-md bg-foreground px-2 py-1 text-xs leading-snug text-surface shadow-lg`}
          >
            {content}
            {shortcut ? (
              <>
                {' '}
                <kbd className="ml-0.5 rounded bg-surface/15 px-1 font-sans ring-1 ring-inset ring-surface/30">
                  {shortcut}
                </kbd>
              </>
            ) : null}
          </div>,
          layer.container,
        )}
    </>
  );
}
