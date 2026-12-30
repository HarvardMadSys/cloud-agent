// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// A component rendered outside the provider shows the neutral identity rather than a real
// deployment's brand.

import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { NEUTRAL_SITE_CONFIG, type PublicAppearance, type RuntimeSiteConfig } from '@/config/site';
import { readAppearance } from '@/lib/api/siteAppearance';
import { SiteConfigProvider, useReadSiteAgain, useSiteConfig } from './SiteConfigProvider';

vi.mock('@/lib/api/siteAppearance', () => ({ readAppearance: vi.fn() }));

function Probe() {
  const { branding } = useSiteConfig();
  return (
    <dl>
      <dd data-testid="app-name">{branding.appName}</dd>
      <dd data-testid="org-name">{branding.orgName}</dd>
      <dd data-testid="docs-url">{branding.docsUrl}</dd>
    </dl>
  );
}

const CONFIG: RuntimeSiteConfig = {
  branding: {
    appName: 'Acme Agents',
    orgName: 'Acme Research',
    orgUrl: 'https://acme.example',
    statusUrl: 'https://status.acme.example',
    docsUrl: 'https://docs.acme.example/agents/',
    contactUrl: 'mailto:support@acme.example',
  },
};

afterEach(cleanup);

describe('SiteConfigProvider', () => {
  it('hands the resolved config to the shell', () => {
    render(
      <SiteConfigProvider config={CONFIG}>
        <Probe />
      </SiteConfigProvider>,
    );

    expect(screen.getByTestId('app-name')).toHaveTextContent('Acme Agents');
    expect(screen.getByTestId('org-name')).toHaveTextContent('Acme Research');
    expect(screen.getByTestId('docs-url')).toHaveTextContent('https://docs.acme.example/agents/');
  });

  it('shows what was saved since, by the last of several reads, and keeps the version', async () => {
    let readAgain = async () => {};
    const Again = () => {
      readAgain = useReadSiteAgain();
      return <p data-testid="version">{useSiteConfig().deployment?.version}</p>;
    };
    render(
      <SiteConfigProvider config={{ ...CONFIG, deployment: { version: 'v1', deployedAt: '' } }}>
        <Probe />
        <Again />
      </SiteConfigProvider>,
    );
    const named = (orgName: string) => ({ branding: { ...CONFIG.branding, orgName } });
    let first = (_: PublicAppearance) => {};
    vi.mocked(readAppearance)
      .mockReturnValueOnce(new Promise((resolve) => (first = resolve)))
      .mockResolvedValueOnce(named('Example Lab'))
      .mockResolvedValueOnce(null);
    const older = readAgain();
    await waitFor(() => expect(readAppearance).toHaveBeenCalledOnce());
    await act(() => readAgain());
    await act(async () => {
      first(named('Earlier Lab'));
      await older;
    });
    expect(screen.getByTestId('org-name')).toHaveTextContent('Example Lab');
    expect(screen.getByTestId('version')).toHaveTextContent('v1');
    // One that cannot be shown changes nothing.
    await act(() => readAgain());
    expect(screen.getByTestId('org-name')).toHaveTextContent('Example Lab');
  });

  it('shows the neutral identity when no provider is above it', () => {
    render(<Probe />);

    expect(screen.getByTestId('app-name')).toHaveTextContent(NEUTRAL_SITE_CONFIG.branding.appName);
    expect(screen.getByTestId('docs-url')).toHaveTextContent('');
  });
});
