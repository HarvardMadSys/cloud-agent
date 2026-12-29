import { useId, useState, type FormEvent, type ReactNode } from 'react';

import { DialogFrame } from '@/components/ui/DialogFrame';

/** A dialog that takes something away: its button works once the `name` is typed. */
export function NameDialog({
  title,
  name,
  confirm,
  busy,
  blocked = false,
  children,
  after,
  onConfirm,
  onClose,
}: {
  title: string;
  name: string;
  /** The verb. */
  confirm: string;
  busy: boolean;
  /** Something else the action still waits for, such as a box to tick. */
  blocked?: boolean;
  /** What is lost, and any choice about it. */
  children: ReactNode;
  /** Under the field: why the last try was refused. */
  after?: ReactNode;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const id = useId();
  const [typed, setTyped] = useState('');
  const ready = typed.trim() === name && !blocked;
  function submit(event: FormEvent) {
    event.preventDefault();
    if (ready && !busy) onConfirm();
  }
  return (
    <DialogFrame
      size="lg"
      title={title}
      closeLabel="Close"
      onClose={onClose}
      busy={busy}
      initialFocus="input[data-name]"
      onSubmit={submit}
      lang="en"
      footer={
        <>
          <button
            type="button"
            className="ui-button ui-button-ghost ui-button-held"
            aria-disabled={busy}
            onClick={() => {
              if (!busy) onClose();
            }}
          >
            Cancel
          </button>
          <button
            type="submit"
            className="ui-button ui-button-danger ui-button-held"
            disabled={!ready}
            aria-disabled={busy}
            aria-busy={busy}
          >
            {confirm}
          </button>
        </>
      }
    >
      <div className="space-y-4 text-sm leading-6 text-secondary">
        {children}
        <div>
          <label htmlFor={id} className="block font-medium text-foreground">
            Type <b className="break-all font-semibold">{name}</b> to confirm
          </label>
          <input
            id={id}
            data-name=""
            className="ui-input mt-1.5 w-full"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            value={typed}
            readOnly={busy}
            onChange={(event) => setTyped(event.target.value)}
          />
        </div>
        {after}
      </div>
    </DialogFrame>
  );
}

/** A choice in such a dialog, its whole line within reach of a finger. */
export function DialogChoice({
  children,
  checked,
  busy,
  onChange,
}: {
  children: ReactNode;
  checked: boolean;
  busy: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <label className="flex items-start gap-2.5 text-foreground [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:py-2.5">
      <input
        type="checkbox"
        className="mt-1 h-4 w-4 shrink-0"
        checked={checked}
        disabled={busy}
        onChange={(event) => onChange(event.target.checked)}
      />
      <span>{children}</span>
    </label>
  );
}
