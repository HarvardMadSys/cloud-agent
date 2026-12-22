'use client';

import { Fragment } from 'react';
import { menuOptionClass } from '@/components/ui/menuStyles';

// The rows of a `PickerList`. An option may carry a note, a second and
// quieter line that describes it without being part of its name, a line of
// facts under that and across the whole row, such as a price, and a tag,
// a word or two set apart at the row's end ("Recommended"). It may belong to
// a group: consecutive options of one group sit under its label, in sentence
// case like the rows. A group may carry a short state beside its label
// ("Sign in to use") and a longer note, which its label and rows show on
// hover and give assistive technology, so the list itself stays one line a row.

/** A group's label: quieter than its rows, and in their case. */
const GROUP_LABEL =
  'flex min-w-0 items-baseline gap-1.5 px-2.5 pb-1 pt-2 text-[12px] font-medium leading-4 text-secondary';

interface Run {
  /** The group's heading; `undefined` for options outside any group. */
  group: string | undefined;
  /** Each option with its index among every option shown, which its id uses. */
  entries: { option: string; index: number }[];
}

/** The options in order, cut wherever the group changes. */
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

interface OptionsProps {
  /** The picker's id; every row's id starts with it. */
  id: string;
  options: string[];
  value: string;
  /** The highlighted option, which the keyboard or the pointer moved to. */
  current: string;
  disabledOptions: string[];
  optionLabels: Record<string, string>;
  optionNotes: Record<string, string>;
  optionFacts: Record<string, string>;
  optionTags: Record<string, string>;
  optionGroups: Record<string, string>;
  groupTags: Record<string, string>;
  groupNotes: Record<string, string>;
  onHover: (option: string) => void;
  onChoose: (option: string) => void;
}

function Checkmark() {
  return (
    <svg
      aria-hidden
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      className="h-4 w-4 shrink-0"
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="m5 10 3 3 7-7" />
    </svg>
  );
}

/** A row's line of figures, across the whole row, under its label, note and tag. */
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
  const unavailable = props.disabledOptions.includes(option);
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
      // The group's note, such as how a plan's sign-in goes, on hover; the
      // group gives it to assistive technology.
      title={group ? props.groupNotes[group] : undefined}
      aria-selected={selected}
      aria-disabled={unavailable || undefined}
      // Named by its label alone: the tag, the note and the facts describe it.
      aria-labelledby={`${rowId}-label`}
      aria-describedby={described.length ? described.join(' ') : undefined}
      onPointerMove={() => {
        if (!unavailable) props.onHover(option);
      }}
      onPointerDown={(event) => event.preventDefault()}
      onClick={() => props.onChoose(option)}
      className={`${menuOptionClass(selected, option === props.current, unavailable)}${
        facts ? ' flex-wrap gap-y-0' : ''
      }`}
    >
      <span className="min-w-0 flex-1 break-words">
        <span id={`${rowId}-label`}>{props.optionLabels[option] ?? option}</span>
        {/* A space, so the two lines read as two phrases in the row's text. */}
        {note ? ' ' : null}
        {note ? (
          <span id={`${rowId}-note`} className="block text-[12px] leading-4 text-secondary">
            {note}
          </span>
        ) : null}
      </span>
      {/* Spaces, so the tag reads as its own phrase in the row's text. */}
      {tag ? ' ' : null}
      {tag ? (
        <span
          id={`${rowId}-tag`}
          className="shrink-0 rounded-full bg-accent-subtle px-1.5 py-px text-[12px] font-medium leading-4 text-accent"
        >
          {tag}
        </span>
      ) : null}
      {selected ? <Checkmark /> : null}
      <RowFacts id={`${rowId}-facts`} facts={facts} />
    </div>
  );
}

/** The list's rows: each group under its label, in the order the options came. */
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
              {tag ? (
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
            {rows(run, tag ? `${headingId}-tag` : undefined)}
          </div>
        );
      })}
    </>
  );
}
