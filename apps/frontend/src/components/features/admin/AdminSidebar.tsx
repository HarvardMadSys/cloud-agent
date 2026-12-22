'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useT } from '@/components/providers';
import { AccountMenu } from '@/components/features/agents/sidebar/AccountMenu';
import { PaneResizer } from '@/components/features/agents/PaneResizer';
import { SidebarBrand } from '@/components/features/agents/sidebar/SidebarBrand';
import type { ResizablePane } from '@/components/features/agents/useResizablePane';
import { AdminSectionLinks } from './AdminSectionLinks';
import { adminSectionAt } from './adminSections';

/**
 * The admin sections, in place of the task list on every admin page. The
 * section the address belongs to is marked; an admin address that matches no
 * page marks none. The console's own names are English, so the list says so.
 */
export function AdminSidebar({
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
  const pathname = usePathname() ?? '';
  if (collapsed) return null;
  return (
    <>
      <aside
        id="agents-sidebar"
        style={{ width: pane.width }}
        className="flex min-h-0 shrink-0 flex-col bg-surface-muted"
      >
        {/* The task list's own top row, so the app's name and the toggle stay
            in the same place when the sections replace the list. A phone's
            header holds them instead. */}
        <SidebarBrand action={headerAction} />
        <div className={`px-2 pb-3 ${headerAction ? '' : 'pt-2'}`}>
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
        <AdminSectionLinks
          current={adminSectionAt(pathname)?.key ?? null}
          layout="list"
          className="min-h-0 flex-1 overflow-y-auto px-2 pb-3"
        />
        <div className="shrink-0 border-t border-border/70 px-2 py-2">
          <AccountMenu variant="sidebar" />
        </div>
      </aside>
      <PaneResizer pane={pane} label={t('nav.resizeAdminSections')} controls="agents-sidebar" />
    </>
  );
}
