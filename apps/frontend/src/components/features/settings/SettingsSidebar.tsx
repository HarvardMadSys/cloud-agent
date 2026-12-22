'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useT } from '@/components/providers';
import { AccountMenu } from '@/components/features/agents/sidebar/AccountMenu';
import { PaneResizer } from '@/components/features/agents/PaneResizer';
import {
  SidebarBrand,
  SIDEBAR_SECTION_LABEL,
} from '@/components/features/agents/sidebar/SidebarBrand';
import type { ResizablePane } from '@/components/features/agents/useResizablePane';
import { SETTINGS_PATHS } from './navigation';

// Two groups: what is about the owner, and what the agent connects to.
const GROUPS = [
  {
    label: 'settings.navigation',
    items: [
      { href: SETTINGS_PATHS.profile, label: 'settings.general' },
      { href: SETTINGS_PATHS.account, label: 'security.title' },
      { href: SETTINGS_PATHS.models, label: 'settings.models.title' },
      { href: SETTINGS_PATHS.memory, label: 'settings.memory.title' },
      { href: SETTINGS_PATHS.shortcuts, label: 'settings.shortcuts.title' },
      { href: SETTINGS_PATHS.usage, label: 'settings.usage.title' },
    ],
  },
  {
    label: 'settings.connections',
    items: [
      { href: SETTINGS_PATHS.plugins, label: 'settings.plugins' },
      { href: SETTINGS_PATHS.integrations, label: 'settings.integrations' },
      { href: SETTINGS_PATHS.ssh, label: 'settings.ssh' },
      { href: SETTINGS_PATHS.environments, label: 'settings.environments' },
      { href: SETTINGS_PATHS.teams, label: 'teams.title' },
    ],
  },
] as const;

export function SettingsSidebar({
  collapsed,
  headerAction,
  pane,
  backHref,
}: {
  collapsed: boolean;
  headerAction?: React.ReactNode;
  pane: ResizablePane;
  backHref: string;
}) {
  const t = useT();
  const pathname = usePathname();
  if (collapsed) return null;
  const itemClass = (current: boolean) =>
    `ui-focus-ring flex min-h-9 items-center gap-2.5 rounded-md px-2 py-1 text-[13.5px] leading-5 transition-colors [@media(pointer:coarse)]:min-h-11 ${current ? 'relative before:absolute before:inset-y-2 before:left-0 before:w-0.5 before:rounded-full before:bg-accent bg-surface-raised font-medium text-foreground shadow-xs ring-1 ring-inset ring-border' : 'text-secondary hover:bg-surface-hover hover:text-foreground'}`;
  return (
    <>
      <aside
        id="agents-sidebar"
        aria-label={t('settings.navigation')}
        style={{ width: pane.width }}
        className="flex min-h-0 shrink-0 flex-col bg-surface-muted"
      >
        {/* The task list's own top row, so the app's name and the toggle stay
            in the same place when Settings replaces the list. A phone's header
            holds them instead. */}
        <SidebarBrand action={headerAction} />
        <div className={`px-2 pb-px ${headerAction ? '' : 'pt-2'}`}>
          <Link
            href={backHref}
            className="ui-focus-ring flex min-h-9 items-center gap-2.5 rounded-md px-2 text-[13.5px] leading-5 text-secondary transition-colors hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:min-h-11"
          >
            <svg
              aria-hidden="true"
              className="h-[15px] w-[15px] shrink-0"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth={2.1}
            >
              <path d="m14 6-6 6 6 6" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            <span className="truncate">{t('settings.backToChats')}</span>
          </Link>
        </div>
        <nav aria-label={t('settings.navigation')} className="min-h-0 flex-1 overflow-y-auto px-2">
          {GROUPS.map((group) => (
            <div key={group.label} className="mt-5">
              <p className={`${SIDEBAR_SECTION_LABEL} flex min-h-8 items-center px-2`}>
                {t(group.label)}
              </p>
              <div className="space-y-px">
                {group.items.map(({ href, label }) => (
                  <Link
                    key={href}
                    href={href}
                    aria-current={pathname === href ? 'page' : undefined}
                    className={itemClass(pathname === href)}
                  >
                    {t(label)}
                  </Link>
                ))}
              </div>
            </div>
          ))}
        </nav>
        {/* A guide rather than a setting: outside the list, under it. */}
        <div className="shrink-0 px-2 pb-2">
          <Link
            href={SETTINGS_PATHS.help}
            aria-current={pathname === SETTINGS_PATHS.help ? 'page' : undefined}
            className={itemClass(pathname === SETTINGS_PATHS.help)}
          >
            {t('gettingStarted.title')}
          </Link>
        </div>
        <div className="shrink-0 px-2 pb-2">
          <div aria-hidden="true" className="mx-2 mb-2 h-px bg-border" />
          <AccountMenu variant="sidebar" />
        </div>
      </aside>
      <PaneResizer pane={pane} label={t('settings.resizeNavigation')} controls="agents-sidebar" />
    </>
  );
}
