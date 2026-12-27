'use client';

import { Badge } from '@/components/ui/Badge';
import { Fragment } from 'react';
import { menuOptionClass } from '@/components/ui/menuStyles';
import { CheckIcon } from '@/components/ui/icons';

const GROUP_LABEL =
  'flex min-w-0 items-baseline gap-1.5 px-2.5 pb-1 pt-2 text-[12px] font-medium leading-4 text-secondary';

interface Run {
  /** The group's heading; `undefined` for options outside any group. */
  group: string | undefined;
  /** Each option with its index among every option shown, which its id uses. */
  entries: { option: string; index: number }[];
}

function groupRuns(options: string[], groups: Record<string, string>): Run[] {
  const runs: Run[] = [];
  options.forEach((option, index) => {
    const group = groups[option];
    const last = runs.at(-1);
    if (last && last.group === group) last.entries.push({ option, index });
    else runs.push({ group, entries: [{ option, index }] });
  });
  return runs;
}

export interface PickerGroupAction {
  label: string;
  ariaLabel?: string;
  onClick: () => void;
}

interface OptionsProps {
  id: string;
  options: string[];
  value: string;
  current: string;
  optionLabels: Record<string, string>;
  optionNotes: Record<string, string>;
  optionFacts: Record<string, string>;
  optionTags: Record<string, string>;
  optionGroups: Record<string, string>;
  groupTags: Record<string, string>;
  groupNotes: Record<string, string>;
  groupActions?: Record<string, PickerGroupAction>;
  onHover: (option: string) => void;
  onChoose: (option: string) => void;
}

function RowFacts({ id, facts }: { id: string; facts: string | undefined }) {
  if (!facts) return null;
  // A space, so the line reads as its own phrase in the row's text.
  return (
    <>
      {' '}
      <span
        id={id}
        className="basis-full text-[12px] font-normal leading-4 tabular-nums text-muted"
      >
        {facts}
      </span>
    </>
  );
}

function PickerOption({
  rowId,
  groupTagId,
  option,
  props,
}: {
  rowId: string;
  /** The id of its group's short state, such as "Sign in to use", if it has one. */
  groupTagId?: string;
  option: string;
  props: OptionsProps;
}) {
  const selected = option === props.value;
  const note = props.optionNotes[option];
  const facts = props.optionFacts[option];
  const tag = props.optionTags[option];
  const group = props.optionGroups[option];
  // The group's state first, so each of a plan's models says whether the owner is signed in.
  const described = [
    groupTagId,
    tag ? `${rowId}-tag` : '',
    note ? `${rowId}-note` : '',
    facts ? `${rowId}-facts` : '',
  ].filter(Boolean);
  return (
    <div
      id={rowId}
      role="option"
      // The group gives its note to assistive technology.
      title={group ? props.groupNotes[group] : undefined}
      aria-selected={selected}
      // Named by its label alone: the tag, the note and the facts describe it.
      aria-labelledby={`${rowId}-label`}
      aria-describedby={described.length ? described.join(' ') : undefined}
      onPointerMove={() => props.onHover(option)}
      onPointerDown={(event) => event.preventDefault()}
      onClick={() => props.onChoose(option)}
      className={`${menuOptionClass(selected, option === props.current)}${
        facts ? ' flex-wrap gap-y-0' : ''
      }`}
    >
      <span className="min-w-0 flex-1 break-words">
        <span id={`${rowId}-label`}>{props.optionLabels[option] ?? option}</span>
        {/* The spaces here and below keep each part its own phrase in the row's text. */}
        {note ? ' ' : null}
        {note ? (
          <span
            id={`${rowId}-note`}
            className="block text-[12px] font-normal leading-4 text-secondary"
          >
            {note}
          </span>
        ) : null}
      </span>
      {tag ? ' ' : null}
      {tag ? (
        <Badge id={`${rowId}-tag`} tone="accent">
          {tag}
        </Badge>
      ) : null}
      {selected ? <CheckIcon /> : null}
      <RowFacts id={`${rowId}-facts`} facts={facts} />
    </div>
  );
}

export function PickerOptions(props: OptionsProps) {
  const rows = (run: Run, groupTagId?: string) =>
    run.entries.map(({ option, index }) => (
      <PickerOption
        key={option}
        rowId={`${props.id}-option-${index}`}
        groupTagId={groupTagId}
        option={option}
        props={props}
      />
    ));
  return (
    <>
      {groupRuns(props.options, props.optionGroups).map((run, position) => {
        if (run.group === undefined)
          return <Fragment key={`run-${position}`}>{rows(run)}</Fragment>;
        const headingId = `${props.id}-group-${position}`;
        const note = props.groupNotes[run.group];
        const tag = props.groupTags[run.group];
        const action = props.groupActions?.[run.group];
        return (
          <div
            key={`run-${position}`}
            role="group"
            aria-labelledby={headingId}
            aria-describedby={note ? `${headingId}-note` : undefined}
            className={position > 0 ? 'mt-1 border-t border-border pt-1' : undefined}
          >
            <div role="presentation" title={note} className={GROUP_LABEL}>
              <span id={headingId} className="min-w-0 truncate">
                {run.group}
              </span>
              {action ? (
                <span className="inline-flex shrink-0 items-baseline gap-1 font-normal">
                  <span aria-hidden>·</span>
                  <button
                    type="button"
                    id={`${headingId}-tag`}
                    aria-label={action.ariaLabel ?? action.label}
                    onPointerDown={(event) => event.stopPropagation()}
                    onClick={(event) => {
                      event.stopPropagation();
                      action.onClick();
                    }}
                    className="ui-focus-ring -mx-1 rounded px-1 font-medium text-accent hover:underline"
                  >
                    {action.label}
                  </button>
                </span>
              ) : tag ? (
                <span className="shrink-0 font-normal">
                  <span aria-hidden>· </span>
                  <span id={`${headingId}-tag`}>{tag}</span>
                </span>
              ) : null}
            </div>
            {note ? (
              <span id={`${headingId}-note`} hidden>
                {note}
              </span>
            ) : null}
            {rows(run, action || tag ? `${headingId}-tag` : undefined)}
          </div>
        );
      })}
    </>
  );
}
