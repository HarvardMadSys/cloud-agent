'use client';

import { useEffect, useLayoutEffect, useRef, type RefObject } from 'react';
import { isComposingText } from '@/lib/keyboardShortcuts';
import { useBackCloses } from '@/lib/backCloses';
import { popupOpenIn, pushLayer } from './escapeLayers';

const FOCUSABLE =
  'button, input:not([type="hidden"]), select, textarea, a[href], summary, [tabindex]';
/**
 * Marks a popup portalled into the dialog's panel with its control's id. The popup handles its own
 * Escape, and Tab moves on from its control.
 */
export const MODAL_POPUP = 'data-modal-popup';
const dialogs: HTMLElement[] = [];
const isolated = new Map<HTMLElement, { count: number; previous: string | null }>();
let previousOverflow = '';

function visible(element: HTMLElement): boolean {
  if (element.matches(':disabled') || element.closest('[hidden], [inert], [aria-hidden="true"]'))
    return false;
  for (let ancestor: HTMLElement | null = element; ancestor; ancestor = ancestor.parentElement) {
    const style = getComputedStyle(ancestor);
    if (
      style.display === 'none' ||
      style.visibility === 'hidden' ||
      style.visibility === 'collapse'
    )
      return false;
    // A closed <details> renders its own summary and nothing else.
    const parent: HTMLElement | null = ancestor.parentElement;
    if (
      parent instanceof HTMLDetailsElement &&
      !parent.open &&
      ancestor !== [...parent.children].find((child) => child.localName === 'summary')
    )
      return false;
  }
  return true;
}

function available(element: HTMLElement): boolean {
  return element.tabIndex >= 0 && visible(element);
}

/** The control that opened the popup an element is in. */
function popupOwner(element: Element | null): HTMLElement | null {
  const popup = element?.closest(`[${MODAL_POPUP}]`);
  return popup ? document.getElementById(popup.getAttribute(MODAL_POPUP) ?? '') : null;
}

/** Whether an open popup inside the dialog closes itself on this Escape first. */
function popupTakesEscape({ target }: KeyboardEvent, panel: HTMLElement): boolean {
  if (!(target instanceof Element) || !panel.contains(target)) return false;
  if (target.closest(`[${MODAL_POPUP}]`)) return true;
  return (
    target.id !== '' &&
    target.getAttribute('aria-expanded') === 'true' &&
    [...panel.querySelectorAll(`[${MODAL_POPUP}]`)].some(
      (popup) => popup.getAttribute(MODAL_POPUP) === target.id,
    )
  );
}

/** Whether focus is in an open menu, which closes on Tab and goes on from its own trigger. */
function popupTakesTab(event: KeyboardEvent, panel: HTMLElement): boolean {
  const focused = document.activeElement;
  return (
    event.key === 'Tab' &&
    focused !== panel &&
    panel.contains(focused) &&
    !popupOwner(focused) &&
    !controls(panel).includes(focused as HTMLElement) &&
    popupOpenIn(panel)
  );
}

/**
 * Makes everything beside `branch` and each of its ancestors inert, except what `keep` accepts,
 * and returns the undo. Marks are counted, so a nested surface that closes never wakes what an
 * outer one still holds.
 */
export function inertOutside(
  branch: HTMLElement,
  keep: (element: HTMLElement) => boolean = () => false,
): () => void {
  const background: HTMLElement[] = [];
  for (let level: HTMLElement | null = branch; level?.parentElement; level = level.parentElement) {
    for (const sibling of level.parentElement.children) {
      if (sibling === level || !(sibling instanceof HTMLElement) || keep(sibling)) continue;
      const held = isolated.get(sibling);
      if (held) held.count += 1;
      else isolated.set(sibling, { count: 1, previous: sibling.getAttribute('inert') });
      sibling.setAttribute('inert', '');
      background.push(sibling);
    }
    if (level.parentElement === document.body) break;
  }
  return () => {
    for (const sibling of background) {
      const held = isolated.get(sibling);
      if (!held || --held.count > 0) continue;
      if (held.previous === null) sibling.removeAttribute('inert');
      else sibling.setAttribute('inert', held.previous);
      isolated.delete(sibling);
    }
  };
}

function controls(panel: HTMLElement): HTMLElement[] {
  const candidates = [...panel.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(
    (element) => available(element) && !element.closest(`[${MODAL_POPUP}]`),
  );
  return candidates.filter((element) => {
    if (!(element instanceof HTMLInputElement) || element.type !== 'radio' || !element.name)
      return true;
    const group = candidates.filter(
      (candidate): candidate is HTMLInputElement =>
        candidate instanceof HTMLInputElement &&
        candidate.type === 'radio' &&
        candidate.name === element.name &&
        candidate.form === element.form,
    );
    return element === (group.find((candidate) => candidate.checked) ?? group[0]);
  });
}

/** Shared focus, keyboard ownership, and background isolation for modal surfaces. */
export function useModalDialog(
  panel: RefObject<HTMLElement>,
  {
    busy = false,
    onClose,
    initialFocus,
    returnFocus,
    backCloses = false,
  }: {
    busy?: boolean;
    onClose: () => void;
    initialFocus?: string;
    /** Use a known opener when pointer activation did not move browser focus. */
    returnFocus?: RefObject<HTMLElement>;
    /** Whether Back closes it on a wide screen too, as on a phone. */
    backCloses?: boolean;
  },
): void {
  const options = useRef({ busy, onClose, initialFocus, returnFocus });
  options.current = { busy, onClose, initialFocus, returnFocus };
  useBackCloses(
    true,
    () => {
      if (!busy) onClose();
    },
    backCloses,
  );

  useEffect(() => {
    const node = panel.current;
    if (!node) return;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const previousTabIndex = node.getAttribute('tabindex');
    if (previousTabIndex === null) node.tabIndex = -1;
    if (!dialogs.length) previousOverflow = document.body.style.overflow;
    dialogs.push(node);
    document.body.style.overflow = 'hidden';
    // Keep the overlay's backdrop interactive; works for non-portaled dialogs too.
    const release = node.parentElement ? inertOutside(node.parentElement) : () => {};
    const isTop = () => dialogs.at(-1) === node;
    const focus = () => {
      const requested = options.current.initialFocus
        ? node.querySelector<HTMLElement>(options.current.initialFocus)
        : null;
      (requested && available(requested) ? requested : (controls(node)[0] ?? node)).focus();
    };
    focus();
    const contain = (event: FocusEvent) => {
      if (isTop() && !node.contains(event.target as Node)) focus();
    };
    const leaveStack = pushLayer({
      level: 'popup',
      take: (event) => {
        // A popup that opens together with the dialog is on the stack before it, and still over it.
        if (!isTop() || popupOpenIn(node) || popupTakesEscape(event, node)) return false;
        if (!options.current.busy) options.current.onClose();
        return undefined;
      },
    });
    const keyboard = (event: KeyboardEvent) => {
      if (!isTop() || popupTakesTab(event, node)) return;
      const composing = isComposingText(event);
      // The layers leave an Escape that drops a word to its field, and nothing behind may hear it.
      if (event.key !== 'Tab' && !(composing && event.key === 'Escape')) return;
      event.stopImmediatePropagation();
      if (composing) return;
      event.preventDefault();
      const items = controls(node);
      const step = event.shiftKey ? -1 : 1;
      const focused = document.activeElement;
      const at = items.indexOf(popupOwner(focused) ?? (focused as HTMLElement));
      let next = at < 0 ? (event.shiftKey ? items.length - 1 : 0) : at + step;
      // A control can refuse focus for a reason the DOM does not show: go on to the next.
      for (let tried = 0; tried < items.length; tried += 1, next += step) {
        const item = items[(next + items.length) % items.length];
        item.focus();
        if (document.activeElement === item) return;
      }
      node.focus();
    };
    document.addEventListener('focusin', contain);
    window.addEventListener('keydown', keyboard, true);
    return () => {
      document.removeEventListener('focusin', contain);
      window.removeEventListener('keydown', keyboard, true);
      leaveStack();
      const index = dialogs.indexOf(node);
      if (index >= 0) dialogs.splice(index, 1);
      release();
      if (!dialogs.length) document.body.style.overflow = previousOverflow;
      if (previousTabIndex === null) node.removeAttribute('tabindex');
      const target = options.current.returnFocus?.current ?? previous;
      const remaining = dialogs.at(-1);
      // Release isolation before restoring focus. A remaining nested surface
      // still owns focus if its parent is removed first.
      if (target?.isConnected && visible(target) && (!remaining || remaining.contains(target)))
        target.focus();
      else if (remaining) (controls(remaining)[0] ?? remaining).focus();
    };
  }, [panel]);

  useLayoutEffect(() => {
    const node = panel.current;
    if (!node || dialogs.at(-1) !== node) return;
    const active = document.activeElement;
    if (!node.contains(active) || (active instanceof HTMLElement && !visible(active)))
      (controls(node)[0] ?? node).focus();
  });
}
