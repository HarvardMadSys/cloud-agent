// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { createRef } from 'react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import { BackLink } from './BackLink';
import { PageHeader } from './PageHeader';

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();
});

/** Lays the description out wider than its line. */
function overflowing() {
  vi.spyOn(Element.prototype, 'scrollWidth', 'get').mockReturnValue(900);
  vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(600);
}

describe("an admin page's header", () => {
  it('says what the page is for on one line, with no (i) when the line holds all of it', () => {
    render(<PageHeader size="admin" title="Servers" description="Manage compute resources." />);
    expect(screen.getByText('Manage compute resources.')).toHaveClass('truncate');
    expect(screen.queryByRole('button', { name: 'About Servers' })).not.toBeInTheDocument();
  });

  it('opens what a page says beyond its one line from an (i)', () => {
    render(
      <PageHeader
        size="admin"
        title="Usage"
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
      <PageHeader
        size="admin"
        title="Overview"
        description="Applications waiting and failed turns."
      />,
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
          <PageHeader
            size="admin"
            title="Usage"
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

describe('a page header', () => {
  it('names the page in its h1, with the mark beside it and the lines under it in order', () => {
    render(
      <PageHeader
        size="admin"
        back={<BackLink href="/admin/users">Back to Users</BackLink>}
        title="Grace Hopper"
        mark="Admin"
        description="One account."
        actions={<button type="button">Suspend</button>}
      >
        <p>Active</p>
      </PageHeader>,
    );
    expect(screen.getByRole('heading', { level: 1, name: 'Grace Hopper Admin' })).toBeVisible();
    expect(screen.getByRole('link', { name: 'Back to Users' })).toHaveAttribute(
      'href',
      '/admin/users',
    );
    expect(screen.getByRole('banner')).toHaveTextContent(
      /^Back to Users.*Grace Hopper Admin.*Active.*One account\..*Suspend$/,
    );
  });

  it('shows a settings description in full, however long', () => {
    overflowing();
    render(<PageHeader title="Usage" description="What your tasks used." />);
    expect(screen.getByText('What your tasks used.')).not.toHaveClass('truncate');
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it("shows an admin detail page's description in full, however long", () => {
    overflowing();
    render(<PageHeader size="detail" title="Turn" description="Inspect one turn." />);
    expect(screen.getByText('Inspect one turn.')).not.toHaveClass('truncate');
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('can take the focus only where the page asks for its heading', () => {
    const ref = createRef<HTMLHeadingElement>();
    const { rerender } = render(<PageHeader title="Models" titleRef={ref} titleId="models" />);
    ref.current?.focus();
    expect(screen.getByRole('heading', { name: 'Models' })).toHaveFocus();
    expect(ref.current).toHaveAttribute('id', 'models');
    rerender(<PageHeader title="Models" />);
    expect(screen.getByRole('heading', { name: 'Models' })).not.toHaveAttribute('tabindex');
  });
});
