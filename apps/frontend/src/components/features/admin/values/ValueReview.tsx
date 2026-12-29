'use client';

import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ComponentType,
  type ReactNode,
} from 'react';

import { useApplePlatform } from '@/components/features/settings/keyboardShortcutPreferences';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import { IconButton } from '@/components/ui/IconButton';
import { CloseIcon, WarningIcon } from '@/components/ui/icons';
import { ShowMore } from '@/components/ui/ShowMore';
import { hasPrimaryModifier } from '@/lib/keyboardShortcuts';

import type { Change, SettingValue } from './types';
import type { Unsaved, ValueEditor } from './useValueEditor';
import { agoInWords, appliesInWords, countOf, hasConsequence, valueInWords } from './words';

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
function OldAndNew({ unsaved: { field, change, after } }: { unsaved: Unsaved }) {
  const [open, setOpen] = useState(false);
  const [cut, setCut] = useState(false);
  const values = useRef<HTMLDivElement>(null);
  const secret = field.kind === 'secret';
  const before = valueInWords(field, change.from);
  const next = !secret ? valueInWords(field, after) : change.to !== null ? 'New value' : 'Removed';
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

/** Somebody else changed the value too: whose is kept is a question that has to be answered. */
function ConflictQuestion({ unsaved, editor }: { unsaved: Unsaved; editor: ValueEditor }) {
  const { field, conflict } = unsaved;
  if (!conflict) return null;
  const { by, at, value } = conflict;
  const secret = field.kind === 'secret';
  const did = secret ? (value ? 'set' : 'removed') : 'changed';
  const to = secret ? '' : ` to ${valueInWords(field, value)}`;
  const said = by
    ? `${by} ${did} this${to}${at ? `, ${agoInWords(at)}` : ''}.`
    : `This was ${did}${to} meanwhile.`;
  return (
    <div
      role="group"
      aria-label={`${field.label} was changed meanwhile`}
      className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg bg-status-info/[0.07] py-2 pl-3 pr-2 text-[13px] leading-5"
    >
      <span className="min-w-0 break-words">{said}</span>
      <span className="ml-auto flex gap-1.5">
        <button
          type="button"
          data-answer=""
          onClick={() => editor.keepMine(unsaved)}
          className="ui-button ui-button-secondary"
        >
          Keep mine
        </button>
        <button
          type="button"
          onClick={() => editor.undo(field)}
          className="ui-button ui-button-secondary"
        >
          {by ? `Keep ${firstName(by)}’s` : 'Keep theirs'}
        </button>
      </span>
    </div>
  );
}

function ReviewedChange({
  unsaved,
  editor,
  counts,
  onCounted,
  onLeaveOut,
}: {
  unsaved: Unsaved;
  editor: ValueEditor;
  counts: ConsequenceCounts;
  onCounted: (unsaved: Unsaved) => void;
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
      {conflict ? <ConflictQuestion unsaved={unsaved} editor={editor} /> : null}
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
    <button
      type="button"
      data-save=""
      aria-disabled={held || saving}
      aria-busy={saving}
      onClick={onSave}
      className="ui-button ui-button-primary ui-button-held max-[899px]:flex-1"
    >
      {/* As wide as the longer word, so that nothing moves while it saves. */}
      <span className="grid justify-items-center [&>*]:col-start-1 [&>*]:row-start-1">
        <span aria-hidden="true" className="invisible h-0 before:content-['Saving']" />
        <span>{saving ? 'Saving' : 'Save'}</span>
      </span>
    </button>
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

  /** The control that was pressed goes with its change. */
  const leaveOut = ({ field }: Unsaved) => {
    list.current
      ?.closest('[role="dialog"]')
      ?.querySelector<HTMLElement>('button[data-save]')
      ?.focus();
    editor.undo(field);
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
          <button
            type="button"
            aria-disabled={saving}
            onClick={() => {
              if (!saving) closeReview();
            }}
            className="ui-button ui-button-ghost ui-button-held max-[899px]:flex-1"
          >
            Cancel
          </button>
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
