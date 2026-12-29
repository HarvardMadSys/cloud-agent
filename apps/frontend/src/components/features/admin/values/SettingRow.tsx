'use client';

import { memo, type KeyboardEvent, type ReactNode } from 'react';

import { ErrorText } from '@/components/ui/ErrorText';
import { isComposingText } from '@/lib/keyboardShortcuts';

import { SettingControl } from './SettingControl';
import { SettingInfo } from './SettingInfo';
import { SETTING_FIELD_ROW, SETTING_ROW_BOX } from './SettingRowsOutline';
import type { Saved, SettingField, SettingValue } from './types';
import { defaultInLine, idOf, isChange, valueInLine, valueInWords, valueWithout } from './words';

/** Switches and amounts take only their own width, so they stand beside the name on a phone too. */
const BESIDE = {
  row: 'grid-cols-[minmax(0,1fr)_auto] max-[899px]:gap-x-3',
  control: 'items-end max-[899px]:max-w-[188px]',
  controls: 'justify-end',
};
const UNDER = {
  row: SETTING_FIELD_ROW,
  control: 'items-end max-[899px]:items-start',
  controls: 'justify-end max-[899px]:justify-start',
};

const LINK =
  'ui-focus-ring rounded-sm font-medium text-accent hover:underline [@media(pointer:coarse)]:relative [@media(pointer:coarse)]:after:absolute [@media(pointer:coarse)]:after:-inset-3';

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

interface LineProps {
  field: SettingField;
  saved: Saved;
  unsaved: boolean;
  missing: boolean;
  onReset: () => void;
  onUndo: () => void;
}

/** The one thing there is to say under a name, if any. It never explains the setting. */
function lineUnder({ field, saved, unsaved, missing, onReset, onUndo }: LineProps): ReactNode {
  if (unsaved) {
    return (
      <>
        <span className="min-w-0 truncate font-medium text-status-info">
          Was {valueInLine(field, saved.value)}
        </span>
        <span aria-hidden="true">·</span>
        <button
          key="undo"
          type="button"
          aria-label={`Undo ${field.label}`}
          onClick={onUndo}
          className={`${LINK} shrink-0`}
        >
          Undo
        </button>
      </>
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
  if (missing) return 'Not set up';
  if (saved.everyServer !== undefined) {
    return (
      <>
        <span className="min-w-0 truncate">
          Every server: {valueInLine(field, saved.everyServer)}
        </span>
        <span aria-hidden="true">·</span>
        <button key="reset" type="button" onClick={onReset} className={`${LINK} shrink-0`}>
          Use here too
        </button>
      </>
    );
  }
  const usual = defaultInLine(field, saved.value);
  return usual && <span className="min-w-0 truncate">{usual}</span>;
}

export interface SettingRowProps {
  field: SettingField;
  /** What is saved, or whether it is set, for a secret. */
  value: SettingValue;
  /** What every server has, for a server that has a value of its own. */
  everyServer?: SettingValue;
  /** What is entered and not saved: null for the default, undefined for nothing. */
  draft?: SettingValue | null;
  /** Why the value is not accepted. */
  refusal?: string;
  /** Something does not work until it is set. */
  missing?: boolean;
  /** The id of the control, which a link to the setting goes to. */
  id: string;
  /** The setting's own address, to copy. */
  link?: string;
  onChange: (field: SettingField, value: SettingValue | null) => void;
  onUndo: (field: SettingField) => void;
  onHistory?: (field: SettingField) => void;
}

function useRow({ field, value, everyServer, draft, onChange, onUndo }: SettingRowProps) {
  const saved: Saved = { value, everyServer };
  const unsaved = draft !== undefined && isChange(field, saved, draft);
  const shown = draft === undefined ? value : (draft ?? valueWithout(field, saved));
  return {
    saved,
    unsaved,
    shown,
    change: (next: SettingValue | null) => onChange(field, next),
    undo: () => onUndo(field),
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

/** A value without a control. It can be reached by the address of its setting. */
function FixedValue({
  id,
  children,
  ...said
}: {
  id: string;
  'aria-describedby'?: string;
  children: string;
}) {
  return (
    <span
      {...said}
      id={id}
      role="group"
      aria-labelledby={`${id}-name`}
      tabIndex={-1}
      className="ui-focus-ring min-w-0 whitespace-pre-wrap rounded text-right [overflow-wrap:anywhere] max-[899px]:text-left"
    >
      {children}
    </span>
  );
}

/** The mark down the left of a row that is not saved. */
const UNSAVED =
  "before:absolute before:-left-3.5 before:bottom-2.5 before:top-2.5 before:w-0.5 before:rounded-full before:bg-status-info before:content-[''] max-[899px]:before:-left-2.5";

/** What is wrong with the value, under its control. One line of it takes the row's own padding. */
function Refusal({ id, children }: { id: string; children: string }) {
  return (
    <ErrorText
      id={id}
      role="alert"
      className="-mb-1 max-w-full break-words text-right text-xs leading-4 max-[899px]:mb-0"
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
  row: { field, link, refusal, onHistory },
  saved,
}: {
  id: string;
  line: ReactNode;
  onReset: () => void;
  row: SettingRowProps;
  saved: Saved;
}) {
  let place = '';
  if (field.kind === 'longText') place = 'self-start pt-1.5';
  // Where it stood before the refusal, however long that is.
  else if (refusal) place = `self-start max-[899px]:pt-0 ${line ? 'pt-0.5' : 'pt-2.5'}`;
  return (
    <div className={`min-w-0 ${place}`}>
      <div className="leading-5">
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
          onHistory={onHistory && (() => onHistory(field))}
          className="-ml-6 !align-top [@media(pointer:coarse)]:-ml-11"
        />
      </div>
      {line ? (
        <div
          id={`${id}-line`}
          className="flex min-w-0 items-baseline gap-1 text-xs leading-4 text-muted"
        >
          {line}
        </div>
      ) : null}
    </div>
  );
}

function Row(props: SettingRowProps) {
  const { field, refusal, missing = false, id, draft } = props;
  const { saved, unsaved, shown, change, undo, escape } = useRow(props);
  const reset = () => change(null);
  /** The link that was pressed goes with what it did. */
  const then = (action: () => void) => () => {
    action();
    document.getElementById(id)?.focus();
  };
  const line = lineUnder({
    field,
    saved,
    unsaved,
    missing,
    onReset: then(reset),
    onUndo: then(undo),
  });
  const warning = field.warn?.(shown) ?? null;
  const layout = field.kind === 'boolean' || field.kind === 'number' ? BESIDE : UNDER;
  const described = [line && `${id}-line`, warning && `${id}-warning`, refusal && `${id}-error`];
  const said = described.filter(Boolean).join(' ') || undefined;
  return (
    <div
      data-setting={idOf(field)}
      className={`relative text-sm ${SETTING_ROW_BOX} ${layout.row} ${unsaved ? UNSAVED : ''}`}
    >
      <RowName id={id} line={line} onReset={reset} row={props} saved={saved} />
      <div
        className={`flex min-w-0 flex-col ${refusal ? '-mt-1 max-[899px]:mt-0' : ''} ${layout.control}`}
      >
        <div
          onKeyDown={escape}
          className={`ui-quiet-fields flex w-full min-w-0 items-center gap-2 ${layout.controls}`}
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
              aria-invalid={refusal ? true : undefined}
            />
          ) : (
            <FixedValue id={id} aria-describedby={said}>
              {valueInWords(field, shown)}
            </FixedValue>
          )}
        </div>
        {refusal ? <Refusal id={`${id}-error`}>{refusal}</Refusal> : null}
      </div>
      {warning ? (
        <p
          id={`${id}-warning`}
          className="col-span-full mt-1 break-words text-right text-xs leading-4 text-status-warning max-[899px]:mt-0 max-[899px]:text-left"
        >
          {warning}
        </p>
      ) : null}
    </div>
  );
}

/**
 * One setting: its name, what is special about it now, and a control that can always be edited. It
 * does not know where its value is stored.
 */
export const SettingRow = memo(Row);
