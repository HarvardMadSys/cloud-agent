'use client';

import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import toast from 'react-hot-toast';
import { useOpenAbout } from '@/components/AboutDialog';
import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { useLocale } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { useTheme } from '@/components/providers/ThemeProvider';
import { AvatarImage } from '@/components/features/profile/AvatarImage';
import { accountDisplayName } from '@/components/features/profile/accountName';
import { useUserProfile } from '@/components/features/profile/useUserProfile';
import type { AccountIdentity } from '@/lib/api/accounts';
import type { UserProfile } from '@/lib/api/userProfile';
import {
  BookIcon,
  CheckIcon,
  ChevronIcon,
  ContrastIcon,
  ExternalIcon,
  GearIcon,
  GlobeIcon,
  HelpIcon,
  InfoIcon,
  LogOutIcon,
  MailIcon,
  RefreshIcon,
  MonitorIcon,
  MoonIcon,
  MoreIcon,
  PulseIcon,
  ShieldIcon,
  SunIcon,
} from '@/components/features/settings/icons';
import { isSettingsPath, SETTINGS_PATHS } from '@/components/features/settings/navigation';
import {
  MENU_ACTIONS,
  MENU_DIVIDER,
  MENU_ROW,
  MENU_ROW_SELECTED,
} from '@/components/ui/menuStyles';
import { accountSignInUrl } from '@/lib/auth/signin';
import { LOCALES, LOCALE_LABELS } from '@/lib/i18n/locales';
import { THEME_PREFERENCES, type ThemePreference } from '@/lib/theme';
import { ExitGhost } from '@/lib/exitGhost';

type Submenu = 'appearance' | 'language' | 'help';

const THEME_ICONS: Record<ThemePreference, typeof SunIcon> = {
  light: SunIcon,
  dark: MoonIcon,
  system: MonitorIcon,
};

const THEME_LABEL_KEYS = {
  light: 'settings.appearance.light',
  dark: 'settings.appearance.dark',
  system: 'settings.appearance.system',
} as const;

const MENU_WIDTH = 248;
const SUBMENU_WIDTH = 216;
// A submenu grows with its longest label, such as a deployment's
// "<organization> Docs", up to this width; past it the label is cut.
const SUBMENU_MAX_WIDTH = 360;
const EDGE = 8;
/** Where Admin opens: its Overview. */
const ADMIN_HREF = '/admin';

const PANEL = `${MENU_ACTIONS} fixed z-[70] max-h-[calc(100dvh-1rem)]`;
const ITEM = MENU_ROW;
const SEPARATOR = MENU_DIVIDER;

/** What an ordinary item takes from the menu: see `plain` there. */
type ItemProps = { onChoose: () => void; tabIndex: -1; onPointerEnter: () => void };

/**
 * Admin, for an administrator only, matching the endpoints it calls. The guard
 * on the page is the one that counts; hiding the item only keeps it out of the
 * way of everyone else. `aria-current` is `page` on the page the item opens
 * and `true` elsewhere in Admin.
 */
function AdminItem({ pathname, onChoose, ...plain }: ItemProps & { pathname: string | null }) {
  const { t } = useLocale();
  const { state } = useAuth();
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) return null;
  const path = pathname ?? '';
  const current = path === '/admin' || path.startsWith('/admin/');
  return (
    <Link
      role="menuitem"
      href={ADMIN_HREF}
      aria-current={current ? (path === ADMIN_HREF ? 'page' : 'true') : undefined}
      className={`${ITEM} ${current ? 'font-medium' : ''}`}
      onClick={onChoose}
      {...plain}
    >
      <ShieldIcon className="h-4 w-4 shrink-0 text-muted" />
      <span className="min-w-0 flex-1 truncate">{t('nav.admin')}</span>
    </Link>
  );
}

/**
 * The deployment's status page. Guarded like every other external link here,
 * and for a sharper reason than tidiness: an anchor with an empty `href`
 * resolves to the current document, so with `target="_blank"` an unconfigured
 * status URL opened a second tab showing the page you were already on. A
 * deployment with no status page has no Status item.
 */
function StatusItem({ onChoose, ...plain }: ItemProps) {
  const { t } = useLocale();
  const { branding } = useSiteConfig();
  if (!branding.statusUrl) return null;
  return (
    <a
      role="menuitem"
      href={branding.statusUrl}
      target="_blank"
      rel="noopener noreferrer"
      className={ITEM}
      onClick={onChoose}
      {...plain}
    >
      <PulseIcon className="h-4 w-4 shrink-0 text-muted" />
      <span className="min-w-0 flex-1 truncate">{t('nav.status')}</span>
      <ExternalIcon className="h-3.5 w-3.5 shrink-0 text-muted" />
    </a>
  );
}

/**
 * How the menu names the signed-in account once its profile has answered:
 * `signedInAs` is its email, else the name it signs in with (its login name or
 * phone, as Accounts on this browser lists it); `label` is the account's one
 * name (`accountDisplayName`), as the Account page's header shows it too.
 */
function accountNames(profile: UserProfile | null, identity: AccountIdentity | undefined) {
  if (!profile) return { label: '', signedInAs: '' };
  const signedInAs = profile.email || identity?.label || '';
  return { label: accountDisplayName(profile, identity?.user_name, signedInAs), signedInAs };
}

/**
 * The signed-in account and everything about it: who you are, the website's
 * own preferences, help, About (the deployment's release, Terms and credits),
 * and signing out. One place for them instead of a row of header links, the
 * way most chat apps keep them in the sidebar's corner.
 *
 * It is also how the reader changes area: My settings, and Admin for an
 * administrator, each marked while the reader is in it. The app's name and
 * "New task" lead back to the tasks. The deployment's status page, when it has
 * one, is here too.
 *
 * `sidebar` is the full row at the bottom of the task list; `header` is the
 * avatar alone, for when the task list is hidden and the row with it.
 */
export function AccountMenu({ variant }: { variant: 'sidebar' | 'header' }) {
  const { t, locale, setLocale } = useLocale();
  const { preference, setPreference } = useTheme();
  const { state, logout } = useAuth();
  const { branding } = useSiteConfig();
  const router = useRouter();
  const pathname = usePathname();
  const userId = state.user?.id;
  const { profile } = useUserProfile(userId);

  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const submenuPanel = useRef<HTMLDivElement>(null);
  const submenuParents = useRef<Partial<Record<Submenu, HTMLButtonElement | null>>>({});
  const [open, setOpen] = useState(false);
  const focusFirstOnOpen = useRef(false);
  const [submenu, setSubmenu] = useState<Submenu | null>(null);
  // Whether opening the submenu should move focus into it: yes from the
  // keyboard, no when the pointer merely passes over its parent.
  const focusSubmenu = useRef(false);
  const [menuPosition, setMenuPosition] = useState<{
    left: number;
    top: number;
    transformOrigin: string;
  } | null>(null);
  const [submenuPosition, setSubmenuPosition] = useState<{
    left: number;
    top: number;
    transformOrigin: string;
  } | null>(null);
  const showAbout = useOpenAbout(trigger);

  const { label, signedInAs } = accountNames(profile, state.user?.identity);
  const imageDataUrl = profile?.image_data_url ?? undefined;
  const companionDataUrl = profile?.companion_data_url || undefined;
  const docsLabel =
    branding.orgName || branding.appName
      ? t('nav.docsNamed', { name: branding.orgName || branding.appName })
      : t('nav.docs');
  const hasHelp = Boolean(branding.docsUrl || branding.contactUrl);
  const onSettings = isSettingsPath(pathname ?? '');

  const close = (returnFocus = true) => {
    setOpen(false);
    setSubmenu(null);
    setMenuPosition(null);
    setSubmenuPosition(null);
    if (returnFocus) trigger.current?.focus();
  };

  // Placed after the panel has rendered, because its height depends on which
  // links this deployment has. Centered on the trigger, kept on screen; above
  // it when it sits low on the screen (the sidebar row), below it otherwise
  // (the header avatar).
  useLayoutEffect(() => {
    if (!open || !menu.current || !trigger.current) return;
    const anchor = trigger.current.getBoundingClientRect();
    const height = menu.current.offsetHeight;
    const width = Math.min(MENU_WIDTH, window.innerWidth - EDGE * 2);
    const centered = anchor.left + (anchor.width - width) / 2;
    const left = Math.max(EDGE, Math.min(centered, window.innerWidth - width - EDGE));
    const above = anchor.top > window.innerHeight / 2;
    let top = above ? anchor.top - height - 6 : anchor.bottom + 6;
    top = Math.max(EDGE, Math.min(top, window.innerHeight - height - EDGE));
    // The panel grows from the trigger (`ui-pop`): from its lower edge when it
    // opens upward, from its upper edge otherwise, at the trigger's centre.
    const originX = Math.max(0, Math.min(anchor.left + anchor.width / 2 - left, width));
    setMenuPosition({ left, top, transformOrigin: `${originX}px ${above ? '100%' : '0'}` });
    // Pointer opening gives the panel keyboard control without highlighting a
    // row the pointer has never visited. Keyboard opening starts on a row.
    if (focusFirstOnOpen.current) {
      menu.current.querySelector<HTMLElement>('[role="menuitem"]')?.focus();
    } else {
      menu.current.focus({ preventScroll: true });
    }
  }, [open]);

  // Beside its parent item: to the right when it fits, else to the left, else
  // over the menu (a phone-width sidebar has room for neither).
  useLayoutEffect(() => {
    const parent = submenu ? submenuParents.current[submenu] : null;
    if (!submenu || !parent || !menu.current || !submenuPanel.current || !menuPosition) {
      setSubmenuPosition(null);
      return;
    }
    const item = parent.getBoundingClientRect();
    const panel = menu.current.getBoundingClientRect();
    const height = submenuPanel.current.offsetHeight;
    const width = submenuPanel.current.offsetWidth;
    let left = panel.right + 4;
    if (left + width > window.innerWidth - EDGE) left = panel.left - width - 4;
    if (left < EDGE) left = Math.max(EDGE, window.innerWidth - width - EDGE);
    const top = Math.max(EDGE, Math.min(item.top - 6, window.innerHeight - height - EDGE));
    // It grows from its parent row (`ui-pop`): from the edge beside the menu,
    // at the row's middle, or from the row itself where it covers the menu.
    const originX = Math.max(
      0,
      Math.min((left > panel.left ? panel.right : panel.left) - left, width),
    );
    const originY = Math.max(0, Math.min(item.top + item.height / 2 - top, height));
    setSubmenuPosition({ left, top, transformOrigin: `${originX}px ${originY}px` });
    if (focusSubmenu.current) {
      focusSubmenu.current = false;
      focusIntoSubmenu();
    }
  }, [submenu, menuPosition]);

  function focusIntoSubmenu() {
    const panel = submenuPanel.current;
    if (!panel) return;
    const items = panel.querySelectorAll<HTMLElement>('[role="menuitem"], [role="menuitemradio"]');
    (panel.querySelector<HTMLElement>('[aria-checked="true"]') ?? items[0])?.focus();
  }

  // Outside clicks close it; so do resizing and scrolling, which would leave
  // a fixed panel floating away from the row it belongs to.
  useEffect(() => {
    if (!open) return;
    const dismiss = () => {
      setOpen(false);
      setSubmenu(null);
      setMenuPosition(null);
      setSubmenuPosition(null);
    };
    const outside = (event: PointerEvent) => {
      const target = event.target as Node;
      if (
        !menu.current?.contains(target) &&
        !submenuPanel.current?.contains(target) &&
        !trigger.current?.contains(target)
      )
        dismiss();
    };
    document.addEventListener('pointerdown', outside);
    window.addEventListener('resize', dismiss);
    window.addEventListener('scroll', dismiss, true);
    return () => {
      document.removeEventListener('pointerdown', outside);
      window.removeEventListener('resize', dismiss);
      window.removeEventListener('scroll', dismiss, true);
    };
  }, [open]);

  const openSubmenu = (key: Submenu, withFocus: boolean) => {
    if (key === submenu) {
      // Already open: the pointer opened it on its way to this click. Nothing
      // re-renders, so focus it now rather than leave the request pending for
      // whichever submenu the pointer next passes over.
      if (withFocus) focusIntoSubmenu();
      return;
    }
    focusSubmenu.current = withFocus;
    setSubmenu(key);
  };

  const closeSubmenu = () => {
    const parent = submenu ? submenuParents.current[submenu] : null;
    setSubmenu(null);
    parent?.focus();
  };

  function moveFocus(panel: HTMLElement | null, key: string) {
    if (!panel) return;
    const items = [
      ...panel.querySelectorAll<HTMLElement>('[role="menuitem"], [role="menuitemradio"]'),
    ];
    if (!items.length) return;
    const current = items.indexOf(document.activeElement as HTMLElement);
    const next =
      key === 'Home'
        ? 0
        : key === 'End'
          ? items.length - 1
          : current < 0
            ? key === 'ArrowDown'
              ? 0
              : items.length - 1
            : (current + (key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
    items[next].focus();
  }

  // About belongs to the agents layout, so it outlasts this menu when the task
  // list folds; it hands focus back to the account button on the page then.
  const openAbout = () => {
    close(false);
    showAbout();
  };

  const handleLogout = async () => {
    close(false);
    try {
      await logout();
    } catch {
      // The session cookie is still set, so this browser is still signed in.
      toast.error(t('nav.logOutFailed'));
      return;
    }
    router.replace('/');
  };

  const avatar = (size: string) => (
    <span
      aria-hidden="true"
      className={`${size} flex shrink-0 items-center justify-center overflow-hidden rounded-full bg-border text-[12px] font-semibold text-foreground/80`}
    >
      {/* The uploaded photo, else the account's fixed companion, both from
          the profile read; an initial until it answers. */}
      {imageDataUrl || companionDataUrl ? (
        <AvatarImage imageDataUrl={imageDataUrl} companionDataUrl={companionDataUrl} />
      ) : (
        (label.charAt(0) || '·').toUpperCase()
      )}
    </span>
  );

  const parentItem = (key: Submenu, icon: React.ReactNode, text: string) => (
    <button
      ref={(element) => {
        submenuParents.current[key] = element;
      }}
      type="button"
      role="menuitem"
      tabIndex={-1}
      aria-haspopup="menu"
      aria-expanded={submenu === key}
      className={`${ITEM} ${submenu === key ? 'bg-surface-hover' : ''}`}
      onPointerEnter={() => openSubmenu(key, false)}
      onClick={() => openSubmenu(key, true)}
      onKeyDown={(event) => {
        if (event.key === 'ArrowRight') {
          event.preventDefault();
          openSubmenu(key, true);
        }
      }}
    >
      <span className="text-muted">{icon}</span>
      <span className="min-w-0 flex-1 truncate">{text}</span>
      <ChevronIcon className="h-3.5 w-3.5 shrink-0 text-muted" />
    </button>
  );

  // Hovering an ordinary item closes an open submenu, as in a native menu.
  const plain = { tabIndex: -1, onPointerEnter: () => setSubmenu(null) } as const;

  return (
    <>
      <button
        ref={trigger}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={label ? `${t('nav.account')}: ${label}` : t('nav.account')}
        title={t('nav.account')}
        onClick={(event) => {
          if (open) {
            close();
          } else {
            focusFirstOnOpen.current = event.detail === 0;
            setOpen(true);
          }
        }}
        onKeyDown={(event) => {
          if (!open && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
            event.preventDefault();
            focusFirstOnOpen.current = true;
            setOpen(true);
          }
        }}
        className={
          variant === 'sidebar'
            ? `ui-focus-ring flex min-h-11 w-full items-center gap-2.5 rounded-md px-2 py-1.5 text-left text-[13.5px] font-medium leading-5 text-foreground transition-colors hover:bg-surface-hover ${open ? 'bg-surface-hover' : ''}`
            : 'ui-focus-ring inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full transition-colors hover:bg-surface-hover [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11'
        }
      >
        {avatar(variant === 'sidebar' ? 'h-6 w-6' : 'h-7 w-7')}
        {variant === 'sidebar' ? (
          <>
            <span className="min-w-0 flex-1 truncate">{label}</span>
            <MoreIcon className="h-3.5 w-3.5 shrink-0 text-muted" />
          </>
        ) : null}
      </button>
      {open &&
        createPortal(
          <>
            <div
              ref={menu}
              role="menu"
              tabIndex={-1}
              aria-label={t('nav.account')}
              style={{
                width: Math.min(MENU_WIDTH, window.innerWidth - EDGE * 2),
                ...(menuPosition ?? { left: -9999, top: -9999 }),
              }}
              className={`${PANEL} ui-pop outline-none`}
              onKeyDown={(event) => {
                if (event.key === 'Escape') {
                  event.preventDefault();
                  event.stopPropagation();
                  close();
                } else if (event.key === 'Tab') {
                  close(false);
                } else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
                  event.preventDefault();
                  setSubmenu(null);
                  moveFocus(menu.current, event.key);
                }
              }}
            >
              {signedInAs ? (
                <div className="truncate px-2.5 pb-1.5 pt-1 text-xs text-secondary">
                  {signedInAs}
                </div>
              ) : null}
              <Link
                role="menuitem"
                href={SETTINGS_PATHS.profile}
                aria-current={onSettings ? 'page' : undefined}
                className={`${ITEM} ${onSettings ? 'font-medium' : ''}`}
                onClick={() => close(false)}
                {...plain}
              >
                <GearIcon className="h-4 w-4 shrink-0 text-muted" />
                <span className="min-w-0 flex-1 truncate">{t('settings.title')}</span>
              </Link>
              <AdminItem pathname={pathname} onChoose={() => close(false)} {...plain} />
              <div role="separator" className={SEPARATOR} />
              {parentItem(
                'appearance',
                <ContrastIcon className="h-4 w-4 shrink-0" />,
                t('settings.appearance.title'),
              )}
              {parentItem(
                'language',
                <GlobeIcon className="h-4 w-4 shrink-0" />,
                t('settings.language.title'),
              )}
              {hasHelp
                ? parentItem('help', <HelpIcon className="h-4 w-4 shrink-0" />, t('nav.help'))
                : null}
              <StatusItem onChoose={() => close(false)} {...plain} />
              <button type="button" role="menuitem" className={ITEM} onClick={openAbout} {...plain}>
                <InfoIcon className="h-4 w-4 shrink-0 text-muted" />
                <span className="min-w-0 flex-1 truncate">{t('about.menuItem')}</span>
              </button>
              <div role="separator" className={SEPARATOR} />
              <a
                role="menuitem"
                href={accountSignInUrl(pathname)}
                className={ITEM}
                onClick={() => close(false)}
                {...plain}
              >
                <RefreshIcon className="h-4 w-4 shrink-0 text-muted" />
                <span className="min-w-0 flex-1 truncate">{t('nav.switchAccount')}</span>
              </a>
              <button
                type="button"
                role="menuitem"
                className={ITEM}
                onClick={() => void handleLogout()}
                {...plain}
              >
                <LogOutIcon className="h-4 w-4 shrink-0 text-muted" />
                <span className="min-w-0 flex-1 truncate">{t('nav.logOut')}</span>
              </button>
              <ExitGhost />
            </div>
            {submenu ? (
              <div
                // Each submenu is its own panel: one closes as the next opens.
                key={submenu}
                ref={submenuPanel}
                role="menu"
                aria-label={
                  submenu === 'appearance'
                    ? t('settings.appearance.title')
                    : submenu === 'language'
                      ? t('settings.language.title')
                      : t('nav.help')
                }
                style={{
                  width: 'max-content',
                  minWidth: Math.min(SUBMENU_WIDTH, window.innerWidth - EDGE * 2),
                  maxWidth: Math.min(SUBMENU_MAX_WIDTH, window.innerWidth - EDGE * 2),
                  ...(submenuPosition ?? { left: -9999, top: -9999 }),
                }}
                // Placed from its own layout size, which its growing does not change.
                className={`${PANEL} ui-pop`}
                onKeyDown={(event) => {
                  if (event.key === 'Escape' || event.key === 'ArrowLeft') {
                    event.preventDefault();
                    event.stopPropagation();
                    closeSubmenu();
                  } else if (event.key === 'Tab') {
                    close(false);
                  } else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
                    event.preventDefault();
                    moveFocus(submenuPanel.current, event.key);
                  }
                }}
              >
                {submenu === 'appearance' &&
                  THEME_PREFERENCES.map((option) => {
                    const Icon = THEME_ICONS[option];
                    return (
                      <button
                        key={option}
                        type="button"
                        role="menuitemradio"
                        aria-checked={preference === option}
                        tabIndex={-1}
                        className={preference === option ? MENU_ROW_SELECTED : ITEM}
                        onClick={() => setPreference(option)}
                      >
                        <Icon className="h-4 w-4 shrink-0 text-muted" />
                        <span className="min-w-0 flex-1 truncate">
                          {t(THEME_LABEL_KEYS[option])}
                        </span>
                        {preference === option ? (
                          <CheckIcon className="h-4 w-4 shrink-0 text-accent" />
                        ) : null}
                      </button>
                    );
                  })}
                {submenu === 'language' &&
                  LOCALES.map((option) => (
                    <button
                      key={option}
                      type="button"
                      role="menuitemradio"
                      aria-checked={locale === option}
                      tabIndex={-1}
                      lang={option}
                      className={locale === option ? MENU_ROW_SELECTED : ITEM}
                      onClick={() => setLocale(option)}
                    >
                      <span className="min-w-0 flex-1 truncate">{LOCALE_LABELS[option]}</span>
                      {locale === option ? (
                        <CheckIcon className="h-4 w-4 shrink-0 text-accent" />
                      ) : null}
                    </button>
                  ))}
                {submenu === 'help' ? (
                  <>
                    {/* Hidden rather than disabled when unset: an empty `href`
                        would reopen the current page in a new tab. */}
                    {branding.docsUrl ? (
                      <a
                        role="menuitem"
                        tabIndex={-1}
                        href={branding.docsUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className={ITEM}
                        onClick={() => close(false)}
                      >
                        <BookIcon className="h-4 w-4 shrink-0 text-muted" />
                        <span className="min-w-0 flex-1 truncate">{docsLabel}</span>
                        <ExternalIcon className="h-3.5 w-3.5 shrink-0 text-muted" />
                      </a>
                    ) : null}
                    {branding.contactUrl ? (
                      <a
                        role="menuitem"
                        tabIndex={-1}
                        href={branding.contactUrl}
                        // A mail link opens the mail client; a new tab for it
                        // would be left blank.
                        {...(branding.contactUrl.startsWith('mailto:')
                          ? {}
                          : { target: '_blank', rel: 'noopener noreferrer' })}
                        className={ITEM}
                        onClick={() => close(false)}
                      >
                        <MailIcon className="h-4 w-4 shrink-0 text-muted" />
                        <span className="min-w-0 flex-1 truncate">{t('nav.contact')}</span>
                        {branding.contactUrl.startsWith('mailto:') ? null : (
                          <ExternalIcon className="h-3.5 w-3.5 shrink-0 text-muted" />
                        )}
                      </a>
                    ) : null}
                  </>
                ) : null}
                <ExitGhost />
              </div>
            ) : null}
          </>,
          document.body,
        )}
    </>
  );
}
