import type { KeyboardEvent } from 'react';
import { hasPrimaryModifier } from '@/lib/keyboardShortcuts';

/** What some browsers report, without `isComposing`, for the Enter that commits an IME's word. */
const IME_KEY_CODE = 229;

/**
 * Whether a composer keypress means "send" rather than "newline". Always consumed, even with
 * nothing to send; Shift+Enter breaks the line.
 */
export function isComposerSubmit(event: KeyboardEvent<HTMLElement>): boolean {
  const { isComposing, keyCode } = event.nativeEvent;
  if (event.key !== 'Enter' || isComposing || keyCode === IME_KEY_CODE) return false;
  return !event.shiftKey && !event.altKey;
}

/**
 * Cmd+Enter on Apple platforms, Ctrl+Enter elsewhere: send into the running turn now rather than
 * after it.
 */
export function isSteerChord(event: KeyboardEvent<HTMLElement>): boolean {
  return isComposerSubmit(event) && hasPrimaryModifier(event);
}
