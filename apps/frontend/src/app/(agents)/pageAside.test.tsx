// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { usePageAside } from './pageAside';

const slides: { cancel: ReturnType<typeof vi.fn>; onfinish: (() => void) | null }[] = [];
const animate = vi.fn((_keyframes: Keyframe[]) => {
  slides.push({ cancel: vi.fn(), onfinish: null });
  return slides.at(-1) as unknown as Animation;
});

beforeEach(() => {
  slides.length = 0;
  Object.assign(HTMLElement.prototype, { animate });
  vi.stubGlobal('matchMedia', () => ({ matches: false }));
});
afterEach(() => {
  delete (HTMLElement.prototype as Partial<HTMLElement>).animate;
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

const list = { current: document.createElement('div') };
function aside(under: boolean, open: boolean) {
  const page = document.createElement('div');
  return renderHook(
    (props: { under: boolean; open: boolean }) => {
      const hook = usePageAside(props.under, props.open, list);
      Object.assign(hook.page, { current: page });
      return hook.uncovered;
    },
    { initialProps: { under, open } },
  );
}

it('shows the list until the page is back over it', () => {
  const { result, rerender } = aside(true, true);
  expect(result.current).toBe(true);
  rerender({ under: true, open: false });
  expect(animate).toHaveBeenCalledOnce();
  expect(result.current).toBe(true);
  act(() => slides[0].onfinish?.());
  expect(result.current).toBe(false);
});

it('moves nothing when the window grows and the list stands beside the page', () => {
  const { result, rerender } = aside(true, true);
  rerender({ under: false, open: false });
  expect(animate).not.toHaveBeenCalled();
  expect(result.current).toBe(false);
});

it('ends a slide when the window grows meanwhile', () => {
  const { result, rerender } = aside(true, true);
  rerender({ under: true, open: false });
  rerender({ under: false, open: false });
  expect(slides[0].cancel).toHaveBeenCalled();
  expect(result.current).toBe(false);
});
