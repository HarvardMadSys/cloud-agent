// @vitest-environment jsdom
import type { KeyboardEvent } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { stubMedia } from '@/lib/mediaTestSupport';
import { onPlatform } from '@/lib/platformTestSupport';
import { isComposerSubmit, isPlainEnter, isSteerChord } from './composerKeys';

afterEach(() => vi.unstubAllGlobals());

function enter(modifiers: Partial<Record<'metaKey' | 'ctrlKey' | 'shiftKey', boolean>>) {
  return {
    key: 'Enter',
    metaKey: false,
    ctrlKey: false,
    shiftKey: false,
    altKey: false,
    ...modifiers,
    nativeEvent: { isComposing: false, keyCode: 13 },
  } as unknown as KeyboardEvent<HTMLElement>;
}

it.each([
  ['MacIntel', { metaKey: true }, { ctrlKey: true }],
  ['Win32', { ctrlKey: true }, { metaKey: true }],
])(
  'steers on %s with %j+Enter only; %j+Enter is still a plain send',
  (platform, primary, other) => {
    onPlatform(platform);
    expect(isSteerChord(enter(primary))).toBe(true);
    expect(isSteerChord(enter(other))).toBe(false);
    expect(isSteerChord(enter({ ...primary, shiftKey: true }))).toBe(false);
    expect(isComposerSubmit(enter(other))).toBe(true);
  },
);

it('breaks the line with Enter on a touch screen, and still sends with Cmd or Ctrl', () => {
  expect(isComposerSubmit(enter({}))).toBe(true);

  stubMedia((query) => query === '(pointer: coarse)');
  expect(isComposerSubmit(enter({}))).toBe(false);
  expect(isComposerSubmit(enter({ metaKey: true }))).toBe(true);
  expect(isComposerSubmit(enter({ ctrlKey: true }))).toBe(true);
  // A menu's marked row is chosen with it as before.
  expect(isPlainEnter(enter({}))).toBe(true);
});
