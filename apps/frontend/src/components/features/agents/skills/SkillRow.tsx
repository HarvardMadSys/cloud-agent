'use client';

import { Switch } from '@/components/ui/Switch';
import type { SkillSummaryApi } from '@/lib/api/skills';
import { RowMenu } from '@/components/ui/RowMenu';
import { SettingsRow } from '@/components/features/settings/layout';

export const SOURCE_LABELS = {
  created: 'Created by you',
  uploaded: 'Uploaded file',
  github: 'GitHub',
};
export type SkillAction = 'view' | 'edit' | 'remove';

function addedLabel(iso: string): string | null {
  const date = new Date(iso);
  if (!Number.isFinite(date.getTime())) return null;
  const today = new Date();
  const day = (value: Date) => Date.UTC(value.getFullYear(), value.getMonth(), value.getDate());
  const days = Math.max(0, Math.round((day(today) - day(date)) / 86_400_000));
  return days === 0 ? 'Added today' : days === 1 ? 'Added yesterday' : `Added ${days} days ago`;
}

export function SkillRow({
  skill,
  busy,
  onToggle,
  onAction,
}: {
  skill: SkillSummaryApi;
  /** A skill's default is being saved; the switch ignores a press meanwhile. */
  busy: boolean;
  onToggle: () => void;
  onAction: (action: SkillAction) => void;
}) {
  const added = addedLabel(skill.created_at);
  const actions: { action: SkillAction; label: string }[] = [
    { action: 'view', label: 'View details' },
    ...(skill.source === 'github' ? [] : [{ action: 'edit' as const, label: 'Edit skill' }]),
    { action: 'remove', label: 'Remove skill' },
  ];

  return (
    <SettingsRow
      as="li"
      mono
      title={
        <button
          type="button"
          onClick={() => onAction('view')}
          aria-label={`View ${skill.name}`}
          className="ui-focus-ring rounded-sm text-left hover:underline"
        >
          {skill.name}
        </button>
      }
      description={
        <>
          <span className="block truncate">
            {SOURCE_LABELS[skill.source]} · {skill.description}
          </span>
          {added ? (
            <time
              dateTime={skill.created_at}
              title={new Date(skill.created_at).toLocaleString('en-US')}
              className="block"
            >
              {added}
            </time>
          ) : null}
        </>
      }
    >
      <span
        aria-hidden="true"
        title="Automatically enable skills in new tasks"
        className="text-[13px] leading-5 text-secondary"
      >
        Auto-use
      </span>
      <Switch
        aria-label={`Auto-use ${skill.name} in new tasks`}
        checked={skill.default_enabled}
        onChange={onToggle}
        busy={busy}
      />
      <RowMenu
        label={`Manage ${skill.name}`}
        items={actions.map(({ action, label }) => ({
          label,
          destructive: action === 'remove',
          onSelect: () => onAction(action),
        }))}
      />
    </SettingsRow>
  );
}
