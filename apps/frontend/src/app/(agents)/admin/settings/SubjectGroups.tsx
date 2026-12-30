'use client';

import { Fragment, useCallback, useEffect, useState, type ReactNode } from 'react';

import { SettingRow } from '@/components/features/admin/values/SettingRow';
import { SettingRowsOutline } from '@/components/features/admin/values/SettingRowsOutline';
import type { SettingField } from '@/components/features/admin/values/types';
import { idOf } from '@/components/features/admin/values/words';
import { Bone } from '@/components/ui/Bone';
import { Disclosure } from '@/components/ui/Disclosure';
import { Section } from '@/components/ui/Section';

import { Outlined } from '../outlines';
import { isChanged, type SettingGroup, type Subject } from './catalogue';
import { useRowHistory } from './rowHistory';
import type { ConfigurationState } from './useConfiguration';

/** 36px between two groups, and none over the first. */
export const GROUP = 'mt-9 first:mt-0';
/** The rows begin at the rule under a group's name. */
export const AT_RULE = '-mt-2';

/** The id of a setting's control. Auto-scaling has some of the settings of new servers again. */
const controlId = ({ document, key }: Pick<SettingField, 'document' | 'key'>) =>
  `setting-${document === 'autoscaling' ? `${document}.` : ''}${key}`;

interface RowsProps {
  fields: SettingField[];
  settings: Pick<ConfigurationState, 'editor' | 'savedOf'>;
  /** The keys of the settings something waits for. */
  missing?: ReadonlySet<string>;
  /** The address of their page in the console. Setup has none to give. */
  address?: string;
  /** What stands under the row of a setting, by its key. */
  under?: Record<string, ReactNode>;
  /** For rows away from their page: the address of each, and the name it was found by. */
  placeOf?: (field: SettingField) => { href: string; former?: string };
}

export function Rows({ fields, settings, missing, address, under, placeOf }: RowsProps) {
  const { editor, savedOf } = settings;
  const history = useRowHistory();
  return fields.map((field) => {
    const saved = savedOf(field);
    const place = placeOf?.(field);
    const link = place ? `${window.location.origin}${place.href}` : `${address}#${field.key}`;
    return (
      <Fragment key={idOf(field)}>
        <SettingRow
          field={field}
          value={saved.value}
          everyServer={saved.everyServer}
          own={saved.own}
          inUse={saved.inUse}
          followsDefault={saved.followsDefault}
          problem={saved.problem}
          ownOn={saved.ownOn}
          rollout={saved.rollout}
          draft={editor.draftOf(field)}
          refusal={editor.refusalAt(field)}
          needs={editor.needsAt(field)}
          secret={editor.secretFor(field)}
          onShow={editor.show}
          missing={missing?.has(field.key) && !saved.value}
          id={controlId(field)}
          link={place || address ? link : undefined}
          href={place?.href}
          former={place?.former}
          onChange={editor.edit}
          onUndo={editor.undo}
          onHistory={history?.open}
          lastChange={history?.lastChange}
          onKeep={editor.keepHere}
        />
        {under?.[field.key]}
      </Fragment>
    );
  });
}

/**
 * A group most deployments keep at its defaults, or most servers as every server has it: one line
 * that opens it. It stays open while something in it is unsaved, refused or cannot be used.
 */
export function FoldedGroup({
  title,
  note,
  open,
  onOpenChange,
  ...rows
}: RowsProps & {
  title: string;
  /** What its line says of the rows; without it, how many are changed. */
  note?: ReactNode;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { editor, savedOf } = rows.settings;
  const held = rows.fields.some(
    (field) =>
      editor.draftOf(field) !== undefined ||
      editor.refusalAt(field) !== undefined ||
      editor.needsAt(field) !== undefined ||
      savedOf(field).problem !== undefined,
  );
  const changed = rows.fields.filter((field) => isChanged(field, savedOf(field))).length;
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
            {note ?? (changed ? `${changed} changed` : 'All at default')}
          </span>
        </>
      }
      bodyClassName="pb-2 pl-6"
    >
      <Rows {...rows} />
    </Disclosure>
  );
}

/** Tints the row of `control` for a moment: a switch shows no ring once a click has led to it. */
function markFound(control: HTMLElement) {
  const row = control.closest<HTMLElement>('[data-setting]');
  row?.animate?.(
    { backgroundColor: ['rgb(var(--accent) / 0.12)', 'rgb(var(--accent) / 0)'] },
    { duration: 2000, easing: 'ease-in' },
  );
}

/** The folded groups that are open, by their titles. */
export function useUnfolded() {
  const [unfolded, setUnfolded] = useState<ReadonlySet<string>>(new Set());
  const unfold = useCallback((title: string, open: boolean) => {
    setUnfolded((titles) => {
      const next = new Set(titles);
      if (open) next.add(title);
      else next.delete(title);
      return next;
    });
  }, []);
  return { unfolded, unfold };
}

/** Brings the administrator to the row of the setting that is `wanted`, once it is drawn. */
export function useReveal(
  subject: Pick<Subject, 'groups' | 'advanced'>,
  { wanted, found }: Pick<ConfigurationState, 'wanted' | 'found'>,
  { unfolded, unfold }: ReturnType<typeof useUnfolded>,
) {
  useEffect(() => {
    if (!wanted) return;
    const holds = (group: SettingGroup) => group.fields.some((one) => idOf(one) === idOf(wanted));
    const folded = subject.advanced.find(holds);
    if (!folded && !subject.groups.some(holds)) return;
    if (folded && !unfolded.has(folded.title)) {
      unfold(folded.title, true);
      return;
    }
    const control = document.getElementById(controlId(wanted));
    // Its row is drawn once what it depends on is.
    if (!control) return;
    control.focus();
    control.scrollIntoView?.({ block: 'center' });
    markFound(control);
    found();
  }, [wanted, found, subject, unfolded, unfold]);
}

/** What stands beside, over or among the rows of a group, and what its (i) opens, by its title. */
export type GroupParts = Record<
  string,
  { actions?: ReactNode; before?: ReactNode; about?: ReactNode } & Pick<RowsProps, 'under'>
>;

/** The settings of one subject that apply now, group by group. */
export function SubjectGroups({
  subject,
  settings,
  missing,
  address,
  parts = {},
}: {
  subject: Subject;
  parts?: GroupParts;
  settings: ConfigurationState;
} & Omit<RowsProps, 'fields' | 'settings'>) {
  const folds = useUnfolded();
  const { unfolded, unfold } = folds;
  useReveal(subject, settings, folds);
  // As they are with what is entered elsewhere, such as the choices of an account.
  const applying = new Map(settings.editor.fields.map((field) => [idOf(field), field]));
  const shownIn = (groups: SettingGroup[]) =>
    groups
      .map(({ title, fields }) => ({
        title,
        fields: fields.flatMap((one) => applying.get(idOf(one)) ?? []),
      }))
      .filter(({ fields }) => fields.length);
  const shared = { settings, missing, address };
  const advanced = shownIn(subject.advanced);
  return (
    <>
      {shownIn(subject.groups).map(({ title, fields }) => (
        <Section
          key={title}
          title={title}
          level={3}
          className={GROUP}
          actions={parts[title]?.actions}
          about={parts[title]?.about}
        >
          <div className={AT_RULE}>
            {parts[title]?.before}
            <Rows {...shared} fields={fields} under={parts[title]?.under} />
          </div>
        </Section>
      ))}
      {advanced.length ? (
        <Section title="Advanced" level={3} className={GROUP}>
          <div className={AT_RULE}>
            {advanced.map(({ title, fields }) => (
              <FoldedGroup
                key={title}
                {...shared}
                title={title}
                fields={fields}
                open={unfolded.has(title)}
                onOpenChange={(open) => unfold(title, open)}
              />
            ))}
          </div>
        </Section>
      ) : null}
    </>
  );
}

/** A subject once it can be drawn. One that takes the place of another keeps the same outline. */
export function SubjectRead({ loading, children }: { loading: boolean; children?: ReactNode }) {
  return (
    <Outlined
      name="admin:settings"
      loading={loading}
      label="Loading settings…"
      outline={<SubjectOutline />}
    >
      {children}
    </Outlined>
  );
}

/** What stands in for a subject while its settings are read. */
export function SubjectOutline() {
  return (
    <>
      <div className="border-b border-border pb-2">
        <Bone className="my-[10px] h-3 w-32" />
      </div>
      <SettingRowsOutline rows={5} />
    </>
  );
}
