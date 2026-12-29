import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';

import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { FormField } from '@/components/ui/FormField';

/** A dialog that takes something away: its button works once the `name` is typed. */
export function NameDialog({
  title,
  name,
  confirm,
  busy,
  blocked = false,
  held = false,
  times = 0,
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
  /** What it is about is still being read. */
  held?: boolean;
  /** Asks for the name again when it goes up. */
  times?: number;
  /** What is lost, and any choice about it. */
  children: ReactNode;
  /** Under the field: why the last try was refused. */
  after?: ReactNode;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const [typed, setTyped] = useState('');
  const [answered, setAnswered] = useState(times);
  if (answered !== times) {
    setAnswered(times);
    setTyped('');
  }
  const field = useRef<HTMLInputElement>(null);
  // The button that may have had the focus is off until the name is typed.
  useEffect(() => {
    if (times > 0) field.current?.focus();
  }, [times]);
  const ready = typed.trim() === name && !blocked;
  function submit(event: FormEvent) {
    event.preventDefault();
    if (ready && !busy && !held) onConfirm();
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
          <Button look="ghost" held={busy} onClick={onClose}>
            Cancel
          </Button>
          <Button look="danger" type="submit" disabled={!ready} busy={busy} held={held}>
            {confirm}
          </Button>
        </>
      }
    >
      <div className="space-y-4 text-sm leading-6 text-secondary">
        {children}
        <FormField
          label={
            <>
              Type <b className="break-all font-semibold">{name}</b> to confirm
            </>
          }
        >
          <input
            ref={field}
            data-name=""
            className="ui-input w-full"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            value={typed}
            readOnly={busy}
            onChange={(event) => setTyped(event.target.value)}
          />
        </FormField>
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
