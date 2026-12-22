// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { loadDictionary } from '@/lib/i18n/translate';
import { LanguageMenu } from '@/test/locale';

import { SideScroll } from './SideScroll';

/** How the browser lays the table out in its card: jsdom lays out nothing. */
function laidOut(wide: number, shown: number, scrolled = 0) {
  vi.spyOn(Element.prototype, 'scrollWidth', 'get').mockReturnValue(wide);
  vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(shown);
  return vi.spyOn(Element.prototype, 'scrollLeft', 'get').mockReturnValue(scrolled);
}

function table() {
  const scrollTo = vi.fn();
  Element.prototype.scrollTo = scrollTo;
  const view = render(
    <SideScroll className="overflow-x-auto">
      <table />
    </SideScroll>,
  );
  return { scrollTo, scroller: view.container.querySelector('.overflow-x-auto')! };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

describe('a table wider than its card', () => {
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

  it('shows neither while the whole table fits', () => {
    laidOut(741, 741);
    table();
    expect(screen.queryByTestId('more-columns-fade')).not.toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it("names its button in the administrator's language only on a page that follows it", async () => {
    await loadDictionary('zh-CN');
    laidOut(1254, 741);
    render(
      <LocaleProvider>
        <LanguageMenu />
        <SideScroll className="overflow-x-auto">
          <table />
        </SideScroll>
        <SideScroll localized className="overflow-x-auto">
          <table />
        </SideScroll>
      </LocaleProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(screen.getByRole('button', { name: 'Show the remaining columns' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '显示其余的列' })).toBeInTheDocument();
  });
});
