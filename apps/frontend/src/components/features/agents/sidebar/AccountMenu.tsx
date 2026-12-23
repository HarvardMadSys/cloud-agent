'use client';

import { usePathname, useRouter } from 'next/navigation';
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import toast from 'react-hot-toast';
import { useOpenAbout } from '@/components/AboutDialog';
import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { useLocale } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { useTheme } from '@/components/providers/ThemeProvider';
import { preloadLandingPage } from '@/components/features/landing/preloadLandingPage';
import { AvatarImage } from '@/components/features/profile/AvatarImage';
import { accountDisplayName } from '@/components/features/profile/accountName';
import { useUserProfile } from '@/components/features/profile/useUserProfile';
import type { AccountIdentity } from '@/lib/api/accounts';
import type { UserProfile } from '@/lib/api/userProfile';
import {
  BookIcon,
  ChartIcon,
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
  PulseIcon,
  ShieldIcon,
  SunIcon,
} from '@/components/features/settings/icons';
import {
  isSettingsPath,
  SETTINGS_PATHS,
  USAGE_PATH,
} from '@/components/features/settings/navigation';
import { usePreloadedUsage } from '@/components/features/settings/usePreloadedUsage';
import {
  MENU_ACTIONS,
  MENU_DIVIDER,
  MENU_ROW,
  MENU_ROW_SELECTED,
} from '@/components/ui/menuStyles';
import { CheckIcon, ForwardIcon, MoreIcon } from '@/components/ui/icons';
import { accountSignInUrl } from '@/lib/auth/signin';
import { LOCALES, LOCALE_LABELS } from '@/lib/i18n/locales';
import { THEME_PREFERENCES, type ThemePreference } from '@/lib/theme';
import { ExitGhost } from '@/lib/exitGhost';
import { SectionLink } from '../SectionLink';
import { useSectionPath } from '../sectionOpening';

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
/** A submenu grows with its longest label, such as "<organization> Docs"; past this it is cut. */
const SUBMENU_MAX_WIDTH = 360;
const EDGE = 8;

const PANEL = `${MENU_ACTIONS} fixed z-[70] max-h-[calc(100dvh-1rem)]`;

/** An item's icon and words, with a mark on one that opens another site. */
function ItemText({
  icon: Icon,
  external = false,
  children,
}: {
  icon: typeof SunIcon;
  external?: boolean;
  children: string;
}) {
  return (
    <>
      <Icon className="h-4 w-4 shrink-0 text-muted" />
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {external ? <ExternalIcon className="h-3.5 w-3.5 shrink-0 text-muted" /> : null}
    </>
  );
}

/** What an ordinary item takes from the menu: see `plain` there. */
type ItemProps = { onChoose: () => void; tabIndex: -1; onPointerEnter: () => void };

/** One of the app's own pages. `current`: the page itself, or one of those under it. */
function PageItem({
  href,
  icon,
  label,
  current,
  onChoose,
  ...plain
}: ItemProps & {
  href: string;
  icon: typeof SunIcon;
  label: string;
  current: 'page' | 'true' | undefined;
}) {
  return (
    <SectionLink
      role="menuitem"
      href={href}
      aria-current={current}
      className={`${MENU_ROW} ${current ? 'font-medium' : ''}`}
      onClick={onChoose}
      {...plain}
    >
      <ItemText icon={icon}>{label}</ItemText>
    </SectionLink>
  );
}

/** The account's own usage, for an account that may use agents. */
function UsageItem({ pathname, ...item }: ItemProps & { pathname: string }) {
  const { t } = useLocale();
  const { state } = useAuth();
  const mayUse = hasAgentPermission(state.user?.agent_access, 'agent.use');
  usePreloadedUsage(mayUse ? state.user?.id : undefined);
  if (!mayUse) return null;
  return (
    <PageItem
      href={USAGE_PATH}
      icon={ChartIcon}
      label={t('settings.usage.title')}
      current={pathname === USAGE_PATH ? 'page' : undefined}
      {...item}
    />
  );
}

/** Admin, for an administrator only. The guard that counts is the page's own. */
function AdminItem({ pathname, ...item }: ItemProps & { pathname: string }) {
  const { t } = useLocale();
  const { state } = useAuth();
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) return null;
  const under = pathname.startsWith('/admin/') ? 'true' : undefined;
  return (
    <PageItem
      href="/admin"
      icon={ShieldIcon}
      label={t('nav.admin')}
      current={pathname === '/admin' ? 'page' : under}
      {...item}
    />
  );
}

/**
 * One of the deployment's own links; nothing when it has none, since an empty `href` would reopen
 * the current page.
 */
function DeploymentLink({
  href,
  icon,
  label,
  onChoose,
  ...plain
}: {
  href: string;
  icon: typeof SunIcon;
  label: string;
  onChoose: () => void;
  onPointerEnter?: () => void;
}) {
  if (!href) return null;
  // A mail link opens the mail client; a new tab for it would be left blank.
  const external = !href.startsWith('mailto:');
  return (
    <a
      role="menuitem"
      tabIndex={-1}
      href={href}
      {...(external ? { target: '_blank', rel: 'noopener noreferrer' } : {})}
      className={MENU_ROW}
      onClick={onChoose}
      {...plain}
    >
      <ItemText icon={icon} external={external}>
        {label}
      </ItemText>
    </a>
  );
}

/**
 * How the menu names the signed-in account once its profile has answered: `signedInAs` is its
 * email, else its login name or phone; `label` is the account's one name (`accountDisplayName`).
 */
function accountNames(profile: UserProfile | null, identity: AccountIdentity | undefined) {
  if (!profile) return { label: '', signedInAs: '' };
  const signedInAs = profile.email || identity?.label || '';
  return { label: accountDisplayName(profile, identity?.user_name, signedInAs), signedInAs };
}

const TRIGGER = {
  sidebar:
    'flex min-h-11 w-full items-center gap-2.5 rounded-md px-2 py-1.5 text-left text-[13.5px] font-medium leading-5 text-foreground',
  header:
    'inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11',
} as const;

const AVATAR = 'flex shrink-0 items-center justify-center overflow-hidden rounded-full bg-border';
const AVATAR_SIZE = { sidebar: 'h-6 w-6', header: 'h-7 w-7' } as const;

/** The account's picture, else the first letter of its name. */
function Avatar({
  size,
  profile,
  label,
}: {
  size: string;
  profile: UserProfile | null;
  label: string;
}) {
  const imageDataUrl = profile?.image_data_url ?? undefined;
  const companionDataUrl = profile?.companion_data_url || undefined;
  return (
    <span
      aria-hidden="true"
      className={`${size} ${AVATAR} text-[12px] font-semibold text-foreground/80`}
    >
      {imageDataUrl || companionDataUrl ? (
        <AvatarImage imageDataUrl={imageDataUrl} companionDataUrl={companionDataUrl} />
      ) : (
        (label.charAt(0) || '·').toUpperCase()
      )}
    </span>
  );
}

/** The menu's place before the account's profile is known: the same size, and nobody's. */
export function AccountMenuOutline({ variant }: { variant: 'sidebar' | 'header' }) {
  return (
    <span aria-hidden="true" className={TRIGGER[variant]}>
      <span className={`${AVATAR_SIZE[variant]} ${AVATAR}`} />
      {variant === 'sidebar' ? (
        <>
          <span className="flex-1" />
          <MoreIcon size={14} className="text-muted" />
        </>
      ) : null}
    </span>
  );
}

/**
 * The signed-in account and everything about it: preferences, help, About, signing out, and the way
 * to My settings, Usage and Admin. `sidebar` is the full row at the bottom of the task list;
 * `header` is the avatar alone, for when that list is hidden.
 */
export function AccountMenu({ variant }: { variant: 'sidebar' | 'header' }) {
  const { t, locale, setLocale } = useLocale();
  const { preference, setPreference } = useTheme();
  const { state, logout } = useAuth();
  const { branding } = useSiteConfig();
  const router = useRouter();
  const pathname = usePathname();
  const shownPath = useSectionPath();
  const userId = state.user?.id;
  const { profile } = useUserProfile(userId);

  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const submenuPanel = useRef<HTMLDivElement>(null);
  const submenuParents = useRef<Partial<Record<Submenu, HTMLButtonElement | null>>>({});
  const [open, setOpen] = useState(false);
  const focusFirstOnOpen = useRef(false);
  const [submenu, setSubmenu] = useState<Submenu | null>(null);
  // Opening the submenu moves focus into it from the keyboard, not when the pointer merely passes
  // over its parent.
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
  const docsLabel =
    branding.orgName || branding.appName
      ? t('nav.docsNamed', { name: branding.orgName || branding.appName })
      : t('nav.docs');
  const hasHelp = Boolean(branding.docsUrl || branding.contactUrl);

  const dismiss = useCallback(() => {
    setOpen(false);
    setSubmenu(null);
    setMenuPosition(null);
    setSubmenuPosition(null);
  }, []);
  const close = (returnFocus = true) => {
    dismiss();
    if (returnFocus) trigger.current?.focus();
  };

  // Placed after the panel has rendered, because its height depends on which links this deployment
  // has: above the trigger when that sits low on the screen, below it otherwise.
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
    // The panel grows from the trigger's centre (`ui-pop`).
    const originX = Math.max(0, Math.min(anchor.left + anchor.width / 2 - left, width));
    // Whole pixels, so the panel's hairlines are sharp.
    setMenuPosition({
      left: Math.round(left),
      top: Math.round(top),
      transformOrigin: `${originX}px ${above ? '100%' : '0'}`,
    });
    // Pointer opening gives the panel keyboard control without highlighting a row the pointer has
    // never visited.
    if (focusFirstOnOpen.current) {
      menu.current.querySelector<HTMLElement>('[role="menuitem"]')?.focus();
    } else {
      menu.current.focus({ preventScroll: true });
    }
  }, [open]);

  // Beside its parent item: to the right when it fits, else to the left, else over the menu.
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
    setSubmenuPosition({
      left: Math.round(left),
      top: Math.round(top),
      transformOrigin: `${originX}px ${originY}px`,
    });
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

  // Resizing and scrolling would leave a fixed panel floating away from its row.
  useEffect(() => {
    if (!open) return;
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
  }, [open, dismiss]);

  const openSubmenu = (key: Submenu, withFocus: boolean) => {
    if (key === submenu) {
      // The pointer opened it on its way to this click. Nothing re-renders, so focus it now rather
      // than leave the request pending for the next submenu.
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

  // About belongs to the agents layout, so it outlasts this menu when the task list folds.
  const openAbout = () => {
    close(false);
    showAbout();
  };

  const handleLogout = async () => {
    close(false);
    preloadLandingPage();
    try {
      await logout();
    } catch {
      // The session cookie is still set, so this browser is still signed in.
      toast.error(t('nav.logOutFailed'));
      return;
    }
    router.replace('/');
  };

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
      className={`${MENU_ROW} ${submenu === key ? 'bg-surface-hover' : ''}`}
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
      <ForwardIcon size={14} className="text-muted" />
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
        className={`ui-focus-ring ${TRIGGER[variant]} transition-colors hover:bg-surface-hover ${variant === 'sidebar' && open ? 'bg-surface-hover' : ''}`}
      >
        <Avatar size={AVATAR_SIZE[variant]} profile={profile} label={label} />
        {variant === 'sidebar' ? (
          <>
            <span className="min-w-0 flex-1 truncate">{label}</span>
            <MoreIcon size={14} className="text-muted" />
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
              <PageItem
                href={SETTINGS_PATHS.profile}
                icon={GearIcon}
                label={t('settings.title')}
                current={isSettingsPath(shownPath) ? 'page' : undefined}
                onChoose={() => close(false)}
                {...plain}
              />
              <UsageItem pathname={shownPath} onChoose={() => close(false)} {...plain} />
              <AdminItem pathname={shownPath} onChoose={() => close(false)} {...plain} />
              <div role="separator" className={MENU_DIVIDER} />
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
              <DeploymentLink
                href={branding.statusUrl}
                icon={PulseIcon}
                label={t('nav.status')}
                onChoose={() => close(false)}
                onPointerEnter={plain.onPointerEnter}
              />
              <button
                type="button"
                role="menuitem"
                className={MENU_ROW}
                onClick={openAbout}
                {...plain}
              >
                <ItemText icon={InfoIcon}>{t('about.menuItem')}</ItemText>
              </button>
              <div role="separator" className={MENU_DIVIDER} />
              <a
                role="menuitem"
                href={accountSignInUrl(pathname)}
                className={MENU_ROW}
                onClick={() => close(false)}
                {...plain}
              >
                <ItemText icon={RefreshIcon}>{t('nav.switchAccount')}</ItemText>
              </a>
              <button
                type="button"
                role="menuitem"
                className={MENU_ROW}
                onClick={() => void handleLogout()}
                {...plain}
              >
                <ItemText icon={LogOutIcon}>{t('nav.logOut')}</ItemText>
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
                  THEME_PREFERENCES.map((option) => (
                    <button
                      key={option}
                      type="button"
                      role="menuitemradio"
                      aria-checked={preference === option}
                      tabIndex={-1}
                      className={preference === option ? MENU_ROW_SELECTED : MENU_ROW}
                      onClick={() => setPreference(option)}
                    >
                      <ItemText icon={THEME_ICONS[option]}>{t(THEME_LABEL_KEYS[option])}</ItemText>
                      {preference === option ? <CheckIcon className="text-accent" /> : null}
                    </button>
                  ))}
                {submenu === 'language' &&
                  LOCALES.map((option) => (
                    <button
                      key={option}
                      type="button"
                      role="menuitemradio"
                      aria-checked={locale === option}
                      tabIndex={-1}
                      lang={option}
                      className={locale === option ? MENU_ROW_SELECTED : MENU_ROW}
                      onClick={() => setLocale(option)}
                    >
                      <span className="min-w-0 flex-1 truncate">{LOCALE_LABELS[option]}</span>
                      {locale === option ? <CheckIcon className="text-accent" /> : null}
                    </button>
                  ))}
                {submenu === 'help' ? (
                  <>
                    <DeploymentLink
                      href={branding.docsUrl}
                      icon={BookIcon}
                      label={docsLabel}
                      onChoose={() => close(false)}
                    />
                    <DeploymentLink
                      href={branding.contactUrl}
                      icon={MailIcon}
                      label={t('nav.contact')}
                      onChoose={() => close(false)}
                    />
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
