// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { SLIDING_INDICATOR, SLIDING_STRIP, useSlidingIndicator } from './useSlidingIndicator';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function Strip({ current }: { current: string }) {
  const rule = useSlidingIndicator<HTMLElement>(current);
  return (
    <nav ref={rule.strip} className={SLIDING_STRIP}>
      {['a', 'b'].map((tab) => (
        <button key={tab} data-tab={tab} aria-current={tab === current ? 'page' : undefined}>
          {tab}
        </button>
      ))}
      <span ref={rule.indicator} aria-hidden="true" className={SLIDING_INDICATOR} />
    </nav>
  );
}

/** Gives the two tabs a layout: 40px wide and 30px tall, `b` 56px along. */
function layOut() {
  const left = (element: HTMLElement) => (element.dataset.tab === 'b' ? 56 : 0);
  const tab = (element: HTMLElement) => element.dataset.tab !== undefined;
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockImplementation(function (
    this: HTMLElement,
  ) {
    return tab(this) ? 40 : 0;
  });
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (
    this: HTMLElement,
  ) {
    return tab(this) ? 30 : 0;
  });
  vi.spyOn(HTMLElement.prototype, 'offsetLeft', 'get').mockImplementation(function (
    this: HTMLElement,
  ) {
    return left(this);
  });
  vi.spyOn(HTMLElement.prototype, 'offsetParent', 'get').mockImplementation(function (
    this: HTMLElement,
  ) {
    return tab(this) ? this.parentElement : null;
  });
}

describe('useSlidingIndicator', () => {
  it('leaves each tab its own rule where nothing can be measured', () => {
    const { container } = render(<Strip current="a" />);
    expect(container.querySelector('nav')).not.toHaveAttribute('data-sliding');
    const rule = container.querySelector('span')!;
    expect(rule).not.toHaveAttribute('data-placed');
    expect(rule.style.transform).toBe('');
  });

  it('places the rule under the current tab at once, and slides it to the next', () => {
    layOut();
    const { container, rerender } = render(<Strip current="a" />);
    const rule = container.querySelector('span')!;
    expect(container.querySelector('nav')).toHaveAttribute('data-sliding');
    expect(rule).toHaveAttribute('data-placed');
    expect(rule).not.toHaveAttribute('data-animate');
    expect(rule.style.transform).toBe('translate(0px, 30px) scaleX(40)');

    rerender(<Strip current="b" />);
    expect(rule).toHaveAttribute('data-animate');
    expect(rule.style.transform).toBe('translate(56px, 30px) scaleX(40)');
  });

  it('keeps each tab its own rule in forced colours', () => {
    layOut();
    vi.stubGlobal(
      'matchMedia',
      vi.fn((query: string) => ({ matches: query.includes('forced-colors') })),
    );
    const { container } = render(<Strip current="a" />);
    expect(container.querySelector('nav')).not.toHaveAttribute('data-sliding');
    vi.unstubAllGlobals();
  });
});
