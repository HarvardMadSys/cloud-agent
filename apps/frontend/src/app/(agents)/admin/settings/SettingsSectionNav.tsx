'use client';

import Link from 'next/link';
import type { MutableRefObject, ReactNode, RefObject } from 'react';

import { SectionList } from '@/components/ui/SectionList';

import { SECTION_HEADING } from '@/components/ui/Section';

import { applicationCategoryTab } from './settingsOrganization';
import type { SettingsTab } from './settingsSections';

const LINK_CLASS =
  'ui-focus-ring rounded font-medium text-accent underline underline-offset-2 hover:text-accent-hover';

export function SettingsSectionNav({
  tabs,
  selected,
  onSelect,
  nav,
  focusedTab,
}: {
  tabs: SettingsTab[];
  selected: string;
  onSelect: (tab: string) => void;
  nav: RefObject<HTMLElement>;
  /** The tab with focus, which can go when the settings are read again. */
  focusedTab: MutableRefObject<HTMLElement | null>;
}) {
  return (
    // The navigation names the list; naming the tablist too would be read twice.
    <nav
      ref={nav}
      aria-label="Settings sections"
      onFocus={(event) => {
        focusedTab.current = event.target;
      }}
      onBlur={() => {
        focusedTab.current = null;
      }}
    >
      <SectionList
        kind="tab"
        idPrefix="admin-settings"
        items={tabs.map(({ id, label, lang }) => ({ value: id, label, lang }))}
        current={selected}
        onChange={onSelect}
      />
    </nav>
  );
}

const SERVERS_LINK = (
  <Link href="/admin/hosts" className={LINK_CLASS}>
    Servers
  </Link>
);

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
      CloudLab’s and Chameleon’s defaults, and auto-scaling. Then add each server under{' '}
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
      limited to a scope and expires, and the Audit log names it with its owner. The deployment’s{' '}
      <code>ADMIN_TOKEN</code> stays the recovery access: it belongs to no person, and each use of
      it is recorded and alerted.
    </>,
  ],
]);

/** The tab's own description is for a section in another language. */
export function SettingsSectionHeader({ tab, action }: { tab: SettingsTab; action?: ReactNode }) {
  const description = tab.description ?? DESCRIPTIONS.get(tab.id);
  return (
    <div className="mb-6 flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between sm:gap-6">
      <div lang={tab.lang} className="min-w-0">
        <h2 className={SECTION_HEADING}>{tab.label}</h2>
        {description && <p className="mt-0.5 text-sm leading-6 text-secondary">{description}</p>}
      </div>
      {action}
    </div>
  );
}
