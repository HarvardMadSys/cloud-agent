// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import { AdminPageHeader } from './AdminPageHeader';

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();
});

/** Lay the description out wider than its line, as a browser would a long one. */
function overflowing() {
  vi.spyOn(Element.prototype, 'scrollWidth', 'get').mockReturnValue(900);
  vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(600);
}

describe("an admin page's header", () => {
  it('says what the page is for on one line, with no (i) when the line holds all of it', () => {
    render(<AdminPageHeader section="Servers" description="Manage compute resources." />);
    expect(screen.getByText('Manage compute resources.')).toHaveClass('truncate');
    expect(screen.queryByRole('button', { name: 'About Servers' })).not.toBeInTheDocument();
  });

  it('opens what a page says beyond its one line from an (i)', () => {
    render(
      <AdminPageHeader
        section="Usage"
        description="Review the token usage agents reported."
        details="Providers may bill more."
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'About Usage' }));
    expect(screen.getByRole('dialog', { name: 'About Usage' })).toHaveTextContent(
      /^Providers may bill more\.$/,
    );
  });

  it('opens a description cut at the end of its line in full', () => {
    overflowing();
    render(
      <AdminPageHeader section="Overview" description="Applications waiting and failed turns." />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'About Overview' }));
    expect(screen.getByRole('dialog', { name: 'About Overview' })).toHaveTextContent(
      /^Applications waiting and failed turns\.$/,
    );
  });

  it("names the (i) in the administrator's language, and keeps the page's in what it opens", async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <div lang="en">
          <AdminPageHeader
            section="Usage"
            description="Review the token usage agents reported."
            details="Providers may bill more."
          />
        </div>
      </LocaleProvider>,
    );
    const about = await screen.findByRole('button', { name: '关于Usage' });
    expect(about.closest('[lang]')).toHaveAttribute('lang', 'zh-Hans');
    fireEvent.click(about);
    expect(screen.getByText('Providers may bill more.').closest('[lang]')).toHaveAttribute(
      'lang',
      'en',
    );
  });
});
