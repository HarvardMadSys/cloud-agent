// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { UI_DURATION_FAST_MS } from '@/lib/motion';
import { OutcomeMessage } from './OutcomeMessage';

const LINE = 40;
const CUT = 160;
const LINES = Array.from({ length: 40 }, (_, at) => `Line ${at + 1}.`);
const animate = HTMLElement.prototype.animate;
let faded: { words: string; duration: unknown }[] = [];
let reduced = false;

/** The message's lines stand one under another, 40 px each; a box takes what is in it. */
function rect(element: Element): DOMRect {
  const items = [...document.querySelectorAll('li')];
  const within = items.filter((item) => element.contains(item) || item.contains(element));
  const first = items.indexOf(within[0]);
  const box = { top: first * LINE, bottom: (first + within.length) * LINE };
  if (element.className.includes('max-h-40')) box.bottom = CUT;
  return { ...box, height: box.bottom - box.top } as DOMRect;
}

beforeEach(() => {
  faded = [];
  reduced = false;
  vi.stubGlobal('matchMedia', () => ({ matches: reduced }));
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    return rect(this);
  });
  vi.spyOn(Element.prototype, 'scrollHeight', 'get').mockReturnValue(LINES.length * LINE);
  vi.spyOn(Element.prototype, 'clientHeight', 'get').mockReturnValue(CUT);
  HTMLElement.prototype.animate = function (this: HTMLElement, _: unknown, timing: unknown) {
    const { duration } = timing as KeyframeAnimationOptions;
    faded.push({ words: this.textContent?.trim() ?? '', duration });
    return {} as Animation;
  } as typeof animate;
});

afterEach(() => {
  cleanup();
  HTMLElement.prototype.animate = animate;
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const show = () =>
  render(
    <LocaleProvider>
      <OutcomeMessage text={LINES.map((line) => `- ${line}`).join('\n')} />
    </LocaleProvider>,
  );

it('fades in the lines Show more reveals, as far as they are in view', () => {
  show();
  fireEvent.click(screen.getByRole('button', { name: 'Show more' }));
  // Four lines were there; the window shows 768 px.
  expect(faded.map(({ words }) => words)).toEqual(LINES.slice(4, 20));

  fireEvent.click(screen.getByRole('button', { name: 'Show less' }));
  expect(faded).toHaveLength(16);
});

it('fades them quickly with reduced motion', () => {
  reduced = true;
  show();
  fireEvent.click(screen.getByRole('button', { name: 'Show more' }));
  expect(new Set(faded.map(({ duration }) => duration))).toEqual(new Set([UI_DURATION_FAST_MS]));
});
