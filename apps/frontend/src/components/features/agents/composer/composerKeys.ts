import type { KeyboardEvent } from 'react';
import { hasPrimaryModifier, isComposingText } from '@/lib/keyboardShortcuts';
import { onTouchScreen } from '@/lib/touchScreen';

/** Enter as an answer, such as to a menu's marked row, and not as a new line. */
export function isPlainEnter(event: KeyboardEvent<HTMLElement>): boolean {
  if (event.key !== 'Enter' || isComposingText(event.nativeEvent)) return false;
  return !event.shiftKey && !event.altKey;
}

/**
 * Whether Enter sends, with the modifiers held. On a touch screen it breaks the line, as in a
 * phone's messages: a message starts a run and cannot be taken back, and Send is beside the thumb.
 * Cmd or Ctrl on a keyboard attached to it still sends.
 */
export function enterSends({ metaKey, ctrlKey }: { metaKey: boolean; ctrlKey: boolean }): boolean {
  return metaKey || ctrlKey || !onTouchScreen();
}

/**
 * Whether a composer keypress means "send" rather than "newline". Always consumed, even with
 * nothing to send; Shift+Enter breaks the line.
 */
export function isComposerSubmit(event: KeyboardEvent<HTMLElement>): boolean {
  return isPlainEnter(event) && enterSends(event);
}

/**
 * Cmd+Enter on Apple platforms, Ctrl+Enter elsewhere: send into the running turn now rather than
 * after it.
 */
export function isSteerChord(event: KeyboardEvent<HTMLElement>): boolean {
  return isComposerSubmit(event) && hasPrimaryModifier(event);
}
