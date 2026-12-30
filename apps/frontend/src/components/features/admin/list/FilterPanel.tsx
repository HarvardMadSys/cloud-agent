'use client';

import {
  Fragment,
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent,
  type RefObject,
} from 'react';
import { createPortal } from 'react-dom';
import {
  pageLanguage,
  popoverContainer,
  useAnchoredPopover,
} from '@/components/ui/anchoredPopover';
import { Button } from '@/components/ui/Button';
import { AppliedFilter } from '@/components/ui/FilterChip';
import { FilterIcon } from '@/components/ui/icons';
import { SCROLL_AREA } from '@/components/ui/ScrollArea';
import { useDismissOutside } from '@/components/ui/useDismissOutside';
import { MODAL_POPUP } from '@/components/ui/useModalDialog';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import type { ListFilter } from './listFilters';
import { FOLDS } from './listFolds';
import { focusLost } from './listFocus';
import { useListWords } from './listWords';

/** The controls Tab stops at, without those of a menu that is open over them. */
function stops(panel: HTMLElement): HTMLElement[] {
  return [
    ...panel.querySelectorAll<HTMLElement>('button, input, select, textarea, a[href]'),
  ].filter(
    (control) =>
      control.tabIndex >= 0 &&
      !control.matches(':disabled') &&
      !control.closest(`[${MODAL_POPUP}]`),
  );
}

/** Everything that narrows or orders the list besides its search and its views, behind a button. */
export function FilterButton({
  filters,
  buttonRef: trigger,
}: {
  filters: ListFilter[];
  buttonRef: RefObject<HTMLButtonElement>;
}) {
  const words = useListWords();
  const [open, setOpen] = useState(false);
  const id = useId();
  const panel = useRef<HTMLDivElement>(null);
  const style = useAnchoredPopover(open, trigger, panel, {
    width: 300,
    maxHeight: 600,
    preferredHeight: 420,
  });
  // A hidden element cannot take focus, so wait for the placement.
  const placed = open && style.visibility === 'visible';
  useEffect(() => {
    if (placed) panel.current?.focus({ preventScroll: true });
  }, [placed]);
  const close = () => setOpen(false);
  useDismissOutside(open, [panel, trigger], close);
  useTopLayerEscape(open, close, trigger);

  const fields = filters.filter((filter) => filter.field);
  const on = fields.filter((filter) => filter.applied !== null).length;
  const label = fields.some((filter) => filter.sorts) ? words.sortAndFilter : words.filter;

  /** It stands at the end of the document, so Tab goes from its ends back to the button. */
  function leave(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'Tab' || event.defaultPrevented) return;
    const controls = stops(event.currentTarget);
    const end = event.shiftKey ? controls[0] : controls.at(-1);
    const focused = document.activeElement;
    if (focused !== end && !(event.shiftKey && focused === event.currentTarget)) return;
    event.preventDefault();
    close();
    trigger.current?.focus();
  }

  const container = open ? popoverContainer(trigger.current) : null;
  return (
    <>
      <Button
        ref={trigger}
        look="ghost"
        size="sm"
        aria-label={on ? `${label} ${on}` : label}
        title={label}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen((shown) => !shown)}
        className={`min-w-8 !px-2.5 [@media(pointer:coarse)]:min-w-11 ${on || open ? '!text-foreground' : ''}`}
      >
        <FilterIcon size={14} />
        <span className={FOLDS.narrow}>{label}</span>
        {on ? <span className="tabular-nums">{on}</span> : null}
      </Button>
      {container &&
        createPortal(
          <div
            ref={panel}
            id={id}
            role="dialog"
            aria-label={label}
            data-popover-host=""
            lang={pageLanguage(trigger.current)}
            tabIndex={-1}
            style={style}
            onKeyDown={leave}
            className={`ui-pop z-[100] flex flex-col gap-3 rounded-xl border border-border bg-surface-raised p-3.5 text-sm text-foreground shadow-card outline-none ${SCROLL_AREA}`}
          >
            {fields.map((filter) => (
              <Fragment key={filter.key}>{filter.field}</Fragment>
            ))}
          </div>,
          container,
        )}
    </>
  );
}

/**
 * What the list is held to, each with the button that ends it. That button goes with its filter:
 * the focus goes on to the next one, else to the one before.
 */
export function AppliedFilters({
  filters,
  searching = false,
  onClear,
  onEmptied,
}: {
  filters: ListFilter[];
  /** The list is held to a search too, which `onClear` ends with the filters. */
  searching?: boolean;
  onClear?: () => void;
  /** Takes the focus once a button here has ended the last of them. */
  onEmptied: () => void;
}) {
  const words = useListWords();
  const applied = filters.filter((filter) => filter.applied !== null);
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);
  /** Where the button stood that was pressed, until what it ends is gone. */
  const pressed = useRef<number | null>(null);
  const shown = applied.map(({ key }) => key).join('\n');
  const emptied = useRef(onEmptied);
  useEffect(() => {
    emptied.current = onEmptied;
  });
  useEffect(() => {
    const at = pressed.current;
    pressed.current = null;
    if (at === null || !focusLost()) return;
    const left = buttons.current.filter((button) => button !== null);
    if (left.length) left[Math.min(at, left.length - 1)].focus();
    else emptied.current();
  }, [shown]);
  if (!applied.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-2">
      {applied.map((filter, at) => (
        <AppliedFilter
          key={filter.key}
          ref={(button) => {
            buttons.current[at] = button;
          }}
          label={filter.label}
          title={typeof filter.applied === 'string' ? filter.applied : undefined}
          pending={filter.pending}
          removeLabel={words.removeFilter(filter.label)}
          onRemove={() => {
            pressed.current = at;
            filter.clear();
          }}
        >
          {filter.applied}
        </AppliedFilter>
      ))}
      {onClear && applied.length + Number(searching) > 1 ? (
        <Button
          look="ghost"
          size="sm"
          onClick={() => {
            pressed.current = 0;
            onClear();
          }}
          className="!px-2"
        >
          {words.clearFilters}
        </Button>
      ) : null}
    </div>
  );
}
