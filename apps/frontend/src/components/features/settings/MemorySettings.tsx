'use client';

import { useRef, useState } from 'react';
import { useLocale } from '@/components/providers';
import { ProjectMemorySettings } from './ProjectMemorySettings';
import { UserMemorySettings } from './UserMemorySettings';

const TABS = [
  { id: 'user', label: 'settings.memory.userTab' },
  { id: 'project', label: 'settings.memory.projectTab' },
] as const;
type Tab = (typeof TABS)[number]['id'];

/** User and project memory under the Memory page's heading, switched by a segmented control.
 * Both stay mounted, so switching keeps drafts. */
export function MemorySettings() {
  const { t } = useLocale();
  const [selected, setSelected] = useState<Tab>('user');
  const tabButtons = useRef<(HTMLButtonElement | null)[]>([]);

  return (
    <section aria-label={t('settings.memory.title')} className="mt-6">
      <div
        role="tablist"
        aria-label={t('settings.memory.tabs')}
        className="inline-flex rounded-[10px] bg-surface-hover p-0.5"
      >
        {TABS.map(({ id, label }, index) => (
          <button
            key={id}
            ref={(element) => {
              tabButtons.current[index] = element;
            }}
            type="button"
            role="tab"
            id={`settings-memory-tab-${id}`}
            aria-controls={`settings-memory-panel-${id}`}
            aria-selected={selected === id}
            tabIndex={selected === id ? 0 : -1}
            onClick={() => setSelected(id)}
            onKeyDown={(event) => {
              const nextTabs: Partial<Record<string, number>> = {
                ArrowRight: (index + 1) % TABS.length,
                ArrowLeft: (index - 1 + TABS.length) % TABS.length,
                Home: 0,
                End: TABS.length - 1,
              };
              const nextIndex = nextTabs[event.key];
              if (nextIndex === undefined) return;
              event.preventDefault();
              setSelected(TABS[nextIndex].id);
              tabButtons.current[nextIndex]?.focus();
            }}
            className={`ui-focus-ring min-h-8 rounded-lg px-3 text-[13px] font-medium transition-colors motion-reduce:transition-none [@media(pointer:coarse)]:min-h-11 ${
              selected === id
                ? 'bg-surface text-foreground shadow-xs'
                : 'text-secondary hover:text-foreground'
            }`}
          >
            {t(label)}
          </button>
        ))}
      </div>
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
