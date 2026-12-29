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

function table() {
  const scrollTo = vi.fn();
  Element.prototype.scrollTo = scrollTo;
  render(
    <TableScroll label="Servers table">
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
      ['its button', () => screen.getByRole('button')],
      ['its box', () => screen.getByRole('region')],
    ])('keeps the focus %s had', (_name, focused) => {
      laidOut(1254, 741);
      const { scroller } = table();
      act(() => focused().focus());
      laidOut(741, 741);
      act(() => resize());
      expect(screen.queryByRole('button')).not.toBeInTheDocument();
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
