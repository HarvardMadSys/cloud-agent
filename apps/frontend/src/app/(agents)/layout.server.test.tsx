// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import type { ComponentType } from 'react';
import { renderToString } from 'react-dom/server';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { Providers } from '@/components/providers';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';

// What the shell's server render sends for `/` (#1678): the home page itself
// for a request without a session cookie, the spinner for one that may be
// signed in. The browser-only parts of either are its own business.

const route = vi.hoisted(() => ({ pathname: '/' }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => route.pathname,
  useSearchParams: () => new URLSearchParams(),
}));

// `next/dynamic` as the App Router's server render treats it: a component
// loaded with `ssr: false` renders nothing there, and any other is loaded and
// rendered. The loads are awaited before rendering, as the server awaits them.
const loads = vi.hoisted(() => [] as Promise<unknown>[]);
vi.mock('next/dynamic', () => ({
  default: (load: () => Promise<ComponentType>, options?: { ssr?: boolean }) => {
    if (options?.ssr === false) return () => null;
    let Loaded: ComponentType | undefined;
    loads.push(load().then((component) => (Loaded = component)));
    return function Dynamic(props: Record<string, unknown>) {
      return Loaded ? <Loaded {...props} /> : null;
    };
  },
}));

const { default: AgentsLayout } = await import('./layout');

beforeAll(async () => {
  await Promise.all(loads);
});

function serverRender(sessionCookie: boolean): HTMLElement {
  const container = document.createElement('div');
  container.innerHTML = renderToString(
    <Providers
      siteConfig={NEUTRAL_SITE_CONFIG}
      sessionCookie={sessionCookie}
      locale={sessionCookie ? undefined : 'en'}
    >
      <AgentsLayout>
        <p>The new-task screen</p>
      </AgentsLayout>
    </Providers>,
  );
  return container;
}

describe('the shell at / in the server render', () => {
  it('sends the home page to a request without a session cookie', () => {
    const html = serverRender(false);

    expect(html.querySelector('h1')).toHaveTextContent('Coding agents, a click away.');
    expect(html.querySelector('nav a[href="/login"]')).toHaveTextContent('Sign in');
    expect(html.querySelector('footer')).not.toBeNull();
    expect(html.querySelector('.animate-spin')).toBeNull();
    expect(html).not.toHaveTextContent('The new-task screen');
  });

  it('sends only the spinner to a request that may be signed in', () => {
    const html = serverRender(true);

    expect(html.querySelector('.animate-spin')).not.toBeNull();
    expect(html.querySelector('h1')).toBeNull();
    expect(html).not.toHaveTextContent('The new-task screen');
  });
});
