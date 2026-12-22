'use client';

import Link from 'next/link';
import type { MutableRefObject, ReactNode } from 'react';

import { applicationCategoryTab } from './settingsOrganization';
import type { SettingsTab } from './settingsSections';

const LINK_CLASS =
  'ui-focus-ring rounded font-medium text-accent underline underline-offset-2 hover:text-accent-hover';

/** Arrow keys move through every tab in the order shown, and wrap. */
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
 * The admin settings sections, one list: beside the content on wide screens,
 * wrapped rows above it on narrow ones. Each tab selects one panel.
 */
export function SettingsSectionNav({
  tabs,
  selected,
  onSelect,
  tabButtons,
  focusedTab,
}: {
  tabs: SettingsTab[];
  selected: string;
  onSelect: (tab: string) => void;
  /** Every tab's button, in the order shown, for moving focus with the keyboard. */
  tabButtons: MutableRefObject<(HTMLButtonElement | null)[]>;
  /** The tab that has focus, if one does. */
  focusedTab: MutableRefObject<HTMLButtonElement | null>;
}) {
  return (
    // The navigation names the list; naming the tablist too would be read twice.
    <nav aria-label="Settings sections" className="mt-6">
      <div role="tablist" className="flex flex-wrap gap-1 lg:flex-col">
        {tabs.map(({ id, label, lang }, index) => {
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
                  : 'border-border text-secondary hover:bg-surface-hover hover:text-foreground'
              }`}
            >
              {label}
            </button>
          );
        })}
      </div>
    </nav>
  );
}

const SERVERS_LINK = (
  <Link href="/admin/hosts" className={LINK_CLASS}>
    Servers
  </Link>
);

/** What each English section configures, said once under its title. */
const DESCRIPTIONS = new Map<string, ReactNode>([
  [
    applicationCategoryTab('General'),
    'This deployment’s name, the addresses it is reached at, and the links in its menus.',
  ],
  [
    applicationCategoryTab('Accounts'),
    'Who may sign up and how people sign in, and how account email and text messages are sent.',
  ],
  [applicationCategoryTab('Content'), 'Limits on uploads and skills.'],
  [
    applicationCategoryTab('Integrations'),
    'GitHub and GitLab for repositories, the MCP catalog, and web search for agents.',
  ],
  [
    'compute',
    <>
      Everything servers need, set up once: server setup, the cloud accounts and SSH keys they use,
      CloudLab&apos;s and Chameleon&apos;s defaults, and auto-scaling. Then add each server under{' '}
      {SERVERS_LINK}.
    </>,
  ],
  [
    'sandbox',
    <>
      Defaults for every new sandbox, how sandboxes are isolated, and where they are archived. To
      override a value on one server, open it under {SERVERS_LINK}.
    </>,
  ],
  [
    'versions',
    'The version of each agent that new sandboxes start. Existing sessions and their forks keep their version.',
  ],
  [
    applicationCategoryTab('Operations'),
    'Logging, alerts, database tools, the deployment’s signing and encryption keys, and tuning.',
  ],
  [
    'admin-tokens',
    <>
      Named tokens for automation that calls the admin API. Each belongs to an administrator, is
      limited to a scope and expires, and the Audit log names it with its owner. The
      deployment&apos;s <code>ADMIN_TOKEN</code> stays the recovery access: it belongs to no person,
      and each use of it is recorded and alerted.
    </>,
  ],
]);

/**
 * The selected section's title and what it configures, said once for the whole
 * section: the tab's own description, for a section in another language, or the
 * English one. `action` sits beside the title.
 */
export function SettingsSectionHeader({ tab, action }: { tab: SettingsTab; action?: ReactNode }) {
  const description = tab.description ?? DESCRIPTIONS.get(tab.id);
  return (
    <div className="mt-6 flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between sm:gap-6">
      <div lang={tab.lang} className="min-w-0">
        <h2 className="text-lg font-semibold tracking-tight text-foreground">{tab.label}</h2>
        {description && (
          <p className="mt-1 max-w-3xl text-sm leading-6 text-secondary">{description}</p>
        )}
      </div>
      {action}
    </div>
  );
}
