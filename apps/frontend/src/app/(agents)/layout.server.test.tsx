// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import type { ComponentType } from 'react';
import { act } from '@testing-library/react';
import { hydrateRoot, type Root } from 'react-dom/client';
import { renderToString } from 'react-dom/server';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { Providers } from '@/components/providers';
import type { RequestFacts } from '@/components/providers/requestFacts';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import { pinAccount } from '@/lib/api/client';
import type { SessionUserApi } from '@/lib/api/session';
import { openingStrings } from '@/lib/i18n/openingStrings.server';

vi.mock('server-only', () => ({}));

// What the shell's server render sends for `/`: the home page for a request without a session
// cookie, the frame of the app for one whose account the server knows, and the spinner for one
// that may be signed in.

const route = vi.hoisted(() => ({ pathname: '/' }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => route.pathname,
  useSearchParams: () => new URLSearchParams(),
  useSelectedLayoutSegments: () => [],
}));

// `next/dynamic` as the server render treats it: `ssr: false` renders nothing, and any other load
// is awaited and rendered.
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

const page = (facts: RequestFacts) => (
  <Providers siteConfig={NEUTRAL_SITE_CONFIG} {...facts}>
    <AgentsLayout>
      <p>The new-task screen</p>
    </AgentsLayout>
  </Providers>
);

function serverRender(facts: RequestFacts): HTMLElement {
  const container = document.createElement('div');
  container.innerHTML = renderToString(page(facts));
  return container;
}

describe('the shell at / in the server render', () => {
  it('sends the home page to a request without a session cookie', () => {
    const html = serverRender({ sessionCookie: false, locale: 'en' });

    expect(html.querySelector('h1')).toHaveTextContent('Free coding agents, a click away.');
    expect(html.querySelector('nav a[href="/login"]')).toHaveTextContent('Sign in');
    expect(html.querySelector('footer')).not.toBeNull();
    expect(html.querySelector('.animate-spin')).toBeNull();
    expect(html).not.toHaveTextContent('The new-task screen');
  });

  it('sends only the spinner to a request that may be signed in', () => {
    const html = serverRender({ sessionCookie: true });

    expect(html.querySelector('.animate-spin')).not.toBeNull();
    expect(html.querySelector('h1')).toBeNull();
    expect(html).not.toHaveTextContent('The new-task screen');
  });
});

describe('the shell in the server render of a signed-in request', () => {
  const reader = (changes: Partial<SessionUserApi> = {}): SessionUserApi => ({
    id: 'alice',
    email: 'alice@example.com',
    agent_access: { allowed: true, permissions: ['agent.use'] },
    ...changes,
  });
  const opened = (user = reader()): RequestFacts => ({ sessionCookie: true, user, locale: 'en' });

  let root: Root | undefined;
  afterEach(() => {
    act(() => root?.unmount());
    root = undefined;
    route.pathname = '/';
    pinAccount(null);
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  it('sends the task list’s frame, the heading and a box that takes typing', () => {
    const html = serverRender(opened());

    const list = html.querySelector('aside')!;
    expect(list.querySelector('a[aria-current="page"]')).toHaveTextContent('New task');
    expect(list).toHaveTextContent('Projects');
    expect(list.querySelector('a[href="/archived"]')).toHaveTextContent('Archived');
    expect(html.querySelectorAll('h1')).toHaveLength(1);
    expect(html.querySelector('main h1')).toHaveTextContent('What shall we build?');
    const box = html.querySelector('main textarea')!;
    expect(box).toHaveAccessibleName('What shall we build?');
    expect(box).toBeEnabled();
    expect(html.querySelector('.animate-spin')).toBeNull();
    expect(html).not.toHaveTextContent('The new-task screen');
  });

  it('puts nothing of the account in that HTML', () => {
    // The payload beside it has the account; what is drawn is the same for everybody.
    expect(serverRender(opened()).innerHTML).toBe(
      serverRender(opened(reader({ id: 'bob', email: 'bob@example.com' }))).innerHTML,
    );
  });

  it('is in Chinese for a reader of Chinese, with no English in it', () => {
    const html = serverRender({
      ...opened(),
      locale: 'zh-CN',
      strings: openingStrings('zh-CN'),
    });
    expect(html.querySelector('h1')).toHaveTextContent('我们来做点什么？');
    expect(html.querySelector('textarea')).toHaveAccessibleName('我们来做点什么？');
    // The product's name and the word "Agent" are the same in both.
    const words = html.textContent!.replaceAll(NEUTRAL_SITE_CONFIG.branding.appName, '');
    expect(words.replaceAll('Agent', '')).not.toMatch(/[a-z]{2,}/i);
  });

  it('sends another page its frame, without a guess at the page', () => {
    route.pathname = '/archived';
    const html = serverRender(opened());
    expect(html.querySelector('aside a[aria-current="page"]')).toHaveTextContent('Archived');
    expect(html.querySelector('main .animate-spin')).not.toBeNull();
    expect(html.querySelector('h1')).toBeNull();
  });

  it('sends an account that waits for access no task list and no task box', () => {
    const waiting = reader({ agent_access: { allowed: false, permissions: [] } });
    const html = serverRender(opened(waiting));
    expect(html.querySelector('aside')).toBeNull();
    expect(html.querySelector('textarea')).toBeNull();
    expect(html.querySelector('header')).not.toBeNull();
  });

  it('hydrates without a mismatch, whatever this browser remembers', async () => {
    localStorage.setItem('agents.sidebar.collapsed', '1');
    localStorage.setItem('agents.sidebar.width', '400');
    localStorage.setItem('theme', 'dark');
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise(() => {})),
    );
    const html = serverRender(opened());
    const complaints = vi.spyOn(console, 'error').mockImplementation(() => {});
    const recovered = vi.fn();
    document.body.append(html);
    const list = html.querySelector('aside');
    act(() => {
      root = hydrateRoot(html, page(opened()), { onRecoverableError: recovered });
    });
    expect(recovered).not.toHaveBeenCalled();
    expect(complaints.mock.calls.flat().join(' ')).not.toMatch(/hydrat|did not match/i);
    // The browser's own shell has taken the frame's place.
    expect(html).toHaveTextContent('The new-task screen');
    expect(list?.isConnected).toBe(false);
    localStorage.clear();
  });
});
