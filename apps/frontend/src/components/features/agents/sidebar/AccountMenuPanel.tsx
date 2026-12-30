'use client';

import { usePathname, useRouter } from 'next/navigation';
import {
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type RefObject,
} from 'react';
import toast from 'react-hot-toast';
import { AboutDialog } from '@/components/AboutDialog';
import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { useLocale } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { useTheme } from '@/components/providers/ThemeProvider';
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
  MonitorIcon,
  MoonIcon,
  PulseIcon,
  ShieldIcon,
  SunIcon,
} from '@/components/features/settings/icons';
import { isSettingsPath, SETTINGS_PATHS, USAGE_PATH } from '@/lib/appPaths';
import { usePreloadedUsage } from '@/components/features/usage/usePreloadedUsage';
import {
  MENU_ACTIONS,
  MENU_DIVIDER,
  MENU_ROW,
  MENU_ROW_SELECTED,
} from '@/components/ui/menuStyles';
import { moveFocusAmong } from '@/components/ui/listKeys';
import { menuRows } from '@/components/ui/usePopupMenu';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import { CheckIcon, ForwardIcon, RefreshIcon } from '@/components/ui/icons';
import { accountSignInUrl } from '@/lib/auth/signin';
import { LOCALES, LOCALE_LABELS } from '@/lib/i18n/locales';
import { THEME_PREFERENCES, type ThemePreference } from '@/lib/theme';
import { ExitGhost } from '@/lib/exitGhost';
import { raise } from '@/lib/topLayer';
import { safeInset } from '@/lib/windowEdges';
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
      label={t('usage.title')}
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

/** Focus begins on a submenu's chosen row, else on its first. */
function focusInto(panel: HTMLElement | null) {
  const chosen = panel?.querySelector<HTMLElement>('[aria-checked="true"]');
  (chosen ?? menuRows(panel)[0])?.focus();
}

/** What the account menu opens, from its first row to its submenus. */
export function AccountMenuPanel({
  menuRef: menu,
  submenuRef,
  style,
  onKeyDown,
  signedInAs,
  close,
  showAbout,
  preloadLandingPage,
}: {
  menuRef: RefObject<HTMLDivElement>;
  submenuRef: RefObject<HTMLDivElement>;
  style: CSSProperties;
  onKeyDown: (event: KeyboardEvent<HTMLElement>) => void;
  /** The account's email, else its login name or phone. */
  signedInAs: string;
  close: (returnFocus?: boolean) => void;
  showAbout: (dialog: typeof AboutDialog) => void;
  /** Downloads the page that signing out ends on. */
  preloadLandingPage: () => void;
}) {
  const { t, locale, setLocale } = useLocale();
  const { preference, setPreference } = useTheme();
  const { logout } = useAuth();
  const { branding } = useSiteConfig();
  const router = useRouter();
  const pathname = usePathname();
  const shownPath = useSectionPath();
  /** The row the open submenu belongs to. */
  const submenuParent = useRef<HTMLButtonElement | null>(null);
  const [submenu, setSubmenu] = useState<Submenu | null>(null);
  // Opening the submenu moves focus into it from the keyboard, not when the pointer merely passes
  // over its parent.
  const focusSubmenu = useRef(false);
  const [submenuPosition, setSubmenuPosition] = useState<{
    left: number;
    top: number;
    transformOrigin: string;
  } | null>(null);
  const docsLabel =
    branding.orgName || branding.appName
      ? t('nav.docsNamed', { name: branding.orgName || branding.appName })
      : t('nav.docs');
  const hasHelp = Boolean(branding.docsUrl || branding.contactUrl);

  const closeSubmenu = () => {
    setSubmenu(null);
    setSubmenuPosition(null);
  };
  useTopLayerEscape(submenu !== null, closeSubmenu, submenuParent);

  useLayoutEffect(
    () => (submenu && submenuRef.current ? raise(submenuRef.current) : undefined),
    [submenu, submenuRef],
  );

  // Beside its parent item: to the right when it fits, else to the left, else over the menu. Placed
  // again with the menu, and with a window whose edge moved while the menu stayed where it was.
  useLayoutEffect(() => {
    if (!submenu) return;
    const place = () => {
      const item = submenuParent.current?.getBoundingClientRect();
      const panel = menu.current?.getBoundingClientRect();
      if (!item || !panel || !submenuRef.current) return;
      const { offsetHeight: height, offsetWidth: width } = submenuRef.current;
      let left = panel.right + 4;
      if (left + width > window.innerWidth - EDGE) left = panel.left - width - 4;
      if (left < EDGE) left = Math.max(EDGE, window.innerWidth - width - EDGE);
      const end = window.innerHeight - safeInset('bottom') - EDGE;
      const top = Math.max(EDGE, Math.min(item.top - 6, end - height));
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
    };
    place();
    if (focusSubmenu.current) {
      focusSubmenu.current = false;
      focusInto(submenuRef.current);
    }
    window.addEventListener('resize', place);
    return () => window.removeEventListener('resize', place);
  }, [submenu, menu, submenuRef, style]);

  /** Closes the submenu for the pointer, which has gone to another row. */
  const leaveSubmenu = () => {
    if (submenuRef.current?.contains(document.activeElement)) menu.current?.focus();
    closeSubmenu();
  };

  const openSubmenu = (key: Submenu, parent: HTMLButtonElement, withFocus: boolean) => {
    if (key === submenu) {
      // The pointer opened it on its way to this click. Nothing re-renders, so focus it now rather
      // than leave the request pending for the next submenu.
      if (withFocus) focusInto(submenuRef.current);
      return;
    }
    leaveSubmenu();
    submenuParent.current = parent;
    focusSubmenu.current = withFocus;
    setSubmenu(key);
  };

  // About belongs to the agents layout, so it outlasts this menu when the task list folds.
  const openAbout = () => {
    close(false);
    showAbout(AboutDialog);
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
      type="button"
      role="menuitem"
      tabIndex={-1}
      aria-haspopup="menu"
      aria-expanded={submenu === key}
      className={`${MENU_ROW} ${submenu === key ? 'bg-surface-hover' : ''}`}
      onPointerEnter={(event) => openSubmenu(key, event.currentTarget, false)}
      onClick={(event) => openSubmenu(key, event.currentTarget, true)}
      onKeyDown={(event) => {
        if (event.key !== 'ArrowRight') return;
        event.preventDefault();
        // The menu's own keys close the submenu.
        event.stopPropagation();
        openSubmenu(key, event.currentTarget, true);
      }}
    >
      <span className="text-muted">{icon}</span>
      <span className="min-w-0 flex-1 truncate">{text}</span>
      <ForwardIcon size={14} className="text-muted" />
    </button>
  );

  // Hovering an ordinary item closes an open submenu, as in a native menu.
  const plain = { tabIndex: -1, onPointerEnter: leaveSubmenu } as const;

  return (
    <>
      <div
        ref={menu}
        role="menu"
        tabIndex={-1}
        aria-label={t('nav.account')}
        style={style}
        className={`${PANEL} ui-pop outline-none`}
        // A row that scrolls away leaves its submenu behind.
        onScroll={leaveSubmenu}
        onKeyDown={(event) => {
          onKeyDown(event);
          if (event.defaultPrevented) closeSubmenu();
        }}
      >
        {signedInAs ? (
          <div className="truncate px-2.5 pb-1.5 pt-1 text-xs text-secondary">{signedInAs}</div>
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
        <button type="button" role="menuitem" className={MENU_ROW} onClick={openAbout} {...plain}>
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
      </div>
      {submenu ? (
        <div
          // Each submenu is its own panel: one closes as the next opens.
          key={submenu}
          ref={submenuRef}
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
            if (event.key === 'ArrowLeft') {
              event.preventDefault();
              closeSubmenu();
              submenuParent.current?.focus();
            } else if (event.key === 'Tab') {
              close();
            } else {
              moveFocusAmong(event, menuRows(submenuRef.current), { wrap: true });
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
    </>
  );
}
