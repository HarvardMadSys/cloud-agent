// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import {
  isTrajectoryPrefix,
  DEFAULT_KEYBOARD_SHORTCUTS,
  chordAriaLabel,
  chordLabel,
  hasPrimaryModifier,
  isApplePlatform,
  isFreshEscape,
  matchesShortcut,
  shortcutAriaLabel,
  shortcutKeys,
  shortcutLabel,
  trajectoryKeyAction,
} from './keyboardShortcuts';
import { onPlatform } from './platformTestSupport';

type Hinted = Navigator & { userAgentData?: { platform: string } };

afterEach(() => {
  delete (navigator as Hinted).userAgentData;
});

function press(init: KeyboardEventInit): KeyboardEvent {
  return new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init });
}

/** Chromium's user-agent client hint, which jsdom does not have. */
function hint(platform: string) {
  Object.defineProperty(navigator, 'userAgentData', { value: { platform }, configurable: true });
}

describe('the primary modifier', () => {
  it.each([
    ['MacIntel', true],
    ['iPhone', true],
    ['iPad', true],
    ['Win32', false],
    ['Linux x86_64', false],
    ['', false],
  ])('reads %j as Apple: %s', (platform, apple) => {
    onPlatform(platform);
    expect(isApplePlatform()).toBe(apple);
  });

  it('prefers the user-agent hint where the browser gives one', () => {
    onPlatform('Win32');
    hint('macOS');
    expect(isApplePlatform()).toBe(true);
    onPlatform('MacIntel');
    hint('Windows');
    expect(isApplePlatform()).toBe(false);
    hint('');
    expect(isApplePlatform()).toBe(true);
  });

  it('is Command alone on a Mac and Control alone elsewhere', () => {
    onPlatform('MacIntel');
    expect(hasPrimaryModifier({ metaKey: true, ctrlKey: false })).toBe(true);
    expect(hasPrimaryModifier({ metaKey: false, ctrlKey: true })).toBe(false);
    expect(hasPrimaryModifier({ metaKey: true, ctrlKey: true })).toBe(false);
    onPlatform('Win32');
    expect(hasPrimaryModifier({ metaKey: false, ctrlKey: true })).toBe(true);
    expect(hasPrimaryModifier({ metaKey: true, ctrlKey: false })).toBe(false);
    expect(hasPrimaryModifier({ metaKey: true, ctrlKey: true })).toBe(false);
  });
});

describe('app shortcuts', () => {
  it('leave Control+K and Control+B to text fields on a Mac', () => {
    onPlatform('MacIntel');
    // Kill to the end of the line, and back one character.
    expect(
      matchesShortcut(press({ key: 'k', ctrlKey: true }), DEFAULT_KEYBOARD_SHORTCUTS.search),
    ).toBe(false);
    expect(
      matchesShortcut(press({ key: 'b', ctrlKey: true }), DEFAULT_KEYBOARD_SHORTCUTS.sidebar),
    ).toBe(false);
    expect(
      matchesShortcut(press({ key: 'k', metaKey: true }), DEFAULT_KEYBOARD_SHORTCUTS.search),
    ).toBe(true);
    expect(
      matchesShortcut(press({ key: 'b', metaKey: true }), DEFAULT_KEYBOARD_SHORTCUTS.sidebar),
    ).toBe(true);
  });

  it('answer to Control, not the Windows key, elsewhere', () => {
    onPlatform('Win32');
    expect(
      matchesShortcut(press({ key: 'k', ctrlKey: true }), DEFAULT_KEYBOARD_SHORTCUTS.search),
    ).toBe(true);
    expect(
      matchesShortcut(press({ key: 'k', metaKey: true }), DEFAULT_KEYBOARD_SHORTCUTS.search),
    ).toBe(false);
  });

  it('are labelled with the modifier they answer to', () => {
    const binding = { key: 'b', shift: true };
    expect(shortcutLabel(binding, true)).toBe('⌘ + Shift + B');
    expect(shortcutLabel(DEFAULT_KEYBOARD_SHORTCUTS.search!, false)).toBe('Ctrl + K');
    expect(shortcutAriaLabel(binding, true)).toBe('Meta+Shift+B');
    expect(shortcutAriaLabel(DEFAULT_KEYBOARD_SHORTCUTS.search, false)).toBe('Control+K');
    expect(shortcutAriaLabel(null, true)).toBeUndefined();
    expect(chordLabel('Enter', true)).toBe('⌘ + Enter');
    expect(chordLabel('Enter', false)).toBe('Ctrl + Enter');
    expect(chordAriaLabel('Enter', true)).toBe('Meta+Enter');
    expect(chordAriaLabel('Enter', false)).toBe('Control+Enter');
  });

  it('are written short for a tooltip’s keycap, without spaces', () => {
    expect(shortcutKeys(DEFAULT_KEYBOARD_SHORTCUTS.search!, true)).toBe('⌘K');
    expect(shortcutKeys({ key: 'b', shift: true }, true)).toBe('⇧⌘B');
    expect(shortcutKeys(DEFAULT_KEYBOARD_SHORTCUTS.search!, false)).toBe('Ctrl+K');
    expect(shortcutKeys({ key: 'b', shift: true }, false)).toBe('Ctrl+Shift+B');
  });
});

describe('a fresh Escape', () => {
  it('is an Escape press nothing has used', () => {
    expect(isFreshEscape(press({ key: 'Escape' }))).toBe(true);
  });

  it('is not another key', () => {
    expect(isFreshEscape(press({ key: 'Enter' }))).toBe(false);
    expect(isFreshEscape(press({ key: 'Esc' }))).toBe(false);
  });

  it('is not a held key repeating', () => {
    expect(isFreshEscape(press({ key: 'Escape', repeat: true }))).toBe(false);
  });

  it('is not one an earlier handler prevented', () => {
    const event = press({ key: 'Escape' });
    event.preventDefault();
    expect(isFreshEscape(event)).toBe(false);
  });
});

describe('the Trajectory’s keys', () => {
  it('name an action for each bare key', () => {
    expect(trajectoryKeyAction(press({ key: 'j' }))).toBe('nextStep');
    expect(trajectoryKeyAction(press({ key: 'k' }))).toBe('previousStep');
    expect(trajectoryKeyAction(press({ key: ']' }))).toBe('nextRun');
    expect(trajectoryKeyAction(press({ key: '[' }))).toBe('previousRun');
    expect(trajectoryKeyAction(press({ key: 'e' }))).toBe('nextError');
    expect(trajectoryKeyAction(press({ key: 'c' }))).toBe('copyStep');
    expect(trajectoryKeyAction(press({ key: '?', shiftKey: true }))).toBe('help');
    expect(trajectoryKeyAction(press({ key: '/' }))).toBe('search');
    expect(trajectoryKeyAction(press({ key: 'o' }))).toBe('toggleSection');
    expect(trajectoryKeyAction(press({ key: 'O', shiftKey: true }))).toBe('toggleSections');
    expect(trajectoryKeyAction(press({ key: '1' }))).toBe('showChat');
    expect(trajectoryKeyAction(press({ key: '2' }))).toBe('showTrajectory');
    expect(trajectoryKeyAction(press({ key: '3' }))).toBe('showContext');
  });

  it('find / and the digits where a layout has them on Shift', () => {
    expect(trajectoryKeyAction(press({ key: '/', shiftKey: true }))).toBe('search');
    expect(trajectoryKeyAction(press({ key: '1', shiftKey: true }))).toBe('showChat');
  });

  it('name a filter with the letter after f, which means nothing alone', () => {
    expect(isTrajectoryPrefix(press({ key: 'f' }))).toBe(true);
    // Control+F and Command+F are the browser's find.
    expect(isTrajectoryPrefix(press({ key: 'f', ctrlKey: true }))).toBe(false);
    expect(trajectoryKeyAction(press({ key: 'f' }))).toBeNull();
    expect(trajectoryKeyAction(press({ key: 'e' }), true)).toBe('filterErrors');
    expect(trajectoryKeyAction(press({ key: 't' }), true)).toBe('filterTools');
    expect(trajectoryKeyAction(press({ key: 'm' }), true)).toBe('filterAssistant');
    expect(trajectoryKeyAction(press({ key: 't' }))).toBeNull();
    expect(trajectoryKeyAction(press({ key: 'j' }), true)).toBe('nextStep');
  });

  it('leave chords, Shift on a letter, a key in use and IME input to others', () => {
    // Control+J and Command+J are the workspace's chord.
    expect(trajectoryKeyAction(press({ key: 'j', ctrlKey: true }))).toBeNull();
    expect(trajectoryKeyAction(press({ key: 'j', metaKey: true }))).toBeNull();
    expect(trajectoryKeyAction(press({ key: 'e', altKey: true }))).toBeNull();
    expect(trajectoryKeyAction(press({ key: 'J', shiftKey: true }))).toBeNull();
    expect(trajectoryKeyAction(press({ key: 'Escape' }))).toBeNull();
    expect(trajectoryKeyAction(press({ key: 'j', isComposing: true }))).toBeNull();
    const used = press({ key: 'j' });
    used.preventDefault();
    expect(trajectoryKeyAction(used)).toBeNull();
  });
});
