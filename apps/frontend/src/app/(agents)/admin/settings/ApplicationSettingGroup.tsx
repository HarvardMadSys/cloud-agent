'use client';

import { useId } from 'react';

import { SettingRow } from '@/components/features/admin/values/SettingRow';
import type { SettingField } from '@/components/features/admin/values/types';
import { idOf, sameValue } from '@/components/features/admin/values/words';
import { Disclosure } from '@/components/ui/Disclosure';
import { SECTION_HEADING } from '@/components/ui/Section';

import type { ApplicationSettingsState } from './ApplicationSettings';
import { savedIn } from './applicationFields';
import { SETTING_GROUP, SETTING_GROUP_HEAD } from './settingRows';

/** The id of a setting's control. An address with it, as `#…`, opens the setting. */
export const controlId = (key: string) => `application-setting-${key}`;

interface GroupProps {
  title: string;
  fields: SettingField[];
  settings: ApplicationSettingsState;
  /** Where the settings are in the console. Setup has no address to give. */
  address?: string;
}

/** Those of `fields` that apply: a provider that is not chosen has none. */
function useShown({ fields, settings }: Pick<GroupProps, 'fields' | 'settings'>) {
  const ids = new Set(settings.editor.fields.map(idOf));
  return fields.filter((field) => ids.has(idOf(field)));
}

function SettingRows({ fields, settings, address }: Omit<GroupProps, 'title'>) {
  const { snapshot, editor } = settings;
  const missing = new Set(
    snapshot?.setup?.groups.flatMap((group) => group.missing.map(({ key }) => key)),
  );
  return fields.map((field) => (
    <SettingRow
      key={field.key}
      field={field}
      value={savedIn(snapshot, field).value}
      draft={editor.draftOf(field)}
      refusal={editor.refusalAt(field)}
      missing={missing.has(field.key)}
      id={controlId(field.key)}
      link={address && `${address}#${controlId(field.key)}`}
      onChange={editor.edit}
      onUndo={editor.undo}
    />
  ));
}

export function ApplicationSettingGroup({ title, ...rows }: GroupProps) {
  const heading = useId();
  const shown = useShown(rows);
  if (!shown.length) return null;
  return (
    <div role="group" aria-labelledby={heading} className={SETTING_GROUP}>
      <div className={SETTING_GROUP_HEAD}>
        <h4 id={heading} className={SECTION_HEADING}>
          {title}
        </h4>
      </div>
      <SettingRows {...rows} fields={shown} />
    </div>
  );
}

/**
 * A group most deployments keep at its defaults: one line that opens it. It stays open while
 * something in it is unsaved or refused.
 */
export function FoldedSettingGroup({
  title,
  open,
  onOpenChange,
  ...rows
}: GroupProps & { open: boolean; onOpenChange: (open: boolean) => void }) {
  const { snapshot, editor } = rows.settings;
  const shown = useShown(rows);
  if (!shown.length) return null;
  const held = shown.some(
    (field) => editor.draftOf(field) !== undefined || editor.refusalAt(field) !== undefined,
  );
  const changed = shown.filter(
    (field) => !sameValue(savedIn(snapshot, field).value, field.default),
  ).length;
  return (
    <Disclosure
      open={open || held}
      onOpenChange={onOpenChange}
      held={held}
      className="border-b border-border/60"
      summaryClassName="min-h-11 min-w-full text-sm font-medium"
      summary={
        <>
          <span>{title}</span>
          <span className="ml-auto text-xs font-normal text-muted">
            {changed ? `${changed} changed` : 'All at default'}
          </span>
        </>
      }
      bodyClassName="pb-2 pl-6"
    >
      <SettingRows {...rows} fields={shown} />
    </Disclosure>
  );
}
