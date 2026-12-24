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

describe('what a page header opens from its (i)', () => {
  it('has no (i) without anything to say, and opens it beside the title, outside its name', () => {
    const { rerender } = render(<PageHeader title="Usage" />);
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    rerender(<PageHeader title="Usage" about="Providers may bill more." />);
    expect(screen.getByRole('heading', { level: 1 })).toHaveAccessibleName('Usage');
    expect(screen.queryByText('Providers may bill more.')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'About Usage' }));
    expect(screen.getByRole('dialog', { name: 'About Usage' })).toHaveTextContent(
      /^Providers may bill more\.$/,
    );
  });

  it("names the (i) in the administrator's language, and keeps the page's in what it opens", async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <div lang="en">
          <PageHeader title="Usage" about="Providers may bill more." />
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
