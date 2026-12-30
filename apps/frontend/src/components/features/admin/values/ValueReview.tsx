'use client';

import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ComponentType,
  type ReactNode,
} from 'react';

import { useApplePlatform } from '@/lib/keyboardShortcutPreferences';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import { IconButton } from '@/components/ui/IconButton';
import { CloseIcon, WarningIcon } from '@/components/ui/icons';
import { ShowMore } from '@/components/ui/ShowMore';
import { hasPrimaryModifier } from '@/lib/keyboardShortcuts';
import { useAction } from '@/lib/useAction';

import type { Question } from './conflicts';
import type { Change, ChangedDestination, SettingField, SettingValue } from './types';
import type { Unsaved, ValueEditor } from './useValueEditor';
import {
  AS_EVERY_SERVER,
  agoInWords,
  appliesInWords,
  countOf,
  hasConsequence,
  sameValue,
  valueInLine,
  valueInWords,
  valueWithout,
} from './words';

const NOTE_LENGTH = 300;

/**
 * Counts what a change does and says it in a sentence. The review cannot be saved until it calls
 * `onCounted`, which it also does when it could not count.
 */
export type ConsequenceCount = ComponentType<{
  change: Change;
  after: SettingValue;
  onCounted: () => void;
}>;
export type ConsequenceCounts = Record<string, ConsequenceCount>;

function Arrow() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 16 16"
      className="h-3.5 w-3.5 shrink-0 fill-none stroke-current text-muted"
      strokeWidth={1.4}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M3 8h10M9 4l4 4-4 4" />
    </svg>
  );
}

/** Both values, the first lines of each where a text is long. */
function OldAndNew({ unsaved: { field, saved, change, after } }: { unsaved: Unsaved }) {
  const [open, setOpen] = useState(false);
  const [cut, setCut] = useState(false);
  const values = useRef<HTMLDivElement>(null);
  const secret = field.kind === 'secret';
  const { everyServer } = saved;
  const shared = everyServer !== undefined;
  const followed = shared && !saved.own && sameValue(change.from, everyServer);
  const follows = shared && change.to === null;
  const before = `${valueInWords(field, change.from)}${followed ? AS_EVERY_SERVER : ''}`;
  const entered = `${valueInWords(field, after)}${follows ? AS_EVERY_SERVER : ''}`;
  const next = !secret ? entered : change.to !== null ? 'New value' : 'Removed';
  useLayoutEffect(() => {
    if (open) return;
    const parts = [...(values.current?.querySelectorAll('[data-value]') ?? [])];
    setCut(parts.some((part) => part.scrollHeight > part.clientHeight + 1));
  }, [open, before, next]);
  const text = `min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere] ${open ? '' : 'line-clamp-3'}`;
  return (
    <>
      <div ref={values} className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="sr-only">From</span>
        <span data-value="" className={`${text} text-muted`}>
          {before}
        </span>
        <Arrow />
        <span className="sr-only">to</span>
        <span data-value="" className={`${text} text-foreground`}>
          {next}
        </span>
      </div>
      {cut || open ? (
        <ShowMore open={open} onClick={() => setOpen(!open)}>
          {open ? 'Show less' : 'Show all'}
        </ShowMore>
      ) : null}
    </>
  );
}

function Warned({ children }: { children: ReactNode }) {
  return (
    <div className="mt-1 flex gap-1.5 text-[13px] leading-5 text-status-warning">
      <WarningIcon className="mt-[3px] h-3.5 w-3.5 shrink-0" />
      <div className="min-w-0 break-words">{children}</div>
    </div>
  );
}

const firstName = (name: string) => name.trim().split(/\s+/)[0];

/** `SMTP password` and `secret access key`, inside a sentence. */
const inSentence = (label: string) =>
  /^[A-Z][a-z]+\b/.test(label) ? label.charAt(0).toLowerCase() + label.slice(1) : label;

/** `SMTP host is now mail.example.org, changed by Ben Holt, 2 minutes ago.` */
function destinationInWords({ by, at, value }: ChangedDestination, field: SettingField) {
  const { label } = field;
  const now = field.kind === 'secret' ? 'another one' : valueInLine(field, value);
  const who = by ? `, changed by ${by}${at ? `, ${agoInWords(at)}` : ''}` : '';
  return `${label} is now ${now}${who}.`;
}

const UNTOLD = 'Somebody changed settings meanwhile, and it is not known which.';

/** `Ben Holt changed this to 7, 2 minutes ago.` */
function changeInWords({ field, saved }: Unsaved, { by, at, value }: Question) {
  const secret = field.kind === 'secret';
  const did = secret ? (value ? 'set' : 'removed') : 'changed';
  const now =
    value === null && saved.everyServer !== undefined
      ? 'the value for every server'
      : valueInLine(field, value ?? valueWithout(field, saved));
  const to = secret ? '' : ` to ${now}`;
  if (!by) return `This was ${did}${to} meanwhile.`;
  return `${by} ${did} this${to}${at ? `, ${agoInWords(at)}` : ''}.`;
}

/**
 * Whether nobody is named for a change: the server has no record of it, or this page has only read
 * the new value.
 */
const isUnnamed = ({ conflict }: Unsaved) =>
  conflict !== null && !conflict.by && !conflict.destinations?.length;

/** Where a secret would be sent, by what somebody else saved: my own changes are not named. */
function movedTo(unsaved: Unsaved, editor: ValueEditor): ChangedDestination[] {
  if (!isUnnamed(unsaved)) return unsaved.conflict?.destinations ?? [];
  return unsaved.destinations
    .filter(({ field }) => editor.draftOf(field) === undefined)
    .map(({ field: { key }, value }) => ({ key, value }));
}

/** Where a secret is sent, whether or not that was changed. */
function Destinations({ of }: { of: Unsaved['destinations'] }) {
  if (!of.length) return null;
  return (
    <p className="mt-1 text-[13px] leading-5 text-secondary [overflow-wrap:anywhere]">
      Goes with{' '}
      {of.map(({ field, value }) => `${field.label} ${valueInLine(field, value)}`).join(', ')}
    </p>
  );
}

/**
 * Somebody else changed the value too, or where a secret is sent. What becomes of mine is a
 * question that has to be answered.
 */
function ConflictQuestion({
  unsaved,
  editor,
  onAnswer,
  onLeaveOut,
}: {
  unsaved: Unsaved;
  editor: ValueEditor;
  /** Gives the focus to what comes next, before this goes. */
  onAnswer: () => void;
  onLeaveOut: () => void;
}) {
  const { field, saved, change, conflict } = unsaved;
  const reading = useAction();
  if (!conflict) return null;
  const { by } = conflict;
  // Without a record the server names every setting of the save, also one that nobody changed.
  const untold =
    isUnnamed(unsaved) && sameValue(conflict.value ?? valueWithout(field, saved), change.from);
  const destinations = movedTo(unsaved, editor);
  const moved = destinations.length > 0;
  const onlyMoved = moved && !by && !isUnnamed(unsaved);
  const name = inSentence(field.label);
  const mine = () => {
    onAnswer();
    editor.keepMine(unsaved);
  };
  const theirs = () =>
    reading.run(async () => {
      if (await editor.isStillTheirs(unsaved)) onLeaveOut();
    });
  return (
    <div
      role="group"
      aria-label={
        onlyMoved
          ? `Where ${field.label} is sent was changed meanwhile`
          : `${field.label}${untold ? ': settings were' : ' was'} changed meanwhile`
      }
      className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg bg-status-warning-tint py-2 pl-3 pr-2 text-[13px] leading-5"
    >
      <div className="min-w-0 [overflow-wrap:anywhere]">
        {onlyMoved ? null : <p>{untold ? UNTOLD : changeInWords(unsaved, conflict)}</p>}
        {destinations.map((one) => {
          const at = unsaved.destinations.find(({ field: { key } }) => key === one.key);
          return at ? <p key={one.key}>{destinationInWords(one, at.field)}</p> : null;
        })}
        {moved ? <p>{`Your new ${name} would be sent there.`}</p> : null}
      </div>
      <span className="ml-auto flex flex-wrap justify-end gap-1.5">
        <Button data-answer="" held={reading.busy !== false} onClick={mine}>
          {moved ? 'Send it there' : 'Keep mine'}
        </Button>
        <Button busy={reading.busy !== false} onClick={() => void theirs()}>
          {moved ? `Discard my ${name}` : by ? `Keep ${firstName(by)}’s` : 'Keep theirs'}
        </Button>
      </span>
    </div>
  );
}

function ReviewedChange({
  unsaved,
  editor,
  counts,
  onCounted,
  onAnswer,
  onLeaveOut,
}: {
  unsaved: Unsaved;
  editor: ValueEditor;
  counts: ConsequenceCounts;
  onCounted: (unsaved: Unsaved) => void;
  onAnswer: () => void;
  onLeaveOut: () => void;
}) {
  const { field, change, after, refusal, conflict } = unsaved;
  const applies = appliesInWords(field);
  const follows = hasConsequence(field, change, after) ? field.consequence : undefined;
  const Count = follows?.count ? counts[follows.count] : undefined;
  const warning = change.to === null ? null : (field.warn?.(after) ?? null);
  return (
    <li className="border-b border-border/60 py-3 text-sm leading-5 last:border-b-0">
      <p className="text-xs leading-4 text-muted">{field.path.join(' › ')}</p>
      <div className="flex items-baseline gap-3">
        <h3 className="min-w-0 font-medium [overflow-wrap:anywhere]">{field.label}</h3>
        <span className="ml-auto shrink-0 text-xs text-muted">{applies}</span>
        <IconButton
          label={`Leave out ${field.label}`}
          size="row"
          aria-disabled={editor.saving}
          onClick={() => {
            if (!editor.saving) onLeaveOut();
          }}
          className="-mr-1.5 self-center"
        >
          <CloseIcon size={12} />
        </IconButton>
      </div>
      <OldAndNew unsaved={unsaved} />
      <Destinations of={unsaved.destinations} />
      {Count ? (
        <Warned>
          <Count change={change} after={after} onCounted={() => onCounted(unsaved)} />
        </Warned>
      ) : null}
      {follows?.text ? <Warned>{follows.text}</Warned> : null}
      {field.kind === 'secret' && change.to === null ? (
        <Warned>Features that use it may stop working until a new one is saved.</Warned>
      ) : null}
      {warning ? <Warned>{warning}</Warned> : null}
      {refusal ? (
        <ErrorText role="alert" className="mt-1 break-words text-[13px]">
          {refusal}
        </ErrorText>
      ) : null}
      {conflict ? (
        <ConflictQuestion
          unsaved={unsaved}
          editor={editor}
          onAnswer={onAnswer}
          onLeaveOut={onLeaveOut}
        />
      ) : null}
    </li>
  );
}

/** Names one count: another value, old or new, is another question. */
const countId = ({ id, change, after }: Unsaved) => JSON.stringify([id, change.from, after]);

/** Saves from anywhere in the dialog, and keeps the browser's own save away from it. */
function useSaveKeys(save: () => void) {
  const latest = useRef(save);
  latest.current = save;
  useEffect(() => {
    const keys = (event: KeyboardEvent) => {
      if (!hasPrimaryModifier(event) || event.altKey || event.shiftKey) return;
      if (event.key !== 'Enter' && event.key.toLowerCase() !== 's') return;
      event.preventDefault();
      event.stopPropagation();
      if (event.key === 'Enter' && !event.repeat) latest.current();
    };
    window.addEventListener('keydown', keys, true);
    return () => window.removeEventListener('keydown', keys, true);
  }, []);
}

function SaveButton({
  saving,
  held,
  onSave,
}: {
  saving: boolean;
  held: boolean;
  onSave: () => void;
}) {
  return (
    <Button
      look="primary"
      data-save=""
      busy={saving}
      held={held}
      onClick={onSave}
      className="max-[899px]:flex-1"
    >
      {/* As wide as the longer word, so that nothing moves while it saves. */}
      <span className="grid justify-items-center [&>*]:col-start-1 [&>*]:row-start-1">
        <span aria-hidden="true" className="invisible h-0 before:content-['Saving']" />
        <span>{saving ? 'Saving' : 'Save'}</span>
      </span>
    </Button>
  );
}

/**
 * What is about to change, once, before it is saved: all of it or nothing. A refusal and a change
 * by somebody else are answered here, at the change they are about.
 */
export function ValueReview({
  editor,
  counts = {},
  takesNote,
}: {
  editor: ValueEditor;
  counts?: ConsequenceCounts;
  /** Whether the save keeps a note with the change, for the audit log. */
  takesNote: boolean;
}) {
  const { unsaved, saving, failure } = editor;
  const apple = useApplePlatform();
  const [note, setNote] = useState('');
  const [counted, setCounted] = useState<ReadonlySet<string>>(new Set());
  const list = useRef<HTMLUListElement>(null);

  const waits = unsaved.some(
    (one) =>
      hasConsequence(one.field, one.change, one.after) &&
      one.field.consequence?.count !== undefined &&
      one.field.consequence.count in counts &&
      !counted.has(countId(one)),
  );
  const open = unsaved.some(({ refusal, conflict }) => refusal !== null || conflict !== null);
  const held = waits || open || !unsaved.length;
  const save = () => {
    if (!held && !saving) void editor.save(note.trim());
  };
  useSaveKeys(save);

  const { closeReview } = editor;
  const empty = !unsaved.length;
  useEffect(() => {
    if (empty) closeReview();
  }, [empty, closeReview]);

  /**
   * From the change `of`, whose control goes with the press, to the next open question, or to Save.
   */
  const focusNext = (of: Unsaved) => {
    const open = unsaved.filter(({ conflict }) => conflict !== null);
    const rest = open.filter(({ id }) => id !== of.id);
    const after = rest.find((one) => unsaved.indexOf(one) > unsaved.indexOf(of)) ?? rest[0];
    const next = after && list.current?.children[unsaved.indexOf(after)];
    const button = next
      ? next.querySelector<HTMLElement>('button[data-answer]')
      : list.current?.closest('[role="dialog"]')?.querySelector<HTMLElement>('button[data-save]');
    button?.focus();
  };
  const leaveOut = (one: Unsaved) => {
    focusNext(one);
    editor.undo(one.field);
  };

  return (
    <DialogFrame
      title={`Review ${countOf(unsaved.length, 'change')}`}
      closeLabel="Close review"
      onClose={closeReview}
      busy={saving}
      initialFocus={
        unsaved.some(({ conflict }) => conflict) ? 'button[data-answer]' : 'button[data-save]'
      }
      size="xl"
      sheet
      // Outside the page's English root, so it says it is English itself.
      lang="en"
      footer={
        <>
          <kbd className="mr-auto rounded border border-border bg-surface-raised px-1.5 py-0.5 font-sans text-xs text-secondary max-[899px]:hidden">
            {apple ? '⌘ Enter' : 'Ctrl Enter'}
          </kbd>
          <Button look="ghost" held={saving} onClick={closeReview} className="max-[899px]:flex-1">
            Cancel
          </Button>
          <SaveButton saving={saving} held={held} onSave={save} />
        </>
      }
    >
      <ul ref={list} className="-mt-3">
        {unsaved.map((one) => (
          <ReviewedChange
            key={one.id}
            unsaved={one}
            editor={editor}
            counts={counts}
            onCounted={(answered) =>
              setCounted((all) =>
                all.has(countId(answered)) ? all : new Set([...all, countId(answered)]),
              )
            }
            onAnswer={() => focusNext(one)}
            onLeaveOut={() => leaveOut(one)}
          />
        ))}
      </ul>
      {takesNote ? (
        <FormField label="Note (optional)" className="mt-1">
          <input
            type="text"
            value={note}
            maxLength={NOTE_LENGTH}
            placeholder="Why"
            autoComplete="off"
            onChange={(event) => setNote(event.target.value)}
            className="ui-input w-full"
          />
        </FormField>
      ) : null}
      {failure ? (
        <ErrorText role="alert" className="mt-3 break-words text-sm">
          {failure}
        </ErrorText>
      ) : null}
    </DialogFrame>
  );
}
