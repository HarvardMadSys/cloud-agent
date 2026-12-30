// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { AboutProvider } from '@/components/AboutProvider';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { ThemeProvider } from '@/components/providers/ThemeProvider';
import { NEUTRAL_SITE_CONFIG, type SiteBranding } from '@/config/site';
import { announceProfileSaved } from '@/lib/api/profileEvents';
import {
  getContextInsights,
  getOwnerContainers,
  getOwnerResources,
  getOwnerTokens,
} from '@/lib/api/ownerUsage';
import { getUserProfile, type UserProfile } from '@/lib/api/userProfile';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { DARK_CLASS, THEME_STORAGE_KEY } from '@/lib/theme';
import { AccountMenu } from './AccountMenu';
import { DeferredAccountMenuPanel } from './DeferredAccountMenuPanel';
// Loaded on first use: here before the first test, so that no wait includes it.
import '../../usage/usageReads';

// Chinese and the menu's panel load on demand, and these tests read them synchronously.
beforeAll(async () => {
  await loadDictionary('zh-CN');
  await DeferredAccountMenuPanel.load();
});

const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));
const logout = vi.hoisted(() => vi.fn());
const auth = vi.hoisted(() => ({
  user: { id: 'ada' } as {
    id: string;
    identity?: { label: string; user_name?: string | null };
    agent_access?: { allowed: boolean; permissions: string[] };
  },
}));
let pathname = '/';

vi.mock('next/navigation', () => ({
  useRouter: () => router,
  usePathname: () => pathname,
}));

vi.mock('react-hot-toast', () => ({ default: { error: vi.fn() } }));

vi.mock('@/lib/api/userProfile', () => ({ getUserProfile: vi.fn() }));

vi.mock('@/lib/api/ownerUsage', () => ({
  getContextInsights: vi.fn(),
  getOwnerContainers: vi.fn(),
  getOwnerResources: vi.fn(),
  getOwnerTokens: vi.fn(),
}));

vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  return {
    useAuth: () => ({ state: { user: auth.user }, logout }),
    useT: () => (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
      translate('en', key, vars),
  };
});

const PROFILE: UserProfile = {
  email: 'ada@example.com',
  first_name: 'Ada',
  last_name: 'Lovelace',
  image_data_url: null,
  revision: 1,
  companion: 'pikachu',
  companion_chosen: false,
  companion_data_url: 'data:image/svg+xml,<svg id="ada-companion"></svg>',
};

beforeEach(() => {
  localStorage.clear();
  document.documentElement.classList.remove(DARK_CLASS);
  document.documentElement.lang = 'en';
  pathname = '/';
  auth.user = { id: 'ada' };
  router.replace.mockReset();
  logout.mockReset();
  vi.mocked(toast.error).mockReset();
  vi.mocked(getUserProfile).mockReset().mockResolvedValue(PROFILE);
  for (const read of [getContextInsights, getOwnerContainers, getOwnerResources, getOwnerTokens])
    vi.mocked(read).mockReset().mockRejectedValue(new Error('Not part of this test'));
  vi.stubGlobal(
    'matchMedia',
    vi.fn((media: string) => ({
      matches: false,
      media,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  document.documentElement.classList.remove(DARK_CLASS);
  document.documentElement.lang = 'en';
});

function renderMenu(
  branding: Partial<SiteBranding> = {},
  variant: 'sidebar' | 'header' = 'sidebar',
) {
  return render(
    <ThemeProvider>
      <LocaleProvider>
        <SiteConfigProvider
          config={{
            ...NEUTRAL_SITE_CONFIG,
            branding: { ...NEUTRAL_SITE_CONFIG.branding, ...branding },
          }}
        >
          <AboutProvider>
            <AccountMenu variant={variant} />
          </AboutProvider>
        </SiteConfigProvider>
      </LocaleProvider>
    </ThemeProvider>,
  );
}

async function openMenu() {
  const trigger = await screen.findByRole('button', { name: 'Account menu: Ada Lovelace' });
  fireEvent.click(trigger);
  return screen.getByRole('menu', { name: 'Account menu' });
}

function submenu(name: string) {
  fireEvent.click(screen.getByRole('menuitem', { name }));
  return screen.getByRole('menu', { name });
}

describe('account menu', () => {
  it("shows who is signed in, with the account's fixed companion until a photo is uploaded, and a name saved elsewhere in the tab without reloading", async () => {
    renderMenu();
    const trigger = await screen.findByRole('button', { name: 'Account menu: Ada Lovelace' });
    expect(trigger).toHaveTextContent('Ada Lovelace');
    expect(trigger.querySelector('img')).toHaveAttribute('src', PROFILE.companion_data_url);
    expect(trigger).toHaveAttribute('aria-haspopup', 'menu');
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    act(() => announceProfileSaved({ ...PROFILE, first_name: 'Augusta', revision: 2 }));
    expect(
      screen.getByRole('button', { name: 'Account menu: Augusta Lovelace' }),
    ).toBeInTheDocument();
    expect(getUserProfile).toHaveBeenCalledTimes(1);
  });

  it('shows a placeholder, not a stale picture, until the profile answers', () => {
    vi.mocked(getUserProfile).mockReturnValue(new Promise(() => {}));
    renderMenu();
    const trigger = screen.getByRole('button', { name: /^Account menu/ });
    expect(trigger.querySelector('img')).toBeNull();
    expect(trigger).toHaveTextContent('·');
  });

  it('uses the email when no name is set, and the uploaded photo when there is one', async () => {
    vi.mocked(getUserProfile).mockResolvedValue({
      ...PROFILE,
      first_name: '',
      last_name: '',
      image_data_url: 'data:image/png;base64,AAAA',
    });
    renderMenu();
    const trigger = await screen.findByRole('button', { name: 'Account menu: ada@example.com' });
    expect(trigger.querySelector('img')).toHaveAttribute('src', 'data:image/png;base64,AAAA');
  });

  it('names an account with no saved name by its sign-up name, as the Account page does', async () => {
    auth.user = { id: 'ada', identity: { label: 'ada@example.com', user_name: 'Jason' } };
    vi.mocked(getUserProfile).mockResolvedValue({ ...PROFILE, first_name: '', last_name: '' });
    renderMenu();
    const trigger = await screen.findByRole('button', { name: 'Account menu: Jason' });
    fireEvent.click(trigger);
    const menu = screen.getByRole('menu', { name: 'Account menu' });
    expect(within(menu).getByText('ada@example.com')).toBeInTheDocument();
    act(() => announceProfileSaved({ ...PROFILE, last_name: '', revision: 2 }));
    expect(screen.getByRole('button', { name: 'Account menu: Ada' })).toBeInTheDocument();
  });

  it('names an account without an email or a name by the name it signs in with', async () => {
    auth.user = { id: 'ada', identity: { label: 'ada-lab' } };
    vi.mocked(getUserProfile).mockResolvedValue({
      ...PROFILE,
      email: '',
      first_name: '',
      last_name: '',
    });
    renderMenu();
    const trigger = await screen.findByRole('button', { name: 'Account menu: ada-lab' });
    expect(trigger).toHaveTextContent('ada-lab');
    fireEvent.click(trigger);
    const menu = screen.getByRole('menu', { name: 'Account menu' });
    expect(within(menu).getByText('ada-lab')).toBeInTheDocument();
  });

  it('holds the account pages, preferences, help, About and sign-out', async () => {
    pathname = '/settings/my-settings';
    renderMenu({ docsUrl: 'https://docs.example/agents' });
    const menu = await openMenu();

    expect(within(menu).getByText('ada@example.com')).toBeInTheDocument();
    expect(
      within(menu)
        .getAllByRole('menuitem')
        .map((item) => item.textContent),
    ).toEqual([
      'My settings',
      'Appearance',
      'Language',
      'Help',
      'About',
      'Switch account',
      'Log out',
    ]);
    const settings = within(menu).getByRole('menuitem', { name: 'My settings' });
    expect(settings).toHaveAttribute('href', '/settings/my-settings');
    expect(settings).toHaveAttribute('aria-current', 'page');
    expect(document.activeElement).toBe(settings);
  });

  it('switches account through the login page, back to this page, and leaves out Help without docs or contact', async () => {
    pathname = '/ajob_123';
    renderMenu();
    const menu = await openMenu();

    const item = within(menu).getByRole('menuitem', { name: 'Switch account' });
    const url = new URL(item.getAttribute('href') ?? '', 'https://agents.example');

    expect(url.pathname).toBe('/login');
    expect(url.searchParams.get('return_to')).toBe('/ajob_123');
    expect(
      within(menu)
        .getAllByRole('menuitem')
        .map((entry) => entry.textContent),
    ).toEqual(['My settings', 'Appearance', 'Language', 'About', 'Switch account', 'Log out']);
    expect(menu.querySelector('a[href=""]')).toBeNull();
  });

  it('switches the theme from Appearance and remembers it', async () => {
    renderMenu();
    await openMenu();
    const appearance = submenu('Appearance');
    expect(within(appearance).getByRole('menuitemradio', { name: 'System' })).toHaveAttribute(
      'aria-checked',
      'true',
    );

    fireEvent.click(within(appearance).getByRole('menuitemradio', { name: 'Dark' }));
    expect(document.documentElement).toHaveClass(DARK_CLASS);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('dark');
    expect(within(appearance).getByRole('menuitemradio', { name: 'Dark' })).toHaveAttribute(
      'aria-checked',
      'true',
    );

    fireEvent.click(within(appearance).getByRole('menuitemradio', { name: 'Light' }));
    expect(document.documentElement).not.toHaveClass(DARK_CLASS);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('light');
  });

  it('switches the display language from Language and retranslates the menu', async () => {
    renderMenu();
    await openMenu();
    const language = submenu('Language');
    fireEvent.click(within(language).getByRole('menuitemradio', { name: '简体中文' }));

    expect(localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('zh-CN');
    expect(document.documentElement.lang).toBe('zh-Hans');
    const menu = screen.getByRole('menu', { name: '账号菜单' });
    expect(within(menu).getByRole('menuitem', { name: '退出登录' })).toBeInTheDocument();
  });

  it('opens the docs in a new tab and a mail contact in the mail client', async () => {
    renderMenu({
      appName: 'Acme Cloud Agent',
      orgName: 'Acme',
      docsUrl: 'https://docs.acme.example/agents',
      contactUrl: 'mailto:help@acme.example',
    });
    await openMenu();
    const help = submenu('Help');

    const docs = within(help).getByRole('menuitem', { name: 'Acme docs' });
    expect(docs).toHaveAttribute('href', 'https://docs.acme.example/agents');
    expect(docs).toHaveAttribute('target', '_blank');
    expect(docs).toHaveAttribute('rel', 'noopener noreferrer');

    const contact = within(help).getByRole('menuitem', { name: 'Contact us' });
    expect(contact).toHaveAttribute('href', 'mailto:help@acme.example');
    expect(contact).not.toHaveAttribute('target');
  });

  it('names the docs after the app without an organization, and opens a contact page in a tab', async () => {
    renderMenu({
      appName: 'Acme Cloud Agent',
      contactUrl: 'https://acme.example/support',
    });
    await openMenu();
    const help = submenu('Help');

    expect(within(help).queryByRole('menuitem', { name: /docs/ })).not.toBeInTheDocument();
    expect(within(help).getByRole('menuitem', { name: 'Contact us' })).toHaveAttribute(
      'target',
      '_blank',
    );

    cleanup();
    renderMenu({ appName: 'Acme Cloud Agent', docsUrl: 'https://docs.acme.example/' });
    await openMenu();
    expect(
      within(submenu('Help')).getByRole('menuitem', { name: 'Acme Cloud Agent docs' }),
    ).toBeInTheDocument();
  });

  it('opens centered on the row and fits a long docs name in the Help submenu', async () => {
    vi.stubGlobal('innerWidth', 1200);
    vi.stubGlobal('innerHeight', 800);
    renderMenu({ appName: 'FreeInference Cloud Agent', docsUrl: 'https://docs.example/' });
    const trigger = await screen.findByRole('button', { name: 'Account menu: Ada Lovelace' });
    trigger.getBoundingClientRect = () =>
      ({ left: 0, right: 300, width: 300, top: 740, bottom: 780, height: 40 }) as DOMRect;
    fireEvent.click(trigger);
    const menu = screen.getByRole('menu', { name: 'Account menu' });
    // (300 - 248) / 2: centered over the row, not pinned to its left edge.
    expect(menu).toHaveStyle({ left: '26px' });

    const help = submenu('Help');
    expect(help).toHaveStyle({ width: 'max-content', minWidth: '216px', maxWidth: '360px' });
    expect(
      within(help).getByRole('menuitem', { name: 'FreeInference Cloud Agent docs' }),
    ).toBeInTheDocument();
  });

  it('places a submenu again in a window narrowed beside it, and measures it off screen each time it opens', async () => {
    vi.stubGlobal('innerWidth', 1200);
    vi.stubGlobal('innerHeight', 800);
    vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(216);
    renderMenu();
    const trigger = await screen.findByRole('button', { name: 'Account menu: Ada Lovelace' });
    trigger.getBoundingClientRect = () => new DOMRect(0, 740, 288, 40);
    const menu = await openMenu();
    menu.getBoundingClientRect = () =>
      new DOMRect(parseFloat(menu.style.left), parseFloat(menu.style.top), 248, 300);
    expect(submenu('Appearance')).toHaveStyle({ left: '272px' });

    vi.stubGlobal('innerWidth', 400);
    fireEvent(window, new Event('resize'));
    expect(menu).toHaveStyle({ left: '20px' });
    // 400 - 216 - 8: it covers part of the menu, and ends at the margin.
    expect(screen.getByRole('menu', { name: 'Appearance' })).toHaveStyle({ left: '176px' });

    fireEvent.keyDown(document.activeElement!, { key: 'ArrowLeft' });
    const measuredAt: string[] = [];
    vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockImplementation(function (
      this: HTMLElement,
    ) {
      if (this.getAttribute('aria-label') === 'Language') measuredAt.push(this.style.left);
      return 216;
    });
    expect(submenu('Language')).toHaveStyle({ left: '176px' });
    expect(measuredAt[0]).toBe('-9999px');
  });

  it('opens on whole pixels from a trigger on a fraction of one', async () => {
    vi.stubGlobal('innerWidth', 1200);
    vi.stubGlobal('innerHeight', 800);
    renderMenu();
    const trigger = await screen.findByRole('button', { name: 'Account menu: Ada Lovelace' });
    trigger.getBoundingClientRect = () =>
      ({ left: 0, right: 305, width: 305, top: 435.18, bottom: 475.18, height: 40 }) as DOMRect;
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(300);
    fireEvent.click(trigger);
    // (305 - 248) / 2 and 435.18 - 6 - 300.
    expect(screen.getByRole('menu', { name: 'Account menu' })).toHaveStyle({
      left: '29px',
      top: '129px',
    });
  });

  it('keeps a centered menu on screen next to a trigger at the edge', async () => {
    vi.stubGlobal('innerWidth', 1200);
    vi.stubGlobal('innerHeight', 800);
    renderMenu({}, 'header');
    const trigger = await screen.findByRole('button', { name: 'Account menu: Ada Lovelace' });
    trigger.getBoundingClientRect = () =>
      ({ left: 1160, right: 1192, width: 32, top: 8, bottom: 40, height: 32 }) as DOMRect;
    fireEvent.click(trigger);
    // 1200 - 248 - 8: the right edge stops at the margin.
    expect(screen.getByRole('menu', { name: 'Account menu' })).toHaveStyle({ left: '944px' });
  });

  it('works from the keyboard: arrows, into a submenu and back, Escape', async () => {
    localStorage.setItem(THEME_STORAGE_KEY, 'dark');
    renderMenu();
    const trigger = await screen.findByRole('button', { name: 'Account menu: Ada Lovelace' });
    fireEvent.keyDown(trigger, { key: 'ArrowDown' });
    const menu = screen.getByRole('menu', { name: 'Account menu' });
    expect(document.activeElement).toBe(
      within(menu).getByRole('menuitem', { name: 'My settings' }),
    );

    fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' });
    const appearance = within(menu).getByRole('menuitem', { name: 'Appearance' });
    expect(document.activeElement).toBe(appearance);

    fireEvent.keyDown(appearance, { key: 'ArrowRight' });
    const panel = screen.getByRole('menu', { name: 'Appearance' });
    expect(appearance).toHaveAttribute('aria-expanded', 'true');
    expect(document.activeElement).toBe(within(panel).getByRole('menuitemradio', { name: 'Dark' }));

    fireEvent.keyDown(document.activeElement!, { key: 'ArrowLeft' });
    expect(screen.queryByRole('menu', { name: 'Appearance' })).not.toBeInTheDocument();
    expect(document.activeElement).toBe(appearance);

    fireEvent.keyDown(document.activeElement!, { key: 'End' });
    expect(document.activeElement).toBe(within(menu).getByRole('menuitem', { name: 'Log out' }));

    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);
  });

  it('focuses the panel on a pointer click, then lets the keyboard enter either end', async () => {
    renderMenu();
    const trigger = await screen.findByRole('button', { name: 'Account menu: Ada Lovelace' });
    fireEvent.click(trigger, { detail: 1 });
    const menu = screen.getByRole('menu', { name: 'Account menu' });
    expect(menu).toHaveFocus();
    expect(within(menu).getByRole('menuitem', { name: 'My settings' })).not.toHaveFocus();

    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    expect(within(menu).getByRole('menuitem', { name: 'My settings' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(trigger).toHaveFocus();

    fireEvent.click(trigger, { detail: 1 });
    const reopened = screen.getByRole('menu', { name: 'Account menu' });
    fireEvent.keyDown(reopened, { key: 'ArrowUp' });
    expect(within(reopened).getByRole('menuitem', { name: 'Log out' })).toHaveFocus();
  });

  it('moves focus into a submenu clicked after the pointer opened it, and no further', async () => {
    localStorage.setItem(THEME_STORAGE_KEY, 'dark');
    renderMenu();
    await openMenu();
    const menu = screen.getByRole('menu', { name: 'Account menu' });
    const appearance = within(menu).getByRole('menuitem', { name: 'Appearance' });

    fireEvent.pointerEnter(appearance);
    fireEvent.click(appearance);
    const panel = screen.getByRole('menu', { name: 'Appearance' });
    expect(document.activeElement).toBe(within(panel).getByRole('menuitemradio', { name: 'Dark' }));

    const settings = within(menu).getByRole('menuitem', { name: 'My settings' });
    settings.focus();
    fireEvent.pointerEnter(within(menu).getByRole('menuitem', { name: 'Language' }));
    expect(screen.getByRole('menu', { name: 'Language' })).toBeInTheDocument();
    expect(document.activeElement).toBe(settings);
  });

  it('closes on Escape wherever focus is, a submenu first, and claims the key', async () => {
    const page = vi.fn();
    renderMenu();
    const trigger = await screen.findByRole('button', { name: 'Account menu: Ada Lovelace' });
    window.addEventListener('keydown', page);
    await openMenu();
    submenu('Appearance');
    act(() => (document.activeElement as HTMLElement).blur());
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(screen.queryByRole('menu', { name: 'Appearance' })).not.toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: 'Appearance' })).toHaveFocus();
    act(() => (document.activeElement as HTMLElement).blur());
    fireEvent.keyDown(document.body, { key: 'Escape' });
    window.removeEventListener('keydown', page);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
    expect(page).not.toHaveBeenCalled();
  });

  it('stays open while the page behind it scrolls, and closes when focus goes elsewhere', async () => {
    renderMenu();
    render(<button type="button">Elsewhere</button>);
    const menu = await openMenu();
    fireEvent.scroll(document.createElement('div'));
    fireEvent.scroll(window);
    fireEvent.scroll(menu);
    expect(menu).toBeInTheDocument();
    act(() => screen.getByRole('button', { name: 'Elsewhere' }).focus());
    expect(menu).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Elsewhere' })).toHaveFocus();
  });

  it('goes on from its button on Tab, from the menu and from a submenu', async () => {
    renderMenu();
    const trigger = await screen.findByRole('button', { name: 'Account menu: Ada Lovelace' });
    await openMenu();
    fireEvent.keyDown(document.activeElement!, { key: 'Tab' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
    await openMenu();
    submenu('Language');
    fireEvent.keyDown(document.activeElement!, { key: 'Tab' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('closes on a click outside', async () => {
    renderMenu();
    await openMenu();
    submenu('Appearance');
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it("opens About in place of the menu, with the release and Terms, and hands focus back to the menu's button", async () => {
    renderMenu({ appName: 'Acme Cloud Agent' }, 'header');
    const trigger = await screen.findByRole('button', { name: 'Account menu: Ada Lovelace' });
    fireEvent.keyDown(trigger, { key: 'ArrowDown' });
    const menu = screen.getByRole('menu', { name: 'Account menu' });
    for (const key of ['End', 'ArrowUp', 'ArrowUp'])
      fireEvent.keyDown(document.activeElement!, { key });
    const about = within(menu).getByRole('menuitem', { name: 'About' });
    expect(about).toHaveFocus();
    fireEvent.click(about);

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    const dialog = screen.getByRole('dialog', { name: 'About Acme Cloud Agent' });
    expect(within(dialog).getByText('Version')).toBeInTheDocument();
    expect(within(dialog).getByRole('link', { name: 'Terms' })).toHaveAttribute('href', '/terms');

    fireEvent.keyDown(dialog, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('is the avatar alone in the header', async () => {
    renderMenu({}, 'header');
    const trigger = await screen.findByRole('button', { name: 'Account menu: Ada Lovelace' });
    expect(trigger).not.toHaveTextContent('Ada Lovelace');
  });
});

describe('account menu sign-out', () => {
  it('leaves for the start page once the session has ended', async () => {
    logout.mockResolvedValueOnce(undefined);
    renderMenu();
    const menu = await openMenu();
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Log out' }));
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith('/'));
    expect(toast.error).not.toHaveBeenCalled();
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  describe('areas and status', () => {
    const admin = { allowed: true, permissions: ['agent.use', 'agent.admin'] };
    const item = (menu: HTMLElement, name: string) =>
      within(menu).queryByRole('menuitem', { name });

    it('offers Usage to an account that may use agents, after My settings', async () => {
      auth.user = {
        id: 'ada',
        agent_access: { allowed: true, permissions: ['agent.use'] },
      };
      renderMenu();
      const menu = await openMenu();
      const items = within(menu)
        .getAllByRole('menuitem')
        .map((entry) => entry.textContent);
      expect(items.slice(0, 3)).toEqual(['My settings', 'Usage', 'Appearance']);
      expect(item(menu, 'Usage')).toHaveAttribute('href', '/usage');

      fireEvent.click(item(menu, 'Usage')!);
      expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    });

    it('reads what Usage opens on as the menu opens, once', async () => {
      const first = [getOwnerContainers, getOwnerTokens, getOwnerResources, getContextInsights].map(
        (read) => vi.mocked(read as () => Promise<object>).mockResolvedValue({}),
      );
      auth.user = {
        id: 'reads-ahead',
        agent_access: { allowed: true, permissions: ['agent.use'] },
      };
      renderMenu();
      const trigger = await screen.findByRole('button', { name: 'Account menu: Ada Lovelace' });
      expect(getOwnerContainers).not.toHaveBeenCalled();
      for (let opened = 0; opened < 2; opened += 1) {
        fireEvent.click(trigger);
        await waitFor(() => first.forEach((read) => expect(read).toHaveBeenCalledOnce()));
        await act(async () => fireEvent.click(trigger));
      }
    });

    it('offers no Usage, and reads none, for an account that may not use agents', async () => {
      auth.user = { id: 'waiting', agent_access: { allowed: false, permissions: [] } };
      renderMenu();
      expect(item(await openMenu(), 'Usage')).not.toBeInTheDocument();
      await act(async () => undefined);
      expect(getOwnerContainers).not.toHaveBeenCalled();
    });

    it('offers Admin to an administrator, after Usage', async () => {
      auth.user = { id: 'ada', agent_access: admin };
      renderMenu();
      const menu = await openMenu();
      const items = within(menu)
        .getAllByRole('menuitem')
        .map((entry) => entry.textContent);
      expect(items.slice(0, 3)).toEqual(['My settings', 'Usage', 'Admin']);
      expect(item(menu, 'Admin')).toHaveAttribute('href', '/admin');
      expect(item(menu, 'Admin')).not.toHaveAttribute('aria-current');
      expect(item(menu, 'Admin')).not.toHaveAttribute('target');

      fireEvent.click(item(menu, 'Admin')!);
      expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    });

    it.each([
      ['no decision', undefined],
      ['use only', { allowed: true, permissions: ['agent.use'] }],
      ['a refusal that lists it', { allowed: false, permissions: ['agent.admin'] }],
    ])('leaves Admin out for an account with %s', async (_case, access) => {
      auth.user = { id: 'ada', agent_access: access };
      pathname = '/admin/users';
      renderMenu();
      expect(item(await openMenu(), 'Admin')).not.toBeInTheDocument();
    });

    it.each([
      ['/', null, null, null],
      ['/admin', 'page', null, null],
      ['/admin/runs/job-1', 'true', null, null],
      ['/administrator', null, null, null],
      ['/settings/my-settings', null, 'page', null],
      ['/usage', null, null, 'page'],
    ])(
      'marks the current area on %s: Admin %s, My settings %s, Usage %s',
      async (route, onAdmin, onSettings, onUsage) => {
        auth.user = { id: 'ada', agent_access: admin };
        pathname = route;
        renderMenu();
        const menu = await openMenu();
        expect(item(menu, 'Admin')?.getAttribute('aria-current') ?? null).toBe(onAdmin);
        expect(item(menu, 'My settings')?.getAttribute('aria-current') ?? null).toBe(onSettings);
        expect(item(menu, 'Usage')?.getAttribute('aria-current') ?? null).toBe(onUsage);
        expect(item(menu, 'Admin')?.classList.contains('font-medium')).toBe(onAdmin !== null);
      },
    );

    it('links Status at the configured status page, in a new tab', async () => {
      renderMenu({ statusUrl: 'https://status.example.test/' });
      const status = item(await openMenu(), 'Status');
      expect(status).toHaveAttribute('href', 'https://status.example.test/');
      expect(status).toHaveAttribute('target', '_blank');
      expect(status).toHaveAttribute('rel', 'noopener noreferrer');
    });

    it('omits Status when no status page is configured', async () => {
      // An empty `href` resolves to the current document, so rendering the
      // link anyway gave `target="_blank"` a second tab of the page you were on.
      renderMenu({ statusUrl: '' });
      const menu = await openMenu();
      expect(item(menu, 'Status')).not.toBeInTheDocument();
      expect(menu.querySelector('a[href=""]')).toBeNull();
    });
  });

  // The server kept the session, so this browser is still signed in. Leaving
  // the page as though it were not is what told the user they were done.
  it('says the session is still open when signing out failed', async () => {
    logout.mockRejectedValueOnce(new Error('HTTP 502: Bad Gateway'));
    renderMenu();
    const menu = await openMenu();
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Log out' }));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        'Could not log out. You are still signed in; try again.',
      ),
    );
    expect(router.replace).not.toHaveBeenCalled();
  });
});
