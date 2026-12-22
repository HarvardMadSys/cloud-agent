// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { parseRuntimeSiteConfig, parseSavedAppearance } from '@/config/site';
import { loadDictionary } from '@/lib/i18n/translate';
import { DeploymentFooter } from './DeploymentFooter';

afterEach(() => {
  cleanup();
  localStorage.clear();
});

it('credits Harvard SEAS and MaDSys, where Cloud Agent is built, each in a new tab', () => {
  render(<DeploymentFooter />);
  const footer = screen.getByRole('contentinfo');
  expect(footer).toHaveTextContent('Built at Harvard SEAS · MaDSys');
  const credits = {
    'Harvard SEAS': 'https://seas.harvard.edu/',
    MaDSys: 'https://madsys.seas.harvard.edu/',
  };
  for (const [name, href] of Object.entries(credits)) {
    const link = within(footer).getByRole('link', { name });
    expect(link).toHaveAttribute('href', href);
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  }
});

it('translates the words of the credit and keeps the names as written', async () => {
  await loadDictionary('zh-CN');
  localStorage.setItem('agents.locale', 'zh-CN');
  render(
    <LocaleProvider>
      <DeploymentFooter />
    </LocaleProvider>,
  );
  expect(await screen.findByText('服务条款')).toBeInTheDocument();
  expect(screen.getByRole('contentinfo')).toHaveTextContent('诞生于 Harvard SEAS · MaDSys');
});

it('shows the release version and deployment date with their full values accessible', () => {
  const sha = 'abcdef0123456789abcdef0123456789abcdef01';
  render(
    <SiteConfigProvider
      config={parseRuntimeSiteConfig({
        AGENT_DEPLOYMENT_SHA: sha,
        AGENT_WEB_DEPLOYED_AT: '2026-08-07T18:30:00Z',
      })}
    >
      <DeploymentFooter />
    </SiteConfigProvider>,
  );
  const footer = screen.getByRole('contentinfo');
  expect(footer).toHaveTextContent('Version: abcdef0');
  expect(footer).toHaveTextContent('Deployed: 2026-08-07 · 2:30 PM EDT');
  expect(screen.getByTitle(sha)).toHaveTextContent('abcdef0');
  expect(screen.getByTitle('2026-08-07T18:30:00.000Z')).toHaveAttribute(
    'datetime',
    '2026-08-07T18:30:00.000Z',
  );
});

it('dates an evening deployment by the day its Eastern time falls on', () => {
  // 01:16 UTC on the 29th is 8:16 PM on the 28th in New York.
  render(
    <SiteConfigProvider
      config={parseRuntimeSiteConfig({ AGENT_WEB_DEPLOYED_AT: '2026-11-29T01:16:00Z' })}
    >
      <DeploymentFooter />
    </SiteConfigProvider>,
  );
  expect(screen.getByRole('contentinfo')).toHaveTextContent('Deployed: 2026-11-28 · 8:16 PM EST');
});

it('shows missing metadata honestly rather than inventing a deployment date', () => {
  render(<DeploymentFooter />);
  expect(screen.getByRole('contentinfo')).toHaveTextContent('Version: Not available');
  expect(screen.getByRole('contentinfo')).toHaveTextContent('Deployed: Not available');
});

it('links the Team page and the source only when the deployment declares them', () => {
  const { rerender } = render(<DeploymentFooter />);
  expect(screen.getByRole('link', { name: 'Terms' })).toHaveAttribute('href', '/terms');
  expect(screen.queryByRole('link', { name: 'Team' })).toBeNull();
  expect(screen.queryByRole('link', { name: 'GitHub' })).toBeNull();

  rerender(
    <SiteConfigProvider
      config={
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
        })!
      }
    >
      <DeploymentFooter />
    </SiteConfigProvider>,
  );
  expect(screen.getByRole('link', { name: 'Team' })).toHaveAttribute('href', '/team');
  expect(screen.getByRole('link', { name: 'GitHub' })).toHaveAttribute(
    'href',
    'https://github.com/acme/agent',
  );
});
