// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { loadDictionary } from '@/lib/i18n/translate';
import { LanguageMenu } from '@/test/locale';

import { TableScroll } from './TableScroll';

/** How the browser lays the table out in its box: jsdom lays out nothing. */
function laidOut(wide: number, shown: number, scrolled = 0) {
  vi.spyOn(Element.prototype, 'scrollWidth', 'get').mockReturnValue(wide);
  vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(shown);
  return vi.spyOn(Element.prototype, 'scrollLeft', 'get').mockReturnValue(scrolled);
}

function table(scrollbar?: string) {
  const scrollTo = vi.fn();
  Element.prototype.scrollTo = scrollTo;
  render(
    <TableScroll label="Servers table" scrollbar={scrollbar}>
      <table />
    </TableScroll>,
  );
  return { scrollTo, scroller: screen.getByRole('region', { name: 'Servers table' }) };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

describe('a table wider than its box', () => {
  it('fades its end edge and scrolls to the columns past it from a strip of its own', () => {
    laidOut(1254, 741);
    const { scrollTo, scroller } = table();
    expect(screen.getByTestId('more-columns-fade')).toBeInTheDocument();
    const more = screen.getByRole('button', { name: 'Show the remaining columns' });
    // Beside the table, not over it, so no column passes under the button.
    expect(scroller).not.toContainElement(more);
    expect(scroller.parentElement).not.toContainElement(more);
    fireEvent.click(more);
    expect(scrollTo).toHaveBeenCalledWith({ left: 1254, behavior: 'auto' });
  });

  it('scrolls the other way where the page reads right to left', () => {
    const scrolled = laidOut(1254, 741);
    const style = window.getComputedStyle;
    vi.spyOn(window, 'getComputedStyle').mockImplementation((element, pseudo) => {
      const computed = style(element, pseudo);
      Object.defineProperty(computed, 'direction', { value: 'rtl' });
      return computed;
    });
    const { scrollTo, scroller } = table();
    fireEvent.click(screen.getByRole('button', { name: 'Show the remaining columns' }));
    expect(scrollTo).toHaveBeenCalledWith({ left: -1254, behavior: 'auto' });
    // Scrolled to its end, which is negative there.
    scrolled.mockReturnValue(-513);
    fireEvent.scroll(scroller);
    expect(screen.queryByTestId('more-columns-fade')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Back to the first columns' })).toBeInTheDocument();
  });

  it('at its end, loses the fade and goes back to the first columns', () => {
    const scrolled = laidOut(1254, 741);
    const { scrollTo, scroller } = table();
    scrolled.mockReturnValue(513);
    fireEvent.scroll(scroller);
    expect(screen.queryByTestId('more-columns-fade')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Back to the first columns' }));
    expect(scrollTo).toHaveBeenCalledWith({ left: 0, behavior: 'auto' });
  });

  it('goes on by less than what is in view, so that no column is passed over', () => {
    const scrolled = laidOut(1540, 700);
    const { scrollTo, scroller } = table();
    const next = screen.getByRole('button', { name: 'Show the next columns' });
    fireEvent.click(next);
    expect(scrollTo).toHaveBeenLastCalledWith({ left: 525, behavior: 'auto' });
    // One more press shows the last of them.
    scrolled.mockReturnValue(525);
    fireEvent.scroll(scroller);
    fireEvent.click(screen.getByRole('button', { name: 'Show the remaining columns' }));
    expect(scrollTo).toHaveBeenLastCalledWith({ left: 1540, behavior: 'auto' });
  });

  it('takes the focus, so that the arrow keys scroll it', () => {
    laidOut(1254, 741);
    expect(table().scroller).toHaveAttribute('tabindex', '0');
  });

  it('shows neither and takes no focus while the whole table fits', () => {
    laidOut(741, 741);
    const { scroller } = table();
    expect(screen.queryByTestId('more-columns-fade')).not.toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    // Out of the tab order.
    expect(scroller).toHaveAttribute('tabindex', '-1');
  });

  describe('when a resize makes it fit', () => {
    let resize = () => {};
    beforeEach(() => {
      vi.stubGlobal(
        'ResizeObserver',
        class {
          constructor(measure: () => void) {
            resize = measure;
          }
          observe() {}
          disconnect() {}
        },
      );
    });
    afterEach(() => vi.unstubAllGlobals());

    it.each([
      ['its button', undefined, () => screen.getByRole('button')],
      ['its scrollbar', 'Scroll servers', () => screen.getByRole('scrollbar')],
      ['its box', undefined, () => screen.getByRole('region')],
    ])('keeps the focus %s had', (_name, scrollbar, focused) => {
      laidOut(1254, 741);
      const { scroller } = table(scrollbar);
      act(() => focused().focus());
      laidOut(741, 741);
      act(() => resize());
      expect(screen.queryByRole('button')).not.toBeInTheDocument();
      expect(screen.queryByRole('scrollbar')).not.toBeInTheDocument();
      expect(scroller).toHaveFocus();
    });

    it('leaves the focus elsewhere alone', () => {
      laidOut(1254, 741);
      table();
      laidOut(741, 741);
      act(() => resize());
      expect(document.body).toHaveFocus();
    });
  });

  it("names its button in the administrator's language only on a page that follows it", async () => {
    await loadDictionary('zh-CN');
    laidOut(1254, 741);
    render(
      <LocaleProvider>
        <LanguageMenu />
        <TableScroll label="Servers table">
          <table />
        </TableScroll>
        <TableScroll localized label="用户">
          <table />
        </TableScroll>
      </LocaleProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(screen.getByRole('button', { name: 'Show the remaining columns' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '显示其余的列' })).toBeInTheDocument();
  });
});

describe('a scrollbar over a long table', () => {
  /** A box that keeps where it is scrolled to, within its ends. */
  function scrolling(direction: 'ltr' | 'rtl' = 'ltr') {
    vi.spyOn(Element.prototype, 'scrollWidth', 'get').mockReturnValue(1540);
    vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(740);
    const style = window.getComputedStyle;
    vi.spyOn(window, 'getComputedStyle').mockImplementation((element, pseudo) => {
      const computed = style(element, pseudo);
      Object.defineProperty(computed, 'direction', { value: direction });
      return computed;
    });
    const places = new WeakMap<Element, number>();
    vi.spyOn(Element.prototype, 'scrollLeft', 'get').mockImplementation(function (this: Element) {
      return places.get(this) ?? 0;
    });
    vi.spyOn(Element.prototype, 'scrollLeft', 'set').mockImplementation(function (
      this: Element,
      left: number,
    ) {
      const [low, high] = direction === 'rtl' ? [-800, 0] : [0, 800];
      places.set(this, Math.min(high, Math.max(low, left)));
    });
    const { scroller } = table('Scroll servers');
    return { scroller, bar: screen.getByRole('scrollbar', { name: 'Scroll servers' }) };
  }

  it('stands in for the button, and says what it scrolls and how far', () => {
    const { scroller, bar } = scrolling();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    expect(screen.getByTestId('more-columns-fade')).toBeInTheDocument();
    expect(bar).toHaveAttribute('aria-controls', scroller.id);
    expect(bar).toHaveAttribute('aria-orientation', 'horizontal');
    expect(bar).toHaveAttribute('aria-valuemin', '0');
    expect(bar).toHaveAttribute('aria-valuemax', '800');
    expect(bar).toHaveAttribute('aria-valuenow', '0');
    expect(bar).toHaveAttribute('tabindex', '0');
  });

  it('scrolls the table as it is dragged, and follows the table scrolled another way', () => {
    const { scroller, bar } = scrolling();
    bar.scrollLeft = 333;
    fireEvent.scroll(bar);
    expect(scroller.scrollLeft).toBe(333);
    scroller.scrollLeft = 120;
    fireEvent.scroll(scroller);
    expect(bar.scrollLeft).toBe(120);
    // The scroll that placing it causes does not undo what moved the table since.
    scroller.scrollLeft = 168;
    fireEvent.scroll(bar);
    expect(scroller.scrollLeft).toBe(168);
    fireEvent.scroll(scroller);
    expect(bar).toHaveAttribute('aria-valuenow', '168');
  });

  it.each([
    ['ltr', 1],
    ['rtl', -1],
  ] as const)(
    'moves with the arrows, a page and to either end, written %s',
    (direction, onward) => {
      const { scroller, bar } = scrolling(direction);
      const press = (key: string) => {
        const taken = !fireEvent.keyDown(bar, { key });
        fireEvent.scroll(scroller);
        return [taken, Math.abs(scroller.scrollLeft)];
      };
      const [forth, back] =
        onward === 1 ? ['ArrowRight', 'ArrowLeft'] : ['ArrowLeft', 'ArrowRight'];
      expect(press(forth)).toEqual([true, 48]);
      expect(press(back)).toEqual([true, 0]);
      expect(press('PageDown')).toEqual([true, 555]);
      expect(press('End')).toEqual([true, 800]);
      expect(bar).toHaveAttribute('aria-valuenow', '800');
      expect(press('PageUp')).toEqual([true, 245]);
      expect(press('Home')).toEqual([true, 0]);
      // The page's own keys.
      expect(press('ArrowDown')).toEqual([false, 0]);
    },
  );
});
