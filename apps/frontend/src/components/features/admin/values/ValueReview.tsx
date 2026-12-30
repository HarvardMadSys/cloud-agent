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
import { Fact, Facts } from '@/components/ui/Facts';
import { FormField } from '@/components/ui/FormField';
import { IconButton } from '@/components/ui/IconButton';
import { CloseIcon, WarningIcon } from '@/components/ui/icons';
import { ShowMore } from '@/components/ui/ShowMore';
import { hasPrimaryModifier } from '@/lib/keyboardShortcuts';
import { useAction } from '@/lib/useAction';

import type { Question } from './conflicts';
import { NeededSettings } from './NeededSettings';
import type { Change, ChangedDestination, SettingField, SettingValue } from './types';
import { useReviewWords, type ReviewWords } from './reviewWords';
import { isRefused, type Unsaved, type ValueEditor } from './useValueEditor';
import { useValueWords, type ValueWords } from './valueWords';
import {
  appliesInLine,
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
  const words = useValueWords();
  const says = useReviewWords();
  const inWords = (value: SettingValue) => valueInWords(field, value, words);
  const [open, setOpen] = useState(false);
  const [cut, setCut] = useState(false);
  const values = useRef<HTMLDivElement>(null);
  const secret = field.kind === 'secret';
  const { everyServer } = saved;
  const shared = everyServer !== undefined;
  const followed = shared && !saved.own && sameValue(change.from, everyServer);
  const follows = shared && change.to === null;
  const before = `${inWords(change.from)}${followed ? words.shared.after : ''}`;
  const entered = `${inWords(after)}${follows ? words.shared.after : ''}`;
  const { newValue, removed } = says.settings;
  const next = !secret ? entered : change.to !== null ? newValue : removed;
  useLayoutEffect(() => {
    if (open) return;
    const parts = [...(values.current?.querySelectorAll('[data-value]') ?? [])];
    setCut(parts.some((part) => part.scrollHeight > part.clientHeight + 1));
  }, [open, before, next]);
  const text = `min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere] ${open ? '' : 'line-clamp-3'}`;
  return (
    <>
      <div ref={values} className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="sr-only">{says.from}</span>
        <span data-value="" className={`${text} text-muted`}>
          {before}
        </span>
        <Arrow />
        <span className="sr-only">{says.to}</span>
        <span data-value="" className={`${text} text-foreground`}>
          {next}
        </span>
      </div>
      {cut || open ? (
        <ShowMore open={open} onClick={() => setOpen(!open)}>
          {open ? says.showLess : says.showAll}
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

interface Said {
  words: ValueWords;
  says: ReviewWords;
}

function destinationInWords(
  { by, at, value }: ChangedDestination,
  field: SettingField,
  { words, says: { settings } }: Said,
) {
  const now = field.kind === 'secret' ? settings.anotherOne : valueInLine(field, value, words);
  return settings.destination(field.label, now, by, at);
}

function changeInWords(
  { field, saved }: Unsaved,
  { by, at, value }: Question,
  { words, says: { changed, settings, sharedValue } }: Said,
) {
  if (field.kind === 'secret') return settings.secretChanged(value ? 'set' : 'removed', by, at);
  const now =
    value === null && saved.everyServer !== undefined
      ? sharedValue
      : valueInLine(field, value ?? valueWithout(field, saved), words);
  return by ? settings.changedBy(by, now, at) : changed(now);
}

/**
 * Whether nobody is named for a change: the server has no record of it, or this page has only read
 * the new value.
 */
const isUnnamed = ({ conflict }: Unsaved) =>
  conflict !== null && !conflict.by && !conflict.destinations?.length && !conflict.beside?.length;

/** Where a secret would be sent, by what somebody else saved: my own changes are not named. */
function movedTo(unsaved: Unsaved, editor: ValueEditor): ChangedDestination[] {
  if (!isUnnamed(unsaved)) return unsaved.conflict?.destinations ?? [];
  return unsaved.destinations
    .filter(({ field }) => editor.draftOf(field) === undefined)
    .map(({ field: { key }, value }) => ({ key, value }));
}

/** The defaults that a change stores with it, so that a later change of them leaves it as it is. */
function KeptDefaults({ of }: { of: Unsaved['keeps'] }) {
  const words = useValueWords();
  const { keeps } = useReviewWords().settings;
  if (!of.length) return null;
  const title = keeps(of[0].field.defaultOf);
  return (
    <div className="mt-2">
      <p className="mb-1 text-[13px] leading-5 text-secondary">{title}</p>
      <Facts look="plain" label={title}>
        {of.map(({ field, value }) => (
          <Fact key={field.key} label={field.label}>
            {valueInWords(field, value, words)}
          </Fact>
        ))}
      </Facts>
    </div>
  );
}

/** What somebody else changed that the value was reviewed with, by its place in the settings. */
function ChangedBesides({ of, editor }: { of: Question['beside']; editor: ValueEditor }) {
  const words = useValueWords();
  const says = useReviewWords();
  return of?.map(({ value, by, at, ...place }) => {
    const field = editor.fieldOf(place);
    const name = field ? [...field.path, field.label].join(' › ') : place.key;
    const now = field ? valueInLine(field, value, words) : String(value);
    return (
      <p key={`${place.document}/${place.key}`}>{says.settings.destination(name, now, by, at)}</p>
    );
  });
}

/** Where a secret is sent, whether or not that was changed. */
function Destinations({ of }: { of: Unsaved['destinations'] }) {
  const words = useValueWords();
  const { goesWith } = useReviewWords().settings;
  if (!of.length) return null;
  const places = of.map(({ field, value }) => `${field.label} ${valueInLine(field, value, words)}`);
  return (
    <p className="mt-1 text-[13px] leading-5 text-secondary [overflow-wrap:anywhere]">
      {goesWith(words.list(places))}
    </p>
  );
}

/** What the question about a change by somebody else is called, says and offers. */
function questionInWords(unsaved: Unsaved, conflict: Question, editor: ValueEditor, said: Said) {
  const { field, saved, change } = unsaved;
  const { by, beside, defaults } = conflict;
  const { says } = said;
  const { settings } = says;
  // Without a record the server names every setting of the save, also one that nobody changed.
  const untold =
    isUnnamed(unsaved) && sameValue(conflict.value ?? valueWithout(field, saved), change.from);
  const destinations = movedTo(unsaved, editor);
  const moved = destinations.length > 0;
  const onlyMoved = moved && !by && !isUnnamed(unsaved);
  // The value itself is as it was, and it was reviewed with others that are not.
  const onlyBeside = !by && Boolean(beside?.length);
  const nameOf = () => {
    if (onlyMoved) return settings.whereSentChanged;
    if (untold) return settings.untoldOf;
    return onlyBeside ? settings.besideOf : says.changedOf;
  };
  const changed = () => {
    if (onlyMoved || onlyBeside) return null;
    return untold ? settings.untold : changeInWords(unsaved, conflict, said);
  };
  const answers = () => {
    if (moved) return [settings.sendItThere, settings.discardMine(field.label)];
    if (onlyBeside || (untold && defaults !== undefined)) {
      return [settings.saveWithThese, says.leaveOut(field.label)];
    }
    return [says.keepMine, by ? settings.keepOf(by) : says.keepTheirs];
  };
  const [mine, theirs] = answers();
  return { name: nameOf()(field.label), changed: changed(), destinations, mine, theirs };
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
  const { field, conflict } = unsaved;
  const words = useValueWords();
  const says = useReviewWords();
  const reading = useAction();
  if (!conflict) return null;
  const question = questionInWords(unsaved, conflict, editor, { words, says });
  const { destinations } = question;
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
      aria-label={question.name}
      className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg bg-status-warning-tint py-2 pl-3 pr-2 text-[13px] leading-5"
    >
      <div className="min-w-0 [overflow-wrap:anywhere]">
        {question.changed ? <p>{question.changed}</p> : null}
        {destinations.map((one) => {
          const at = unsaved.destinations.find(({ field: { key } }) => key === one.key);
          return at ? (
            <p key={one.key}>{destinationInWords(one, at.field, { words, says })}</p>
          ) : null;
        })}
        {destinations.length ? <p>{says.settings.sentThere(field.label)}</p> : null}
        <ChangedBesides of={conflict.beside} editor={editor} />
      </div>
      <span className="ml-auto flex flex-wrap justify-end gap-1.5">
        <Button data-answer="" held={reading.busy !== false} onClick={mine}>
          {question.mine}
        </Button>
        <Button busy={reading.busy !== false} onClick={() => void theirs()}>
          {question.theirs}
        </Button>
      </span>
    </div>
  );
}

/** What follows from a change, as far as it is known before it is saved. */
function Consequences({
  unsaved,
  editor,
  counts,
  onCounted,
}: {
  unsaved: Unsaved;
  editor: ValueEditor;
  counts: ConsequenceCounts;
  onCounted: (unsaved: Unsaved) => void;
}) {
  const { field, change, after } = unsaved;
  const { removedWarning } = useReviewWords().settings;
  const follows = hasConsequence(field, change, after) ? field.consequence : undefined;
  const Count = follows?.count ? counts[follows.count] : undefined;
  const chosen = field.choices?.find(({ value }) => value === after)?.consequence;
  const alone = change.to === null ? undefined : field.warn?.(after);
  const warning = field.warnInReview?.(editor.valueOf) ?? alone;
  return (
    <>
      {Count ? (
        <Warned>
          <Count change={change} after={after} onCounted={() => onCounted(unsaved)} />
        </Warned>
      ) : null}
      {follows?.text ? <Warned>{follows.text}</Warned> : null}
      {chosen && !sameValue(change.from, after) ? <Warned>{chosen}</Warned> : null}
      {field.kind === 'secret' && change.to === null ? <Warned>{removedWarning}</Warned> : null}
      {warning ? <Warned>{warning}</Warned> : null}
    </>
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
  const { field, refusal, needs, conflict } = unsaved;
  const says = useReviewWords();
  const applies = appliesInLine(field);
  return (
    <li className="border-b border-border/60 py-3 text-sm leading-5 last:border-b-0">
      <p className="text-xs leading-4 text-muted">{field.path.join(' › ')}</p>
      <div className="flex items-baseline gap-3">
        <h3 className="min-w-0 font-medium [overflow-wrap:anywhere]">{field.label}</h3>
        <span className="ml-auto shrink-0 text-xs text-muted">
          {applies && says.appliesTo(applies)}
        </span>
        <IconButton
          label={says.leaveOut(field.label)}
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
      <KeptDefaults of={unsaved.keeps} />
      <Consequences unsaved={unsaved} editor={editor} counts={counts} onCounted={onCounted} />
      {refusal ? (
        <ErrorText role="alert" className="mt-1 break-words text-[13px]">
          {refusal}
        </ErrorText>
      ) : null}
      {needs.length ? (
        <NeededSettings
          needs={needs}
          onGo={editor.goTo}
          className="mt-1 space-y-0.5 text-[13px] leading-5"
        />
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
  const { save, saving: busy } = useReviewWords();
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
        <span
          aria-hidden="true"
          data-saving={busy}
          className="invisible h-0 before:content-[attr(data-saving)]"
        />
        <span>{saving ? busy : save}</span>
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
  const words = useValueWords();
  const says = useReviewWords();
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
  const open = unsaved.some((one) => isRefused(one) || one.conflict !== null);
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
      title={says.title(unsaved.length)}
      closeLabel={words.closeReview}
      onClose={closeReview}
      busy={saving}
      initialFocus={
        unsaved.some(({ conflict }) => conflict) ? 'button[data-answer]' : 'button[data-save]'
      }
      size="xl"
      sheet
      lang={words.lang}
      footer={
        <>
          <kbd className="mr-auto rounded border border-border bg-surface-raised px-1.5 py-0.5 font-sans text-xs text-secondary max-[899px]:hidden">
            {apple ? '⌘ Enter' : 'Ctrl Enter'}
          </kbd>
          <Button look="ghost" held={saving} onClick={closeReview} className="max-[899px]:flex-1">
            {words.cancel}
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
        <FormField label={says.note} className="mt-1">
          <input
            type="text"
            value={note}
            maxLength={NOTE_LENGTH}
            placeholder={says.notePlaceholder}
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
