'use client';

import {
  useEffect,
  useLayoutEffect,
  useRef,
  type ClipboardEvent,
  type ComponentProps,
  type Ref,
} from 'react';

import { AmountField } from '@/components/ui/AmountField';
import { Button } from '@/components/ui/Button';
import type { ChoiceListField } from '@/components/ui/ChoiceListField';
import { ListField } from '@/components/ui/ListField';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { Select } from '@/components/ui/Select';
import { Switch } from '@/components/ui/Switch';
import { onDemand } from '@/lib/onDemand';

import type { SettingField, SettingValue } from './types';
import { useValueWords } from './valueWords';
import { valueInWords } from './words';

export interface ControlProps {
  field: SettingField;
  /** What the page shows: what is entered, else what is saved. */
  value: SettingValue;
  saved: SettingValue;
  /** What is entered, undefined where nothing is. */
  draft: SettingValue | null | undefined;
  onChange: (value: SettingValue | null) => void;
  onUndo: () => void;
  id: string;
  'aria-describedby'?: string;
  'aria-invalid'?: boolean;
}

/**
 * A text on one line. A text with several lines, which a field of one line would run together, gets
 * the field that keeps them: a private key is pasted into the same place as a password.
 */
function TextControl({
  field,
  value,
  onChange,
  ...input
}: Omit<ControlProps, 'value' | 'saved' | 'draft' | 'onUndo'> & { value: string }) {
  const words = useValueWords();
  const secret = field.kind === 'secret';
  const long = field.kind === 'longText' || value.includes('\n');
  const box = useRef<HTMLInputElement | HTMLTextAreaElement>(null);
  const caret = useRef<number | null>(null);
  useLayoutEffect(() => {
    const at = caret.current;
    if (at === null) return;
    caret.current = null;
    box.current?.focus();
    box.current?.setSelectionRange(at, at);
  });

  const pasting = (event: ClipboardEvent<HTMLInputElement>) => {
    const text = event.clipboardData.getData('text').replace(/\r\n?/g, '\n').replace(/\n+$/, '');
    if (!text.includes('\n')) return;
    event.preventDefault();
    const { selectionStart, selectionEnd } = event.currentTarget;
    const before = value.slice(0, selectionStart ?? value.length);
    onChange(`${before}${text}${value.slice(selectionEnd ?? value.length)}`);
    caret.current = before.length + text.length;
  };

  const shared = {
    ...input,
    value,
    spellCheck: false,
    autoComplete: secret ? 'new-password' : 'off',
    placeholder: secret ? words.settings.newValue : (field.given?.value ?? words.notSet),
  };
  if (long) {
    return (
      <textarea
        {...shared}
        ref={box as Ref<HTMLTextAreaElement>}
        rows={3}
        onChange={(event) => onChange(event.target.value)}
        className="ui-input w-full"
      />
    );
  }
  return (
    <input
      {...shared}
      ref={box as Ref<HTMLInputElement>}
      type={secret ? 'password' : 'text'}
      onChange={(event) => onChange(event.target.value)}
      onPaste={pasting}
      className="ui-input w-full min-w-0"
    />
  );
}

/** 32 random bytes, as 64 hexadecimal digits. */
const randomKey = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(32)), (byte) =>
    byte.toString(16).padStart(2, '0'),
  ).join('');

/** Says whether it is set. Its field opens on a press, and its value is never shown. */
function SecretControl(props: Omit<ControlProps, 'saved'>) {
  const { field, value, draft, onChange, onUndo, id, ...said } = props;
  const words = useValueWords();
  const { add, addOf, replace, replaceOf, create, createOf } = words.settings;
  const open = typeof draft === 'string';
  const pressed = useRef(false);
  const wasOpen = useRef(open);
  useEffect(() => {
    const closed = wasOpen.current && !open;
    wasOpen.current = open;
    // The field took the focus with it, or takes it from the button that opened it.
    const lost = closed && document.activeElement === document.body;
    if (pressed.current || lost) document.getElementById(id)?.focus();
    pressed.current = false;
  }, [open, id]);

  if (open) {
    return (
      <>
        <TextControl {...said} field={field} id={id} value={draft} onChange={onChange} />
        <Button look="ghost" onClick={onUndo} className="shrink-0">
          {words.cancel}
        </Button>
      </>
    );
  }
  const set = value === true;
  /** Whether one is used: the deployment may have it. */
  const used = set || field.given !== undefined;
  return (
    <>
      <span className={`text-sm ${used ? 'text-foreground' : 'text-muted'}`}>
        {valueInWords(field, set, words)}
      </span>
      {field.creates && !used ? (
        <Button
          aria-label={createOf(field.label)}
          aria-describedby={said['aria-describedby']}
          onClick={() => {
            pressed.current = true;
            onChange(randomKey());
          }}
          className="shrink-0"
        >
          {create}
        </Button>
      ) : null}
      <Button
        id={id}
        aria-label={(used ? replaceOf : addOf)(field.label)}
        aria-describedby={said['aria-describedby']}
        onClick={() => {
          pressed.current = true;
          onChange('');
        }}
        className="shrink-0"
      >
        {used ? replace : add}
      </Button>
    </>
  );
}

/** A saved value outside the choices stays one of them, since saving it was once possible. */
function choicesWith({ choices = [] }: SettingField, saved: string, notSet: string) {
  if (choices.some(({ value }) => value === saved)) return choices;
  return [...choices, { value: saved, label: saved || notSet }];
}

type ValueControlProps = Omit<ControlProps, 'draft' | 'onUndo' | 'saved'>;

function SwitchControl({ field, value, onChange, id, ...said }: ValueControlProps) {
  return (
    <Switch
      id={id}
      aria-label={field.label}
      aria-describedby={said['aria-describedby']}
      checked={value === true}
      onChange={onChange}
    />
  );
}

function ChoiceControl({
  field,
  value,
  saved,
  onChange,
  ...props
}: ValueControlProps & Pick<ControlProps, 'saved'>) {
  const { notSet } = useValueWords();
  return (
    <Select
      {...props}
      value={String(value)}
      options={choicesWith(field, String(saved), notSet)}
      onValueChange={onChange}
      className="ui-input w-full min-w-0"
    />
  );
}

function NumberControl({ field, value, onChange, ...props }: ValueControlProps) {
  return (
    <AmountField
      {...props}
      label={field.label}
      value={typeof value === 'number' ? value : null}
      unit={field.unit}
      whole={field.integer}
      zero={field.zero}
      minimum={field.minimum}
      maximum={field.maximum}
      // An emptied field has no number to save yet, and its row says so, unless it needs none.
      onChange={(next) => onChange(next ?? (field.unset === undefined ? Number.NaN : null))}
    />
  );
}

/** Few settings are a list of choices: a page that has one brings this with `provide`. */
export const ChoiceList = onDemand<ComponentProps<typeof ChoiceListField>>(
  async () => (await import('@/components/ui/ChoiceListField')).ChoiceListField,
  (_, waiting) => <PartWaiting {...waiting} />,
);

function EntriesControl({ field, value, onChange, ...props }: ValueControlProps) {
  const { notSet, settings } = useValueWords();
  const entries = Array.isArray(value) ? value : [];
  const { choices, most } = field;
  if (choices) {
    return (
      <ChoiceList
        {...props}
        label={field.label}
        ordered={field.ordered}
        entries={entries}
        choices={choices}
        most={most}
        onChange={onChange}
      />
    );
  }
  return (
    <ListField
      {...props}
      label={field.label}
      ordered={field.ordered}
      entries={entries}
      placeholder={entries.length ? settings.addEntry : notSet}
      onChange={onChange}
    />
  );
}

const CONTROLS = {
  boolean: SwitchControl,
  number: NumberControl,
  list: EntriesControl,
};

/** The control of a setting, by what kind of value it holds. */
export function SettingControl({ draft, onUndo, saved, ...props }: ControlProps) {
  const { field, value } = props;
  if (field.kind === 'secret') return <SecretControl {...props} draft={draft} onUndo={onUndo} />;
  if (field.kind === 'choice') return <ChoiceControl {...props} saved={saved} />;
  if (field.kind === 'text' || field.kind === 'longText') {
    return <TextControl {...props} value={String(value)} />;
  }
  const Control = CONTROLS[field.kind];
  return <Control {...props} />;
}
