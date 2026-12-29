'use client';

import { PopupChevron } from '@/components/ui/PopupChevron';
import { useId, useRef, useState, type KeyboardEvent } from 'react';
import { createPortal } from 'react-dom';
import { popoverContainer, useAnchoredPopover } from '@/components/ui/anchoredPopover';
import { useDismissOutside } from '@/components/ui/useDismissOutside';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import { MENU_LABEL, MENU_POSITIONED, MENU_SURFACE } from '@/components/ui/menuStyles';
import type { PickerListProps } from './PickerList';
import { describedBy, PickerList, useFocusOnArrival, usePopupPart } from './popupParts';
import { useComposerPlacement } from './composerFrame';
import { TOOLBAR_CONTROL } from './composerMenuStyles';

/** The menu is wider for a list long enough to search, or with a line of figures a row. */
function pickerPlacement(wide: boolean) {
  return {
    maxHeight: 384,
    width: wide ? 320 : 240,
    maxWidth: 384,
  };
}

function pickerClasses(open: boolean, toolbar: boolean) {
  const size = toolbar ? TOOLBAR_CONTROL : 'min-h-8 gap-1.5 rounded-lg px-2 py-1 text-xs';
  return {
    button: `ui-focus-ring ui-press-wide inline-flex max-w-full shrink-0 items-center border text-foreground hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-60 [@media(pointer:coarse)]:min-h-11 ${size} ${open ? (toolbar ? 'border-transparent bg-surface-hover' : 'border-border bg-surface-hover') : 'border-transparent'}`,
    value: 'min-w-0 max-w-[11rem] truncate text-left font-medium',
  };
}

/**
 * The button that opens the menu. On screen the value follows `lead`; a compact control's lead
 * shows from the `sm` width up, since on a phone it would push Send to a row of its own.
 */
function PickerTrigger({
  id,
  label,
  lead,
  leadFromSm,
  shown,
  value,
  visible,
  classes,
  bind,
  onToggle,
  onOpen,
}: {
  id: string;
  label: string;
  lead: string | undefined;
  leadFromSm: boolean;
  shown: string;
  value: string;
  visible: boolean;
  classes: ReturnType<typeof pickerClasses>;
  bind: (element: HTMLButtonElement | null) => void;
  onToggle: () => void;
  onOpen: () => void;
}) {
  return (
    <button
      ref={bind}
      type="button"
      value={value}
      aria-label={label}
      aria-describedby={`${id}-value`}
      aria-haspopup="dialog"
      aria-expanded={visible}
      aria-controls={visible ? id : undefined}
      title={`${label}: ${shown}`}
      onClick={onToggle}
      onKeyDown={(event) => {
        if (['ArrowDown', 'ArrowUp'].includes(event.key)) {
          event.preventDefault();
          onOpen();
        }
      }}
      className={classes.button}
    >
      {lead ? (
        <span
          aria-hidden
          // A follow-up composer too narrow for every word leaves it out.
          data-composer-optional=""
          className={`shrink-0 text-secondary ${leadFromSm ? 'hidden sm:inline' : ''}`}
        >
          {lead}
        </span>
      ) : null}
      <span id={`${id}-value`} className={classes.value}>
        {shown}
      </span>
      <PopupChevron open={visible} />
    </button>
  );
}

/** A compact composer control with a themed, keyboard-accessible option list in a popup. */
export function Picker({
  label,
  value,
  options,
  onChange,
  compact = false,
  toolbar = false,
  triggerRef,
  prefix,
  note,
  ...list
}: {
  label: string;
  value: string;
  options: string[];
  onChange: (next: string) => void;
  compact?: boolean;
  /** In the new task's toolbar: its taller, borderless size. */
  toolbar?: boolean;
  /** For a caller that focuses the control. */
  triggerRef?: (element: HTMLButtonElement | null) => void;
  /** A short word before the value on a compact control, such as "Reasoning:". */
  prefix?: string;
  /** A line about the whole list, under it and in view while the list scrolls. */
  note?: string;
} & Pick<
  PickerListProps,
  | 'optionLabels'
  | 'optionNotes'
  | 'optionFacts'
  | 'optionTags'
  | 'optionGroups'
  | 'groupTags'
  | 'groupActions'
  | 'groupNotes'
>) {
  const optionLabels = list.optionLabels ?? {};
  const id = useId();
  const trigger = useRef<HTMLButtonElement | null>(null);
  const panel = useRef<HTMLDivElement>(null);
  const shown = value && (optionLabels[value] ?? value);
  const [open, setOpen] = useState(false);
  const visible = open && options.length > 0;
  const classes = pickerClasses(visible, toolbar);
  const style = useAnchoredPopover(
    visible,
    trigger,
    panel,
    useComposerPlacement(pickerPlacement(options.length > 7 || Boolean(list.optionFacts))),
  );
  const [container, setContainer] = useState<HTMLElement | null>(null);

  const arrived = usePopupPart(PickerList);
  useFocusOnArrival(
    visible && style.visibility !== 'hidden',
    arrived,
    // The search field comes before the list, where there is one.
    () =>
      panel.current?.querySelector<HTMLElement>('[role="combobox"], [role="listbox"]') ??
      panel.current,
  );
  useDismissOutside(visible, [panel, trigger], () => setOpen(false));
  useTopLayerEscape(visible, () => close(), trigger);

  function show() {
    setContainer(popoverContainer(trigger.current));
    setOpen(true);
  }

  function close() {
    setOpen(false);
    trigger.current?.focus();
  }

  /** While the list downloads, Tab goes to Retry or, as from the list, on from the trigger. */
  function tabWhileWaiting(event: KeyboardEvent) {
    if (arrived || event.key !== 'Tab') return;
    const toRetry = event.target === panel.current && !event.shiftKey;
    if (toRetry && panel.current?.querySelector('button')) return;
    close();
  }

  if (!options.length) return null;

  return (
    <>
      <PickerTrigger
        id={id}
        label={label}
        lead={compact ? prefix : label}
        leadFromSm={compact}
        shown={shown}
        value={value}
        visible={visible}
        classes={classes}
        bind={(element) => {
          trigger.current = element;
          triggerRef?.(element);
        }}
        onToggle={() => (visible ? close() : show())}
        onOpen={show}
      />
      {visible &&
        createPortal(
          <div
            ref={panel}
            id={id}
            role="dialog"
            aria-label={label}
            aria-describedby={describedBy(!arrived && `${id}-waiting`, note && `${id}-note`)}
            // Holds focus while the list downloads.
            tabIndex={-1}
            onKeyDown={tabWhileWaiting}
            style={style}
            className={`${MENU_SURFACE} ${MENU_POSITIONED} outline-none`}
          >
            <span className={`shrink-0 ${MENU_LABEL}`}>{label}</span>
            <PickerList
              waitingId={`${id}-waiting`}
              id={id}
              label={label}
              value={value}
              options={options}
              {...list}
              onChoose={(option) => {
                onChange(option);
                close();
              }}
              close={close}
              layout={style}
            />
            {note ? (
              <p
                id={`${id}-note`}
                className="shrink-0 border-t border-border px-4 py-2 text-[12px] leading-4 text-secondary"
              >
                {note}
              </p>
            ) : null}
          </div>,
          container ?? document.body,
        )}
    </>
  );
}
