'use client';

import type { MutableRefObject, ReactNode, RefObject } from 'react';

import { SectionList } from '@/components/ui/SectionList';

import { SECTION_HEADING } from '@/components/ui/Section';

import { HeadingAbout } from '../console';
import { LearnMore } from './SettingHelp';
import type { SettingsTab } from './settingsSections';

export function SettingsSectionNav({
  tabs,
  unsaved,
  selected,
  onSelect,
  nav,
  focusedTab,
}: {
  tabs: SettingsTab[];
  /** How many changes in a tab are not saved. */
  unsaved: ReadonlyMap<string, number>;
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
        items={tabs.map(({ id, label, lang }) => ({
          value: id,
          label,
          lang,
          unsaved: unsaved.get(id),
        }))}
        current={selected}
        onChange={onSelect}
      />
    </nav>
  );
}

/** What a section's (i) says, for the sections that have one. */
const ABOUT = new Map<string, ReactNode>([
  [
    'versions',
    'Which version of each agent a new sandbox starts. Existing sessions and their forks keep theirs.',
  ],
  [
    'admin-tokens',
    <>
      <p>
        For automation that calls the admin API. A token belongs to an administrator, and the Audit
        log names both. It stops working when it expires or is revoked, when its owner is no longer
        an administrator, or when the deployment’s session secret is rotated.{' '}
        <LearnMore guide="local-accounts.md#admin-tokens" about="admin tokens" />
      </p>
      <p>
        <code>ADMIN_TOKEN</code> is the recovery access. It belongs to no person; each use of it is
        recorded and alerted.
      </p>
    </>,
  ],
]);

export function SettingsSectionHeader({ tab, action }: { tab: SettingsTab; action?: ReactNode }) {
  return (
    <div className="mb-6 flex min-h-8 items-center justify-between gap-6 [@media(pointer:coarse)]:min-h-11">
      <div lang={tab.lang} className="min-w-0">
        <HeadingAbout name={tab.label} about={ABOUT.get(tab.id)}>
          <h2 className={SECTION_HEADING}>{tab.label}</h2>
        </HeadingAbout>
      </div>
      {action}
    </div>
  );
}
