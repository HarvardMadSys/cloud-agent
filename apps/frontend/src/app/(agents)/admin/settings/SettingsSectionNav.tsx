'use client';

import Link from 'next/link';
import type { MutableRefObject } from 'react';

import { SANDBOX_SERVERS_GROUP, type SettingsTabGroup } from './settingsGroups';

const LINK_CLASS =
  'ui-focus-ring rounded font-medium text-accent underline underline-offset-2 hover:text-accent-hover';

/** Arrow keys move through every tab in the order shown, across groups, and wrap. */
function keyTarget(key: string, index: number, count: number): number | undefined {
  const next = (index + 1) % count;
  const previous = (index - 1 + count) % count;
  const targets: Partial<Record<string, number>> = {
    ArrowRight: next,
    ArrowDown: next,
    ArrowLeft: previous,
    ArrowUp: previous,
    Home: 0,
    End: count - 1,
  };
  return targets[key];
}

/**
 * The admin settings sections, in labelled groups: a sidebar on wide screens,
 * wrapped rows above the content on narrow ones. Each group is a tablist of
 * its own; together they select one panel.
 */
export function SettingsSectionNav({
  groups,
  selected,
  onSelect,
  tabButtons,
  focusedTab,
}: {
  groups: SettingsTabGroup[];
  selected: string;
  onSelect: (tab: string) => void;
  /** Every tab's button, in the order shown, for moving focus with the keyboard. */
  tabButtons: MutableRefObject<(HTMLButtonElement | null)[]>;
  /** The tab that has focus, if one does. */
  focusedTab: MutableRefObject<HTMLButtonElement | null>;
}) {
  const tabs = groups.flatMap((group) => group.tabs);
  return (
    <nav
      aria-label="Settings sections"
      className="mt-6 flex flex-col gap-4 lg:sticky lg:top-6 lg:gap-5"
    >
      {groups.map((group) => (
        <div key={group.id} className="min-w-0">
          <p
            id={`admin-settings-group-${group.id}`}
            className="px-1 text-xs font-semibold uppercase tracking-wide text-muted"
          >
            {group.label}
          </p>
          <div
            role="tablist"
            aria-labelledby={`admin-settings-group-${group.id}`}
            className="mt-1.5 flex flex-wrap gap-1 lg:flex-col"
          >
            {group.tabs.map(({ id, label, lang }) => {
              const index = tabs.findIndex((tab) => tab.id === id);
              const active = selected === id;
              return (
                <button
                  key={id}
                  ref={(element) => {
                    tabButtons.current[index] = element;
                  }}
                  type="button"
                  role="tab"
                  lang={lang}
                  id={`admin-settings-tab-${id}`}
                  aria-controls={`admin-settings-panel-${id}`}
                  aria-selected={active}
                  tabIndex={active ? 0 : -1}
                  onFocus={(event) => {
                    focusedTab.current = event.currentTarget;
                  }}
                  onBlur={() => {
                    focusedTab.current = null;
                  }}
                  onClick={() => onSelect(id)}
                  onKeyDown={(event) => {
                    const target = keyTarget(event.key, index, tabs.length);
                    if (target === undefined) return;
                    event.preventDefault();
                    onSelect(tabs[target].id);
                    tabButtons.current[target]?.focus();
                  }}
                  className={`min-h-11 shrink-0 rounded-lg border px-3 py-2 text-left text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-crimson dark:focus-visible:ring-crimson-light lg:min-h-9 lg:border-transparent ${
                    active
                      ? 'border-accent bg-surface text-foreground shadow-subtle'
                      : 'border-border text-muted hover:bg-surface-hover hover:text-foreground'
                  }`}
                >
                  {label}
                </button>
              );
            })}
          </div>
          {group.id === SANDBOX_SERVERS_GROUP && (
            <ul className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 px-1 text-sm lg:flex-col lg:px-3">
              <li>
                <Link href="/admin/hosts" className={LINK_CLASS}>
                  Servers →
                </Link>
              </li>
              <li>
                <Link href="/admin/sandboxes" className={LINK_CLASS}>
                  Sandboxes →
                </Link>
              </li>
            </ul>
          )}
        </div>
      ))}
    </nav>
  );
}

/**
 * Says where the rest of sandbox server management lives, on the tabs whose
 * settings apply to every server.
 */
export function SandboxServersGuide({ visible }: { visible: boolean }) {
  if (!visible) return null;
  return (
    <p className="mt-6 rounded-xl border border-border bg-surface-muted px-4 py-3 text-sm leading-6 text-muted">
      Settings in this group apply to every sandbox server. Open{' '}
      <Link href="/admin/hosts" className={LINK_CLASS}>
        Servers
      </Link>{' '}
      to add or remove a server, check its capacity, choose where new sandboxes start, or override a
      setting on one server. Open{' '}
      <Link href="/admin/sandboxes" className={LINK_CLASS}>
        Sandboxes
      </Link>{' '}
      to inspect the sandboxes servers keep.
    </p>
  );
}
