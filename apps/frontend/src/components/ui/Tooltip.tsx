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
  type MutableRefObject,
  type PointerEvent,
  type ReactElement,
  type Ref,
} from 'react';
import { createPortal } from 'react-dom';
import { pageLanguage, popoverContainer } from './anchoredPopover';

/** How long the pointer rests on a control before its tooltip shows. */
export const TOOLTIP_DELAY_MS = 500;
/**
 * For this long after a tooltip hides, the next one shows without the delay,
 * so the pointer can run along a row of icon buttons reading each one.
 */
const SKIP_DELAY_MS = 300;
/** Time the pointer has to cross from the control onto its tooltip. */
const LEAVE_GRACE_MS = 100;
const GAP_PX = 6;
const MARGIN_PX = 8;

interface TooltipState {
  timer: number | undefined;
  hovering: boolean;
  focused: boolean;
  /** The control's popup is open. */
  expanded: boolean;
  /** Shown without the fade, as the next of a row read in one pass. */
  instant: boolean;
  show: (instant?: boolean) => void;
  hide: () => void;
}

/** The tooltip on screen. There is at most one: showing another hides it. */
let shown: TooltipState | null = null;
/** When the pointer last left a tooltip's control, for `SKIP_DELAY_MS`. */
let leftAt = Number.NEGATIVE_INFINITY;

/**
 * Escape hides the tooltip on screen and does nothing else.
 *
 * The listener is added once, when this module loads in the browser, and is
 * never removed. Page handlers add theirs in effects, which run after any module
 * has loaded, and window capture listeners run in the order they were added. So
 * this one runs first on every page, whichever tooltip mounts first or last: the
 * press that hides a tooltip never also stops the run (`escapeStopsRun.ts`) or
 * closes the step inspector, a menu or a dialog behind it, wherever focus is.
 * It does nothing while no tooltip is shown. A key that ends an IME composition
 * is the field's.
 */
function hideOnEscape(event: KeyboardEvent) {
  if (!shown || event.key !== 'Escape' || event.isComposing || event.keyCode === 229) return;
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

function assignRef<T>(ref: Ref<T> | undefined, value: T | null) {
  if (typeof ref === 'function') ref(value);
  else if (ref) (ref as MutableRefObject<T | null>).current = value;
}

/** Which side of its control a tooltip prefers, where it fits. */
export type TooltipSide = 'above' | 'below';

/**
 * Whether the tooltip goes below its control: on the `side` asked for when it
 * fits there, else on the side with more room, so below a header button and
 * above a composer's.
 */
function placeBelow(roomAbove: number, roomBelow: number, needed: number, side?: TooltipSide) {
  if (side === 'below' && roomBelow >= needed) return true;
  if (side === 'above' && roomAbove >= needed) return false;
  return roomBelow >= roomAbove;
}

/**
 * Beside the control, on the side `placeBelow` chooses, and kept inside the
 * viewport. Measured from where the tooltip lands at (0, 0), so a transformed
 * ancestor, such as a modal dialog it is rendered in, does not offset it.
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

/** What the tooltip reads from, and adds to, the one control it wraps. */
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
        if (shown === self) shown = null;
        setOpen(false);
      },
    };
    state.current = self;
  }
  return [open, state.current] as const;
}

/**
 * A short label for one control, shown beside it on hover and keyboard focus.
 *
 * Wrap a single element that already has an accessible name of its own, such
 * as an icon button with `aria-label`: the tooltip is never the only source of
 * the name. When `content` is that `aria-label`, the tooltip only shows it and
 * is hidden from assistive technology. When it says more, such as a shortcut
 * or what the control does, it becomes the control's `aria-describedby`, and
 * stays in the document while hidden so the description is always there.
 *
 * - The pointer shows it after `TOOLTIP_DELAY_MS`; moving onto the tooltip
 *   keeps it. Touch never shows it, and a tap's focus is not keyboard focus.
 * - Keyboard focus shows it at once.
 * - Pressing, clicking, Escape, or the control's popup opening (its
 *   `aria-haspopup` and `aria-expanded`) hides it until the pointer or focus
 *   comes back.
 *
 * A control with a keyboard shortcut passes it as `shortcut`, written as
 * `shortcutKeys` writes it ("⌘K"), and the tooltip draws it in a keycap after
 * the name. It is not part of the description: the control's own
 * `aria-keyshortcuts` gives the keys, so a tooltip that only adds them to the
 * name stays hidden from assistive technology, and the name is read once.
 */
export function Tooltip({
  content,
  side,
  shortcut,
  children,
}: {
  content: string;
  /**
   * The side to show on when it fits, away from controls on the other side,
   * such as the row above a composer's lower row. By default, the side with
   * more room.
   */
  side?: TooltipSide;
  shortcut?: string;
  children: ReactElement;
}) {
  const id = useId();
  const child = Children.only(children) as ReactElement<TriggerProps>;
  const props = child.props;
  const childRef = (child as unknown as { ref?: Ref<HTMLElement> }).ref;
  const trigger = useRef<HTMLElement | null>(null);
  const tip = useRef<HTMLDivElement>(null);
  const [open, self] = useTooltipState();
  const [layer, setLayer] = useState<{ container: HTMLElement | null; lang?: string }>({
    container: null,
  });
  const describes = content !== props['aria-label'];
  // A menu or dialog opened from the control covers what the tooltip says. A
  // disclosure, such as a side panel's toggle, keeps its tooltip while open.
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
      self.hide();
    },
    onClick(event: MouseEvent<HTMLElement>) {
      props.onClick?.(event);
      self.hide();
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
