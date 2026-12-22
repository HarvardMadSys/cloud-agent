// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useRef, useState } from 'react';
import { afterEach, expect, it } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import {
  parseRuntimeSiteConfig,
  parseSavedAppearance,
  withDeployment,
  type RuntimeSiteConfig,
} from '@/config/site';
import { loadDictionary } from '@/lib/i18n/translate';
import { AboutDialog } from './AboutDialog';
import { MADSYS_URL, SEAS_URL } from './ProjectCredit';

afterEach(() => {
  cleanup();
  localStorage.clear();
});

const SHA = 'abcdef0123456789abcdef0123456789abcdef01';

const DECLARED = withDeployment(
  parseSavedAppearance({
    branding: {
      appName: 'Acme',
      orgName: '',
      orgUrl: '',
      statusUrl: '',
      docsUrl: '',
      contactUrl: '',
    },
    content: {
      sourceUrl: 'https://github.com/acme/agent',
      team: [{ name: 'Ada', website: '', badge: {}, roles: [] }],
    },
  }),
  { AGENT_DEPLOYMENT_SHA: SHA, AGENT_WEB_DEPLOYED_AT: '2026-08-07T18:30:00Z' },
);

/** A button that opens About, as the account menu's row does. */
function Opener({ config }: { config?: RuntimeSiteConfig }) {
  const [open, setOpen] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const dialog = (
    <>
      <button ref={opener} type="button" onClick={() => setOpen(true)}>
        Open About
      </button>
      <AboutDialog open={open} onClose={() => setOpen(false)} returnFocus={opener} />
    </>
  );
  return config ? <SiteConfigProvider config={config}>{dialog}</SiteConfigProvider> : dialog;
}

function openAbout(config?: RuntimeSiteConfig) {
  render(<Opener config={config} />);
  fireEvent.click(screen.getByRole('button', { name: 'Open About' }));
  return screen.getByRole('dialog');
}

it('renders nothing until it is opened', () => {
  render(<Opener />);
  expect(screen.queryByRole('dialog')).toBeNull();
});

it("names the app and shows the release, the deployment date and the deployment's pages", () => {
  const dialog = openAbout(DECLARED);
  expect(dialog).toHaveAccessibleName('About Acme');
  expect(dialog).toHaveAttribute('aria-modal', 'true');

  const version = within(dialog).getByTitle(SHA);
  expect(version).toHaveTextContent(/^abcdef0$/);
  // 18:30 UTC is 2:30 PM in New York in August.
  const date = within(dialog).getByText('2026-08-07 · 2:30 PM EDT');
  expect(date).toHaveAttribute('datetime', '2026-08-07T18:30:00.000Z');
  expect(within(dialog).getByText('Version')).toBeInTheDocument();
  expect(within(dialog).getByText('Deployed')).toBeInTheDocument();

  expect(within(dialog).getByRole('link', { name: 'Terms' })).toHaveAttribute('href', '/terms');
  expect(within(dialog).getByRole('link', { name: 'Team' })).toHaveAttribute('href', '/team');
  const source = within(dialog).getByRole('link', { name: 'GitHub' });
  expect(source).toHaveAttribute('href', 'https://github.com/acme/agent');
  expect(source).toHaveAttribute('target', '_blank');
  expect(source).toHaveAttribute('rel', 'noopener noreferrer');
});

// The shell's header once named the organization; About is where it is now.
it('names who operates the deployment, linked when it has a site, and says nothing without a name', () => {
  const branding = { ...DECLARED.branding, orgName: 'Acme Lab', orgUrl: 'https://lab.example/' };
  const linked = openAbout({ ...DECLARED, branding });
  expect(within(linked).getByText('Operated by')).toBeInTheDocument();
  const link = within(linked).getByRole('link', { name: 'Acme Lab' });
  expect(link).toHaveAttribute('href', 'https://lab.example/');
  expect(link).toHaveAttribute('target', '_blank');
  expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  cleanup();

  const plain = openAbout({ ...DECLARED, branding: { ...branding, orgUrl: '' } });
  expect(within(plain).getByText('Acme Lab')).toBeInTheDocument();
  expect(within(plain).queryByRole('link', { name: 'Acme Lab' })).toBeNull();
  expect(plain.querySelector('a[href=""]')).toBeNull();
  cleanup();

  expect(within(openAbout(DECLARED)).queryByText('Operated by')).toBeNull();
});

it('credits where Cloud Agent is built, each link in a new tab', () => {
  const dialog = openAbout();
  for (const href of [SEAS_URL, MADSYS_URL]) {
    const link = within(dialog)
      .getAllByRole('link')
      .find((candidate) => candidate.getAttribute('href') === href);
    expect(link).toBeDefined();
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  }
  expect(dialog).toHaveTextContent('Built at');
});

it('keeps Terms and says what it does not know, with nothing declared', () => {
  const dialog = openAbout();
  expect(dialog).toHaveAccessibleName('About Cloud Agent');
  expect(within(dialog).getAllByText('Not available')).toHaveLength(2);
  expect(dialog.querySelector('time')).toBeNull();
  expect(within(dialog).getByRole('link', { name: 'Terms' })).toHaveAttribute('href', '/terms');
  expect(within(dialog).queryByRole('link', { name: 'Team' })).toBeNull();
  expect(within(dialog).queryByRole('link', { name: 'GitHub' })).toBeNull();
});

it('dates an evening deployment by the day its Eastern time falls on', () => {
  // 01:16 UTC on the 29th is 8:16 PM on the 28th in New York.
  const dialog = openAbout(
    parseRuntimeSiteConfig({ AGENT_WEB_DEPLOYED_AT: '2026-11-29T01:16:00Z' }),
  );
  expect(within(dialog).getByText('2026-11-28 · 8:16 PM EST')).toBeInTheDocument();
});

it('starts on Close, and Close, Escape and the backdrop each close it and refocus the opener', () => {
  render(<Opener />);
  const opener = screen.getByRole('button', { name: 'Open About' });

  fireEvent.click(opener);
  const button = within(screen.getByRole('dialog')).getByRole('button', { name: 'Close' });
  expect(button).toHaveFocus();
  fireEvent.click(button);
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(opener).toHaveFocus();

  fireEvent.click(opener);
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(opener).toHaveFocus();

  fireEvent.click(opener);
  // The backdrop is the other Close, the one outside the panel.
  const backdrop = screen
    .getAllByRole('button', { name: 'Close' })
    .find((element) => !screen.getByRole('dialog').contains(element));
  expect(backdrop).toBeDefined();
  fireEvent.click(backdrop!);
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(opener).toHaveFocus();
});

it('closes when Terms is followed, so it is not left over the page it opens', () => {
  // jsdom cannot load another document; the link's own handler runs first.
  const stay = (event: Event) => event.preventDefault();
  document.addEventListener('click', stay);
  try {
    const dialog = openAbout();
    fireEvent.click(within(dialog).getByRole('link', { name: 'Terms' }));
    expect(screen.queryByRole('dialog')).toBeNull();
  } finally {
    document.removeEventListener('click', stay);
  }
});

it('is translated, and keeps the names as written', async () => {
  await loadDictionary('zh-CN');
  localStorage.setItem('agents.locale', 'zh-CN');
  render(
    <LocaleProvider>
      <Opener />
    </LocaleProvider>,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Open About' }));
  const dialog = await screen.findByRole('dialog', { name: '关于 Cloud Agent' });
  expect(within(dialog).getByRole('link', { name: '服务条款' })).toHaveAttribute('href', '/terms');
  expect(within(dialog).getByText('版本')).toBeInTheDocument();
  expect(within(dialog).getByText('部署日期')).toBeInTheDocument();
  expect(within(dialog).getByRole('button', { name: '关闭' })).toHaveFocus();
  expect(dialog).toHaveTextContent('诞生于');
});
