// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it } from 'vitest';

import { LocaleProvider, useLocale } from '@/components/providers/LocaleProvider';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import { loadDictionary } from '@/lib/i18n/translate';

import { DocumentTitle, useDocumentTitle, type PageTitle } from './DocumentTitle';

const site = {
  ...NEUTRAL_SITE_CONFIG,
  branding: { ...NEUTRAL_SITE_CONFIG.branding, appName: 'Example Agents' },
};

function Titled({ title, children }: { title: PageTitle; children?: ReactNode }) {
  useDocumentTitle(title);
  return <>{children}</>;
}

function Chinese() {
  const { setLocale } = useLocale();
  return (
    <button type="button" onClick={() => setLocale('zh-CN')}>
      简体中文
    </button>
  );
}

function inSite(ui: ReactNode) {
  return <SiteConfigProvider config={site}>{ui}</SiteConfigProvider>;
}

/** What Next does on a navigation: mount the metadata's `<title>` again. */
function remountMetadataTitle() {
  document.head.querySelector('title')?.remove();
  const title = document.createElement('title');
  title.textContent = 'Example Agents';
  document.head.prepend(title);
}

afterEach(() => {
  cleanup();
  document.head.querySelectorAll('title').forEach((title) => title.remove());
  document.documentElement.lang = '';
  localStorage.clear();
});

describe('useDocumentTitle', () => {
  it("names the page, then the site, and gives the tab back to the site's name", () => {
    const view = render(inSite(<DocumentTitle title={{ key: 'archive.title' }} />));
    expect(document.title).toBe('Archived tasks · Example Agents');

    view.unmount();
    expect(document.title).toBe('Example Agents');
  });

  it('says a translated name again when the language changes', async () => {
    await loadDictionary('zh-CN');
    render(
      inSite(
        <LocaleProvider>
          <Chinese />
          <Titled title={{ key: 'archive.title' }} />
        </LocaleProvider>,
      ),
    );
    expect(document.title).toBe('Archived tasks · Example Agents');

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    await waitFor(() => expect(document.title).toBe('已归档任务 · Example Agents'));
  });

  it("shows text as it is, as a browser would read it, and a blank name leaves the site's alone", () => {
    const view = render(inSite(<Titled title={'  Fix the\n flaky   build '} />));
    expect(document.title).toBe('Fix the flaky build · Example Agents');

    view.rerender(inSite(<Titled title=" " />));
    expect(document.title).toBe('Example Agents');
  });

  it('keeps the name when the metadata mounts its own title again', async () => {
    render(inSite(<Titled title={{ key: 'settings.title' }} />));

    act(remountMetadataTitle);
    await waitFor(() => expect(document.title).toBe('My settings · Example Agents'));

    act(() => {
      document.head.querySelector('title')!.textContent = 'Example Agents';
    });
    await waitFor(() => expect(document.title).toBe('My settings · Example Agents'));
  });

  it('shows the innermost name, or the newest, and the other again once it goes', () => {
    const view = render(
      inSite(
        <Titled title="Account">
          <Titled title="Sign in" />
        </Titled>,
      ),
    );
    expect(document.title).toBe('Sign in · Example Agents');

    view.rerender(inSite(<Titled title="Account" />));
    expect(document.title).toBe('Account · Example Agents');

    view.rerender(
      inSite(
        <Titled title="Account settings">
          <Titled title="Unavailable" />
        </Titled>,
      ),
    );
    expect(document.title).toBe('Unavailable · Example Agents');
  });

  it('lets a script that insists on a title of its own have it, rather than trade forever', async () => {
    render(inSite(<Titled title={{ key: 'settings.title' }} />));
    // A tab-renaming extension, say: bounded here so the test ends either way.
    let insisted = 0;
    const other = new MutationObserver(() => {
      if (document.title !== 'Renamed' && insisted < 100) {
        insisted += 1;
        document.title = 'Renamed';
      }
    });
    other.observe(document.head, { childList: true, subtree: true, characterData: true });

    act(() => {
      document.title = 'Renamed';
    });
    await waitFor(() => expect(insisted).toBeGreaterThan(0));
    // The next task, by when every restore has been made.
    await new Promise((resolve) => setTimeout(resolve));
    other.disconnect();
    expect(document.title).toBe('Renamed');
    expect(insisted).toBeLessThan(100);
  });
});
