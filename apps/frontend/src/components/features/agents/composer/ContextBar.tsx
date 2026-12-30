'use client';

import { useEffect, useMemo, useRef, type RefObject } from 'react';
import { useT } from '@/components/providers';
import { CloseIcon } from '@/components/ui/icons';
import { useAddedFade } from '@/components/features/agents/useArrivals';

export interface ContextChip {
  key: string;
  kind: string;
  value?: string;
  title?: string;
  onOpen?: () => void;
  /** Takes it off the message, where the composer can. */
  onRemove?: () => void;
  /** It cannot be removed while it is being changed. */
  busy?: boolean;
}

function ChipText({ chip }: { chip: ContextChip }) {
  return (
    <>
      <span className="shrink-0 text-muted">{chip.kind}</span>{' '}
      {chip.value ? <span className="truncate text-foreground">{chip.value}</span> : null}
    </>
  );
}

/** A phone's chip is drawn 32px high; a finger has the whole line, 44px. */
const PHONE_REACH =
  "phone:relative phone:before:absolute phone:before:inset-x-0 phone:before:-inset-y-1.5 phone:before:content-['']";
const TEXT = 'inline-flex min-w-0 items-center gap-1.5 px-2';

/**
 * What is selected for the message besides its text, in one line of chips that scrolls sideways.
 */
export function ContextBar({
  chips,
  disabled = false,
  hidden = false,
  returnFocus,
}: {
  chips: ContextChip[];
  disabled?: boolean;
  /** The composer rests as one line, with no room for this one. */
  hidden?: boolean;
  /** The message box, which takes focus when the last removable chip goes. */
  returnFocus: RefObject<HTMLElement>;
}) {
  const t = useT();
  const list = useRef<HTMLUListElement>(null);
  // The chip whose Remove was pressed, until it is gone. Its button held focus, and with focus on
  // the page the next Escape would stop a running task.
  const removed = useRef<{ key: string; index: number } | null>(null);
  useEffect(() => {
    const at = removed.current;
    if (!at || chips.some((chip) => chip.key === at.key)) return;
    removed.current = null;
    const active = document.activeElement;
    if (active && active !== document.body && active.isConnected) return;
    const buttons = list.current?.querySelectorAll<HTMLButtonElement>('[data-context-remove]');
    const next = buttons?.length ? buttons[Math.min(at.index, buttons.length - 1)] : null;
    (next ?? returnFocus.current)?.focus();
  }, [chips, returnFocus]);
  // A chip added to a bar already drawn fades in; one taken away just goes.
  const keys = useMemo(() => chips.map((chip) => chip.key), [chips]);
  useAddedFade(list, 'data-chip-key', keys);
  if (chips.length === 0) return null;
  const removable = chips.filter((chip) => chip.onRemove);
  return (
    <ul
      ref={list}
      hidden={hidden}
      aria-label={t('contextBar.label')}
      className={`${hidden ? 'hidden' : 'flex'} gap-1.5 overflow-x-auto px-3 py-1 text-[12px] phone:px-1.5 phone:py-1.5 phone:text-[13px] [scrollbar-width:none]`}
    >
      {chips.map((chip) => (
        <li
          key={chip.key}
          data-chip-key={chip.key}
          className="inline-flex h-6 max-w-[14rem] shrink-0 items-center rounded-md border border-border bg-surface-muted [@media(pointer:coarse)]:h-11 phone:!h-8 phone:rounded-full"
        >
          {chip.onOpen ? (
            <button
              type="button"
              title={chip.title}
              disabled={disabled}
              onClick={chip.onOpen}
              className={`ui-focus-ring ui-press-wide ${PHONE_REACH} h-full rounded-md ready:hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50 ${TEXT}`}
            >
              <ChipText chip={chip} />
            </button>
          ) : (
            <span title={chip.title} className={TEXT}>
              <ChipText chip={chip} />
            </span>
          )}
          {chip.onRemove ? (
            <button
              type="button"
              disabled={disabled}
              // Not `disabled` while it is being removed: that would drop focus.
              aria-disabled={chip.busy || undefined}
              aria-label={t('attach.remove', { name: chip.value ?? chip.kind })}
              data-context-remove=""
              onClick={() => {
                if (chip.busy) return;
                removed.current = { key: chip.key, index: removable.indexOf(chip) };
                chip.onRemove?.();
              }}
              className={`ui-focus-ring inline-flex h-full w-6 shrink-0 items-center justify-center rounded-md text-muted ui-press ready:hover:text-foreground disabled:opacity-50 ui-button-held ${PHONE_REACH} [@media(pointer:coarse)]:w-11`}
            >
              <CloseIcon size={12} />
            </button>
          ) : null}
        </li>
      ))}
    </ul>
  );
}
