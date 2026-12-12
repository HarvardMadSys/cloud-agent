// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';

import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { parseRuntimeSiteConfig } from '@/config/site';
import { PublicPageFrame } from './PublicPageFrame';

afterEach(cleanup);

it('heads a public page with the configured name and the credit, and ends it with the footer', () => {
  render(
    <SiteConfigProvider config={parseRuntimeSiteConfig({ AGENT_WEB_APP_NAME: 'Acme Agent' })}>
      <PublicPageFrame>
        <main>Sign in</main>
      </PublicPageFrame>
    </SiteConfigProvider>,
  );

  const header = screen.getByRole('banner');
  // Runtime site checks read the configured name from the page's h1.
  expect(within(header).getByRole('heading', { level: 1 })).toHaveTextContent('Acme Agent');
  expect(within(header).getByRole('link', { name: 'Acme Agent' })).toHaveAttribute('href', '/');
  // The credit is Cloud Agent's, whatever the deployment calls itself.
  expect(header).toHaveTextContent('Built at Harvard SEAS · MaDSys');
  expect(within(header).getByRole('link', { name: 'MaDSys' })).toHaveAttribute(
    'href',
    'https://madsys.seas.harvard.edu/',
  );
  expect(screen.getByRole('contentinfo')).toHaveTextContent('Built at Harvard SEAS · MaDSys');
});
