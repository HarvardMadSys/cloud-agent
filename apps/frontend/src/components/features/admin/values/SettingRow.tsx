'use client';

import Link from 'next/link';
import {
  isValidElement,
  memo,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from 'react';

import { ErrorText } from '@/components/ui/ErrorText';
import { ShowMore } from '@/components/ui/ShowMore';
import { isComposingText } from '@/lib/keyboardShortcuts';

import { NeededSettings } from './NeededSettings';
import { SettingControl } from './SettingControl';
import { SettingInfo } from './SettingInfo';
import { SETTING_FIELD_ROW, SETTING_ROW_BOX } from './SettingRowsOutline';
import type { Needed, Rollout, Saved, SettingField, SettingValue } from './types';
import { useValueWords, type ValueWords } from './valueWords';
import {
  defaultInLine,
  followsAll,
  idOf,
  isChange,
  isEmpty,
  sourceOf,
  valueInLine,
  valueInWords,
  valueNow,
  valueWithout,
} from './words';

/**
 * Switches and amounts take only their own width, so they stand beside the name on a phone too, and
 * at the top there: what is said under the name moves none of them. A refusal must not take the
 * name's: it wraps to the width of an amount with its unit, or to that of the fields of other rows
 * where there is room.
 */
const BESIDE = {
  row: 'grid-cols-[minmax(0,1fr)_auto] max-[899px]:gap-x-3',
  // For a finger as high as the control, so that a refusal under that moves nothing here.
  name: '[@media(pointer:coarse)]:flex [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:flex-col [@media(pointer:coarse)]:justify-center [@media(pointer:coarse)]:self-start [@media(pointer:coarse)]:!pt-0',
  control:
    'items-end max-[899px]:max-w-[212px] max-[899px]:self-start [@media(pointer:coarse)]:self-start',
  controls: 'justify-end',
  refusal: 'max-w-[220px] max-[899px]:max-w-[196px] xl:max-w-[320px]',
};
const UNDER = {
  row: SETTING_FIELD_ROW,
  name: 'max-[899px]:flex max-[899px]:flex-wrap max-[899px]:items-baseline max-[899px]:gap-x-3',
  control: 'items-end max-[899px]:items-start',
  controls: 'justify-end max-[899px]:justify-start',
  refusal: 'max-w-full max-[899px]:text-left',
};

/**
 * The word that does something in the line under a name. No row gets higher as a value is entered,
 * so a finger has the room there is for it: from the line, which the (i) of the name is over, down
 * to a field under it or to the edge of the row. Those are 24px or more.
 */
const LINK =
  'ui-focus-ring shrink-0 rounded-sm font-medium text-accent hover:underline [@media(pointer:coarse)]:relative [@media(pointer:coarse)]:after:absolute [@media(pointer:coarse)]:after:-inset-x-3 [@media(pointer:coarse)]:after:top-0 [@media(pointer:coarse)]:after:h-7';
/** The (i) of a name. For a finger it lies over the words under it. */
const INFO =
  '-ml-6 !align-top [@media(pointer:coarse)]:-ml-11 [@media(pointer:coarse)]:[&>button]:relative';
/** Over a link it ends at the line of that, 10px under the middle of the (i). */
const INFO_OVER_LINK = `${INFO} [@media(pointer:coarse)]:[&>button]:-top-1.5 [@media(pointer:coarse)]:[&>button]:h-8 [@media(pointer:coarse)]:[&>button]:pt-3`;
/** Alone beside a control it goes further up, off the edge of the row however long the name is. */
const INFO_ALONE = `${INFO} [@media(pointer:coarse)]:[&>button]:-top-1 [@media(pointer:coarse)]:[&>button]:pt-2`;

/** What the line says: in full beside an amount, and beside a field unless it is a long text. */
const IN_FULL = '[overflow-wrap:anywhere]';
const IN_ONE_LINE = `min-w-0 truncate max-[899px]:line-clamp-3 max-[899px]:whitespace-normal ${IN_FULL}`;

function Lock() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 16 16"
      className="mr-1.5 inline h-3 w-3 fill-none stroke-current align-[-0.1em]"
      strokeWidth={1.4}
    >
      <rect x="3" y="7" width="10" height="6.5" rx="1.5" />
      <path d="M5.2 7V5a2.8 2.8 0 0 1 5.6 0v2" />
    </svg>
  );
}

/** A line under a name that ends in the word that does something about it. */
function LineWithLink({
  children,
  does,
  label,
  onPress,
  over,
  tone = '',
}: {
  children: ReactNode;
  does: string;
  /** The word's name, where the word alone does not say what it is for. */
  label?: string;
  onPress: () => void;
  over: boolean;
  tone?: string;
}) {
  return (
    <>
      <span className={`${over ? IN_ONE_LINE : IN_FULL} ${tone}`}>{children}</span>
      {/* The dot stays with the words where the line wraps. */}
      {over ? ' ' : '\u00a0'}
      <span aria-hidden="true">·</span>{' '}
      <button type="button" aria-label={label} onClick={onPress} className={LINK}>
        {does}
      </button>
    </>
  );
}

interface LineProps {
  words: ValueWords;
  field: SettingField;
  saved: Saved;
  unsaved: boolean;
  missing: boolean;
  /** Whether a phone has the name, with this line, over the field. */
  over: boolean;
  onReset: () => void;
  onUndo: () => void;
  /** Where the value for all can be made this one's own. */
  onKeep?: () => void;
}

/** Where the default of a setting comes from while it is used, or else what it is. */
function besideDefault(
  field: SettingField,
  saved: Saved,
  words: ValueWords,
  over: boolean,
): ReactNode {
  if (saved.followsDefault && field.defaultOf && !isEmpty(field.default)) {
    return words.settings.followsDefault(field.defaultOf);
  }
  const usual = defaultInLine(field, saved.value, words);
  return usual && <span className={over ? IN_ONE_LINE : IN_FULL}>{usual}</span>;
}

/** The one thing there is to say under a name, if any. It never explains the setting. */
function lineUnder({
  words,
  field,
  saved,
  unsaved,
  missing,
  over,
  onReset,
  onUndo,
  onKeep,
}: LineProps): ReactNode {
  const { shared } = words;
  if (unsaved) {
    return (
      <LineWithLink
        key="undo"
        does={words.undo}
        label={words.undoOf(field.label)}
        onPress={onUndo}
        over={over}
        tone="font-medium text-status-info"
      >
        {words.was(valueInLine(field, valueNow(field, saved), words))}
        {followsAll(saved) ? shared.after : null}
      </LineWithLink>
    );
  }
  if (field.readOnly !== undefined) {
    return (
      <span>
        <Lock />
        {field.readOnly}
      </span>
    );
  }
  if (missing) return words.settings.notSetUp;
  const source = sourceOf(field, saved.value);
  if (source) return <span>{source}</span>;
  if (followsAll(saved)) {
    // Where 0 is no amount, none can be typed that says the same: a 0 over this one is no change.
    return onKeep && shared.followed && saved.value === 0 && field.zero ? (
      <LineWithLink key="keep" does={shared.keep} onPress={onKeep} over={over}>
        {shared.followed}
      </LineWithLink>
    ) : (
      shared.followed
    );
  }
  if (saved.everyServer !== undefined) {
    return (
      <LineWithLink key="reset" does={shared.useHereToo} onPress={onReset} over={over}>
        {shared.is(valueInLine(field, saved.everyServer, words))}
      </LineWithLink>
    );
  }
  return besideDefault(field, saved, words, over);
}

export interface SettingRowProps {
  field: SettingField;
  /** What is saved, or whether it is set, for a secret. */
  value: SettingValue;
  /** What every server has, for a setting of one server that has a value for all of them. */
  everyServer?: SettingValue;
  /** Whether this server has a value of its own in place of `everyServer`. */
  own?: boolean;
  /** What this server still uses, until it has taken up `value`. */
  inUse?: SettingValue;
  /** It has no value of its own, so it shows the default and changes with it. */
  followsDefault?: boolean;
  /** Why the stored value cannot be used. */
  problem?: string;
  /** The servers with a value of their own. The same array while they are the same. */
  ownOn?: Saved['ownOn'];
  /** The same object while it is the same. */
  rollout?: Rollout;
  /** What is entered and not saved: null for the default, undefined for nothing. */
  draft?: SettingValue | null;
  /** Why the value is not accepted. */
  refusal?: string;
  /** What the entered value needs from elsewhere, and the way to each. */
  needs?: Needed[];
  /** The saved secret that has to be entered again because of what is entered here. */
  secret?: SettingField;
  /** Brings another setting on screen. */
  onShow?: (field: SettingField) => void;
  /** Something does not work until it is set. */
  missing?: boolean;
  /** The id of the control, which a link to the setting goes to. */
  id: string;
  /** The setting's own address, to copy. */
  link?: string;
  /** Its address in the console, for a row that stands away from its page. */
  href?: string;
  /** The former name that a search found it by. */
  former?: string;
  onChange: (field: SettingField, value: SettingValue | null) => void;
  onUndo: (field: SettingField) => void;
  /** Makes what every server has the server's own value, for one that has none. */
  onKeep?: (field: SettingField) => void;
  onHistory?: (field: SettingField) => void;
  /** When it was changed last, and by whom. It is drawn as the (i) opens, and may read it then. */
  lastChange?: (field: SettingField) => ReactNode;
}

function useRow(row: SettingRowProps) {
  const { field, everyServer, own, inUse, followsDefault, problem, ownOn, rollout } = row;
  const { draft, onChange, onUndo, onKeep } = row;
  const value = valueNow(field, row);
  const saved: Saved = {
    value,
    everyServer,
    own,
    inUse,
    followsDefault,
    problem,
    ownOn,
    rollout,
  };
  const unsaved = draft !== undefined && isChange(field, saved, draft);
  const shown = draft === undefined ? value : (draft ?? valueWithout(field, saved));
  return {
    saved,
    unsaved,
    shown,
    change: (next: SettingValue | null) => onChange(field, next),
    undo: () => onUndo(field),
    keep:
      onKeep && followsAll(saved) && draft === undefined && field.readOnly === undefined
        ? () => onKeep(field)
        : undefined,
    /** Escape takes back what is entered, unless something open in the row wanted it. */
    escape: (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented || draft === undefined) return;
      if (isComposingText(event.nativeEvent)) return;
      event.preventDefault();
      event.stopPropagation();
      onUndo(field);
    },
  };
}

/**
 * A value without a control, the first lines of it where it is long. It can be reached by the
 * address of its setting.
 */
function FixedValue({
  id,
  children,
  ...said
}: {
  id: string;
  'aria-describedby'?: string;
  children: string;
}) {
  const { showAll, showLess } = useValueWords();
  const box = useRef<HTMLSpanElement>(null);
  const [open, setOpen] = useState(false);
  const [cut, setCut] = useState(false);
  useLayoutEffect(() => {
    const text = box.current;
    if (!text || open) return undefined;
    const measure = () => setCut(text.scrollHeight > text.clientHeight + 1);
    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(text);
    return () => observer.disconnect();
  }, [open, children]);
  return (
    <div className="flex min-w-0 flex-col items-end gap-1 max-[899px]:items-start">
      <span
        {...said}
        ref={box}
        id={id}
        role="group"
        aria-labelledby={`${id}-name`}
        tabIndex={-1}
        className={`ui-focus-ring min-w-0 whitespace-pre-wrap rounded [overflow-wrap:anywhere] max-[899px]:text-left ${cut ? '' : 'text-right'} ${open ? '' : 'line-clamp-3'}`}
      >
        {children}
      </span>
      {cut ? (
        <ShowMore open={open} controls={id} onClick={() => setOpen(!open)}>
          {open ? showLess : showAll}
        </ShowMore>
      ) : null}
    </div>
  );
}

/** The 44px that a finger gets around a switch go past the edge that the other controls end at. */
const SWITCH_EDGE = '[@media(pointer:coarse)]:-mr-1 [@media(pointer:coarse)]:w-auto';

/** The mark down the left of a row that is not saved. */
const UNSAVED =
  "before:absolute before:-left-3.5 before:bottom-2.5 before:top-2.5 before:w-0.5 before:rounded-full before:bg-status-info-mark before:content-[''] max-[899px]:before:-left-2.5";

/** A finger presses it from the name down to the field or to the edge of the row. */
const PLACE_LINK =
  'ui-focus-ring rounded-sm hover:text-foreground hover:underline [@media(pointer:coarse)]:relative [@media(pointer:coarse)]:inline-block [@media(pointer:coarse)]:after:absolute [@media(pointer:coarse)]:after:inset-x-0 [@media(pointer:coarse)]:after:-bottom-5 [@media(pointer:coarse)]:after:-top-2';
/** Off the link of the line: under it, or over it where a phone has the field under both. */
const PLACE_OVER_LINK = `${PLACE_LINK} [@media(pointer:coarse)]:after:!-bottom-2`;
const PLACE_UNDER_LINK = `${PLACE_OVER_LINK} [@media(pointer:coarse)]:max-[899px]:after:!-bottom-5 [@media(pointer:coarse)]:max-[899px]:after:!top-0`;

/** Where a found setting stands, which leads there, and the name it was found by. */
function RowPlace({
  id,
  row,
  over,
  linked,
}: {
  id: string;
  row: SettingRowProps;
  over: boolean;
  /** The line of the row has a link too. */
  linked: boolean;
}) {
  const { field, href, former } = row;
  const { formerly } = useValueWords().settings;
  if (!href) return null;
  return (
    <div
      id={`${id}-place`}
      className={`text-xs leading-4 text-muted [overflow-wrap:anywhere] [@media(pointer:coarse)]:py-2 ${over ? 'max-[899px]:order-last max-[899px]:basis-full [@media(pointer:coarse)]:max-[899px]:pt-3' : ''}`}
    >
      <Link
        href={href}
        prefetch={false}
        className={linked ? (over ? PLACE_UNDER_LINK : PLACE_OVER_LINK) : PLACE_LINK}
      >
        {field.path.join(' › ')}
      </Link>
      {former ? formerly(former) : null}
    </div>
  );
}

/** What is wrong with the value, under its control. One line of it takes the row's own padding. */
function Refusal({ id, className, children }: { id: string; className: string; children: string }) {
  return (
    <ErrorText
      id={id}
      role="alert"
      className={`-mb-1 text-balance break-words text-right text-xs leading-4 max-[899px]:mb-0 ${className}`}
    >
      {children}
    </ErrorText>
  );
}

/** The name with its (i), and the one line there may be under it. */
function RowName({
  id,
  line,
  onReset,
  onKeep,
  row,
  refused,
  saved,
  over,
}: {
  id: string;
  line: ReactNode;
  onReset: () => void;
  onKeep?: () => void;
  row: SettingRowProps;
  /** A refusal stands under the control, beside the name. */
  refused: boolean;
  saved: Saved;
  /** On a phone the name stands over the field, and the line beside it: it adds no height. */
  over: boolean;
}) {
  const { field, link, onHistory, lastChange } = row;
  // There is a word in the line that does something.
  const linked = isValidElement(line) && line.type === LineWithLink;
  let place = '';
  if (field.kind === 'longText') place = 'self-start pt-1.5';
  // Where it stood before the refusal, however long that is.
  else if (refused) place = `self-start max-[899px]:pt-0 ${line ? 'pt-0.5' : 'pt-2.5'}`;
  let info = INFO;
  if (linked || row.href) info = INFO_OVER_LINK;
  else if (!over && !line) info = INFO_ALONE;
  return (
    <div className={`min-w-0 ${place} ${over ? UNDER.name : BESIDE.name}`}>
      <div className={`leading-5 ${over ? 'max-[899px]:max-w-[65%] max-[899px]:flex-none' : ''}`}>
        {/* The padding is the icon's room, so that it never stands on a line by itself. */}
        <label
          id={`${id}-name`}
          htmlFor={field.readOnly === undefined ? id : undefined}
          className="pr-[26px] font-medium [overflow-wrap:anywhere] [@media(pointer:coarse)]:pr-9"
        >
          {field.label}
        </label>
        <SettingInfo
          field={field}
          saved={saved}
          link={link}
          onReset={onReset}
          onKeep={onKeep}
          onHistory={onHistory && (() => onHistory(field))}
          lastChange={lastChange?.(field)}
          className={info}
        />
      </div>
      <RowPlace id={id} row={row} over={over} linked={linked} />
      {line ? (
        <div
          id={`${id}-line`}
          className={`min-w-0 text-xs leading-4 text-muted ${over ? 'flex items-baseline gap-1' : ''}`}
        >
          {line}
        </div>
      ) : null}
    </div>
  );
}

/** What to know about the stored value, unless a refusal says it, or about the entered one. */
function warningAt(
  { field, refusal }: SettingRowProps,
  { problem }: Saved,
  unsaved: boolean,
  shown: SettingValue,
) {
  if (!unsaved && problem !== undefined) return refusal?.startsWith(problem) ? null : problem;
  return field.warn?.(shown) ?? null;
}

/** What a switch needs before it can be on, said quietly while it is off. */
const neededFirst = ({ needs }: SettingField, { value }: Saved, shown: SettingValue) =>
  needs?.length && value === false && shown === false ? needs : undefined;

/** The ids of what there is to say of a control. */
const describedBy = (id: string, parts: Record<string, unknown>) =>
  Object.keys(parts)
    .filter((part) => parts[part])
    .map((part) => `${id}-${part}`)
    .join(' ') || undefined;

/** What there is to say of the value over the whole width of the row. */
function UnderRow({
  id,
  refusal,
  needs,
  quiet,
  onShow,
  warning,
  note,
}: Pick<SettingRowProps, 'id' | 'refusal' | 'needs' | 'onShow'> & {
  /** What a switch needs that nobody has tried to turn on yet. */
  quiet: boolean;
  warning: string | null;
  note?: string | null;
}) {
  return (
    <>
      {refusal ? (
        <Refusal id={`${id}-error`} className="col-span-full max-[899px]:text-left">
          {refusal}
        </Refusal>
      ) : null}
      {needs ? (
        <NeededSettings
          id={`${id}-needs`}
          needs={needs}
          quiet={quiet}
          onGo={onShow}
          className="col-span-full mt-1.5 justify-self-end text-left text-xs leading-4 max-[899px]:justify-self-start [@media(pointer:coarse)]:mt-3"
        />
      ) : null}
      {warning ? (
        <p
          id={`${id}-warning`}
          className="col-span-full mt-1 break-words text-right text-xs leading-4 text-status-warning max-[899px]:mt-0 max-[899px]:text-left"
        >
          {warning}
        </p>
      ) : null}
      {note ? (
        <p
          id={`${id}-note`}
          className="col-span-full mt-1 break-words text-right text-xs leading-4 text-muted max-[899px]:mt-0 max-[899px]:text-left"
        >
          {note}
        </p>
      ) : null}
    </>
  );
}

/** At an address that a saved secret goes to: the secret has to be entered again, further away. */
function SecretAgain({ id, secret, onShow }: Pick<SettingRowProps, 'id' | 'secret' | 'onShow'>) {
  const { settings } = useValueWords();
  if (!secret) return null;
  return (
    <p
      id={`${id}-secret`}
      className="col-span-full mt-1 text-right text-xs leading-4 max-[899px]:mt-0 max-[899px]:text-left"
    >
      <button type="button" onClick={() => onShow?.(secret)} className={LINK}>
        {settings.enterAgain(secret.label)}
      </button>
    </p>
  );
}

function Row(props: SettingRowProps) {
  const { field, refusal, missing = false, id, draft, secret, onShow } = props;
  const words = useValueWords();
  const { saved, unsaved, shown, change, undo, keep, escape } = useRow(props);
  const reset = () => change(null);
  /** The link that was pressed goes with what it did. */
  const then = (action: () => void) => () => {
    action();
    document.getElementById(id)?.focus();
  };
  const warning = warningAt(props, saved, unsaved, shown);
  const needs = props.needs ?? neededFirst(field, saved, shown);
  const note = field.note?.(shown);
  const layout = field.kind === 'boolean' || field.kind === 'number' ? BESIDE : UNDER;
  const over = layout === UNDER;
  // A switch is too narrow for one under it.
  const refused = refusal !== undefined && refusal !== '' && field.kind !== 'boolean';
  const line = lineUnder({
    words,
    field,
    saved,
    unsaved,
    missing,
    over,
    onReset: then(reset),
    onUndo: then(undo),
    onKeep: keep && then(keep),
  });
  const said = describedBy(id, {
    place: props.href,
    line,
    warning,
    note,
    error: refusal,
    needs,
    secret,
  });
  return (
    <div
      data-setting={idOf(field)}
      className={`relative text-sm ${SETTING_ROW_BOX} ${layout.row} ${unsaved ? UNSAVED : ''}`}
    >
      <RowName
        id={id}
        line={line}
        onReset={reset}
        onKeep={keep}
        row={props}
        refused={refused}
        saved={saved}
        over={over}
      />
      <div
        className={`flex min-w-0 flex-col ${refused ? '-mt-1 max-[899px]:mt-0' : ''} ${layout.control}`}
      >
        <div
          onKeyDown={escape}
          className={`ui-quiet-fields flex w-full min-w-0 items-center gap-2 ${layout.controls} ${field.kind === 'boolean' ? SWITCH_EDGE : ''}`}
        >
          {field.readOnly === undefined ? (
            <SettingControl
              field={field}
              value={shown}
              saved={saved.value}
              draft={draft}
              onChange={change}
              onUndo={undo}
              id={id}
              aria-describedby={said}
              aria-invalid={refusal || props.needs ? true : undefined}
            />
          ) : (
            <FixedValue id={id} aria-describedby={said}>
              {valueInWords(field, shown, words)}
            </FixedValue>
          )}
        </div>
        {refused ? (
          <Refusal id={`${id}-error`} className={layout.refusal}>
            {refusal}
          </Refusal>
        ) : null}
      </div>
      <UnderRow
        id={id}
        refusal={refused ? undefined : refusal}
        needs={needs}
        quiet={!props.needs}
        onShow={onShow}
        warning={warning}
        note={note}
      />
      <SecretAgain id={id} secret={secret} onShow={onShow} />
    </div>
  );
}

/**
 * One setting: its name, what is special about it now, and a control that can always be edited. It
 * does not know where its value is stored.
 */
export const SettingRow = memo(Row);
