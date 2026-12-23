import type { KeyboardEvent } from 'react';
import { hasPrimaryModifier, isComposingText } from '@/lib/keyboardShortcuts';

/**
 * Whether a composer keypress means "send" rather than "newline". Always consumed, even with
 * nothing to send; Shift+Enter breaks the line.
 */
export function isComposerSubmit(event: KeyboardEvent<HTMLElement>): boolean {
  if (event.key !== 'Enter' || isComposingText(event.nativeEvent)) return false;
  return !event.shiftKey && !event.altKey;
}

/**
 * Cmd+Enter on Apple platforms, Ctrl+Enter elsewhere: send into the running turn now rather than
 * after it.
 */
export function isSteerChord(event: KeyboardEvent<HTMLElement>): boolean {
  return isComposerSubmit(event) && hasPrimaryModifier(event);
}
