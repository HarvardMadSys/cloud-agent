'use client';

import Link from 'next/link';
import { Fragment, useEffect, useId, useRef, type ComponentProps } from 'react';
import { useDocumentTitle } from '@/components/DocumentTitle';
import { AdminQueueNotice } from './AdminQueueNotice';
import { AdminSetupNotice } from './AdminSetupNotice';

/** One admin section: what marks it current, its name in the strip, and its address. */
interface AdminSection {
  key: string;
  label: string;
  href: string;
}

/**
 * The admin sections in the order the strip lists them, in groups: the
 * Overview, then what an administrator governs (accounts, usage and the audit
 * log), the servers the work runs on, the diagnostics, then Settings. A named
 * group shows its name above its sections; the others show their sections
 * alone.
 */
const GROUPS: { name?: string; sections: AdminSection[] }[] = [
  {
    sections: [
      { key: 'overview', label: 'Overview', href: '/admin' },
      { key: 'users', label: 'Users', href: '/admin/users' },
      { key: 'usage', label: 'Usage', href: '/admin/usage' },
      { key: 'audit', label: 'Audit log', href: '/admin/audit' },
    ],
  },
  {
    name: 'Infrastructure',
    sections: [
      // The address predates the name; `/admin/servers` redirects here.
      { key: 'servers', label: 'Servers', href: '/admin/hosts' },
      { key: 'sandboxes', label: 'Sandboxes', href: '/admin/sandboxes' },
    ],
  },
  {
    name: 'Diagnostics',
    sections: [
      { key: 'activity', label: 'Activity', href: '/admin/activity' },
      { key: 'measurements', label: 'Measurements', href: '/admin/measurements' },
      { key: 'database', label: 'Database', href: '/admin/database' },
    ],
  },
  { sections: [{ key: 'settings', label: 'Settings', href: '/admin/settings' }] },
];

/**
 * The strip of admin sections, with the section a page belongs to marked.
 * `notFound` marks none: it is an admin address that matches no page.
 * `setupNotice` shows the notice of missing settings above the strip; Settings
 * lists them itself, and a page shown before admin access is confirmed cannot
 * read them. `queueNotice` shows the notice of turns that are not starting,
 * which reads the queue: such a page cannot read that either.
 */
export function AdminNavigation({
  current,
  setupNotice = current !== 'settings',
  queueNotice = true,
}: {
  current:
    | 'overview'
    | 'users'
    | 'servers'
    | 'sandboxes'
    | 'runs'
    | 'activity'
    | 'usage'
    | 'measurements'
    | 'settings'
    | 'database'
    | 'audit'
    | 'notFound';
  setupNotice?: boolean;
  queueNotice?: boolean;
}) {
  const section = current === 'runs' ? 'activity' : current;
  // Every admin page shows this strip once, so the tab names the section it marks.
  useDocumentTitle({ key: `pageTitle.admin.${section}` });
  const groupId = useId();
  const selected = useRef<HTMLAnchorElement>(null);
  const navigation = useRef<HTMLElement>(null);
  useEffect(() => {
    const reveal = () => {
      const element = navigation.current;
      const link = selected.current;
      if (!element || !link) return;
      const strip = element.getBoundingClientRect();
      const inset = 8;
      // The section's whole group, its name too, where the strip has room for it.
      const group = link.closest<HTMLElement>('[role="group"]');
      const fits = group && group.offsetWidth <= strip.width - 2 * inset;
      const item = (fits ? group : link).getBoundingClientRect();
      // Move only this strip so a resize never resets the workspace's vertical
      // scroll position while an administrator is reading further down a page.
      if (item.left < strip.left + inset) {
        element.scrollLeft = Math.max(0, element.scrollLeft + item.left - strip.left - inset);
      } else if (item.right > strip.right - inset) {
        element.scrollLeft += item.right - strip.right + inset;
      }
    };
    reveal();
    const element = navigation.current;
    if (!element || typeof ResizeObserver === 'undefined') return;
    let width = element.clientWidth;
    // Keep the active section in view when the workspace narrows. Reading the
    // width explicitly avoids repositioning the strip after a user scrolls it.
    const observer = new ResizeObserver(() => {
      if (element.clientWidth === width) return;
      width = element.clientWidth;
      reveal();
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [section]);
  return (
    <>
      {queueNotice && <AdminQueueNotice />}
      {setupNotice && <AdminSetupNotice />}
      <nav
        ref={navigation}
        lang="en"
        aria-label="Admin sections"
        className="mt-3 flex items-end overflow-x-auto overflow-y-hidden border-b border-border"
      >
        {GROUPS.map((group, index) => {
          const nameId = `${groupId}-${index}`;
          return (
            <Fragment key={group.sections[0].key}>
              {/* A rule between groups, beside the sections rather than their names.
                  The spacing is tight so that every section fits beside the task
                  list at 1,100px. */}
              {index > 0 && (
                <span aria-hidden className="mx-0.5 mb-2 h-4 w-px shrink-0 bg-border" />
              )}
              <div
                role={group.name ? 'group' : undefined}
                aria-labelledby={group.name ? nameId : undefined}
                className="flex shrink-0 flex-col"
              >
                {group.name && (
                  <span
                    id={nameId}
                    className="px-2 text-[12px] font-medium uppercase tracking-wide text-muted"
                  >
                    {group.name}
                  </span>
                )}
                <div className="flex">
                  {group.sections.map((item) => {
                    const active = section === item.key;
                    return (
                      <Link
                        key={item.key}
                        href={item.href}
                        ref={active ? selected : undefined}
                        aria-current={active ? 'page' : undefined}
                        className={`ui-focus-ring -mb-px inline-flex min-h-8 shrink-0 items-center border-b-2 px-2 py-1.5 text-[13px] font-medium transition-colors focus-visible:-outline-offset-2 [@media(pointer:coarse)]:min-h-11 ${
                          active
                            ? 'border-accent text-foreground'
                            : 'border-transparent text-muted hover:text-foreground'
                        }`}
                      >
                        {item.label}
                      </Link>
                    );
                  })}
                </div>
              </div>
            </Fragment>
          );
        })}
      </nav>
    </>
  );
}

/** Addresses whose pages mark another section: a session and a turn are Activity's. */
const PAGE_SECTIONS: Record<string, string> = {
  conversations: 'activity',
  sessions: 'activity',
  runs: 'activity',
};

type SectionKey = ComponentProps<typeof AdminNavigation>['current'];

/**
 * The section that marks the admin page at `pathname`, with its name, or null
 * at an address that matches no section. For a page shown in place of the one
 * asked for, such as the notice that the service cannot be reached.
 */
export function adminSectionAt(pathname: string): { key: SectionKey; label: string } | null {
  const segment = pathname.split('/')[2] ?? '';
  const key = PAGE_SECTIONS[segment] ?? segment;
  // The Overview is /admin itself and marks no page below it, so it is found
  // only there: `/admin/overview` and an unknown address find none.
  const section = GROUPS.flatMap((group) => group.sections).find((item) =>
    item.href === '/admin'
      ? pathname === '/admin'
      : item.key === key || item.href === `/admin/${segment}`,
  );
  // Every section's key is one `current` accepts.
  return section ? { key: section.key as SectionKey, label: section.label } : null;
}
