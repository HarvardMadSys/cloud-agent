'use client';

import type { MutableRefObject, ReactNode, RefObject } from 'react';

import { SectionList } from '@/components/ui/SectionList';

import { SECTION_HEADING } from '@/components/ui/Section';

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
        items={tabs.map(({ id, label }) => ({ value: id, label, unsaved: unsaved.get(id) }))}
        current={selected}
        onChange={onSelect}
      />
    </nav>
  );
}

export function SettingsSectionHeader({ tab, action }: { tab: SettingsTab; action?: ReactNode }) {
  return (
    <div className="mb-6 flex min-h-8 items-center justify-between gap-6 [@media(pointer:coarse)]:min-h-11">
      <div className="min-w-0">
        <h2 className={SECTION_HEADING}>{tab.label}</h2>
      </div>
      {action}
    </div>
  );
}
