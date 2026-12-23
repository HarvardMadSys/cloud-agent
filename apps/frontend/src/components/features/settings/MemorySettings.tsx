'use client';

import { useState } from 'react';
import { useLocale } from '@/components/providers';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { ProjectMemorySettings } from './ProjectMemorySettings';
import { UserMemorySettings } from './UserMemorySettings';

const TABS = [
  { id: 'user', label: 'settings.memory.userTab' },
  { id: 'project', label: 'settings.memory.projectTab' },
] as const;
type Tab = (typeof TABS)[number]['id'];

/** User and project memory as tabs. Both stay mounted, so switching keeps drafts. */
export function MemorySettings() {
  const { t } = useLocale();
  const [selected, setSelected] = useState<Tab>('user');

  return (
    <section aria-label={t('settings.memory.title')} className="mt-6">
      <SegmentedControl
        kind="tab"
        idPrefix="settings-memory"
        label={t('settings.memory.tabs')}
        items={TABS.map(({ id, label }) => ({ value: id, label: t(label) }))}
        value={selected}
        onChange={setSelected}
      />
      {TABS.map(({ id }) => (
        <div
          key={id}
          role="tabpanel"
          id={`settings-memory-panel-${id}`}
          aria-labelledby={`settings-memory-tab-${id}`}
          hidden={selected !== id}
        >
          {id === 'user' ? <UserMemorySettings /> : <ProjectMemorySettings />}
        </div>
      ))}
    </section>
  );
}
