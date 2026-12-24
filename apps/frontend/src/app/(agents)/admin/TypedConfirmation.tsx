'use client';
// The last step of an admin action that loses data for good: the administrator
// types a short exact phrase shown here before the red button enables. The
// caller supplies every word, in English on the English pages and in the
// administrator's language on People.
import { useId, useState, type FormEvent, type ReactNode } from 'react';

import { FormField } from '@/components/ui/FormField';

import { BUTTON, DANGER_BUTTON } from './shared';

export function TypedConfirmation({
  label,
  consequence,
  warning,
  prompt,
  phrase,
  confirm,
  cancel,
  busy = false,
  blocked = false,
  autoFocus = false,
  onConfirm,
  onCancel,
  children,
}: {
  /** The name of the panel, for assistive technology. */
  label: string;
  /** What the action does, or the question that asks for it. */
  consequence: ReactNode;
  /** That the data cannot be recovered. */
  warning: string;
  /** What to type, as the field's label. */
  prompt: string;
  /** The exact text to type, shown under the prompt to copy. */
  phrase: string;
  /** The red button: the verb and its object. */
  confirm: string;
  /** The way back; no such button when left out. */
  cancel?: string;
  busy?: boolean;
  /** Something else the action still waits for, such as a box to tick. */
  blocked?: boolean;
  /** Focus the field, for a panel that opens on a click. */
  autoFocus?: boolean;
  /** Called with what was typed, which is then the phrase. */
  onConfirm: (typed: string) => void;
  onCancel?: () => void;
  /** Anything to read or settle before typing, between the warning and the field. */
  children?: ReactNode;
}) {
  const id = useId();
  const [typed, setTyped] = useState('');
  const ready = typed.trim() === phrase && !blocked;
  function submit(event: FormEvent) {
    event.preventDefault();
    if (ready && !busy) onConfirm(typed.trim());
  }
  return (
    <form
      role="group"
      aria-label={label}
      aria-describedby={`${id}-consequence ${id}-warning`}
      className="space-y-3 border-t border-border pt-4"
      onSubmit={submit}
    >
      <p id={`${id}-consequence`} className="text-sm">
        {consequence}
      </p>
      <p id={`${id}-warning`} className="text-sm font-medium text-status-error">
        {warning}
      </p>
      {children}
      <FormField label={prompt}>
        {(control) => (
          <>
            <code
              id={`${id}-phrase`}
              className="block select-all break-all font-mono text-sm text-foreground"
            >
              {phrase}
            </code>
            <input
              {...control}
              className="ui-input w-full font-mono"
              aria-describedby={`${id}-phrase`}
              autoComplete="off"
              autoCapitalize="off"
              spellCheck={false}
              // A panel opened by the administrator's own click puts the field next.
              autoFocus={autoFocus}
              value={typed}
              disabled={busy}
              onChange={(event) => setTyped(event.target.value)}
            />
          </>
        )}
      </FormField>
      <div className="flex flex-wrap gap-2">
        <button
          type="submit"
          className={`${DANGER_BUTTON} ui-button-held`}
          disabled={!ready}
          aria-disabled={busy}
          aria-busy={busy}
        >
          {confirm}
        </button>
        {onCancel && cancel && (
          <button type="button" className={BUTTON} disabled={busy} onClick={onCancel}>
            {cancel}
          </button>
        )}
      </div>
    </form>
  );
}
