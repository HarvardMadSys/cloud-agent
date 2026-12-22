'use client';

import { useEffect, useId, useRef, useState, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { popoverContainer, useAnchoredPopover } from '@/components/ui/anchoredPopover';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import { MENU_LABEL, MENU_POSITIONED, MENU_SURFACE } from '@/components/ui/menuStyles';
import { PickerList, type PickerListProps } from './PickerList';
import { useComposerPlacement } from './composerFrame';
import { TOOLBAR_CONTROL } from './composerMenuStyles';
import { ToolbarChevron } from './ToolbarChevron';

/** The menu is wider for a list long enough to search, or with a line of figures a row. */
function pickerPlacement(wide: boolean) {
  return {
    maxHeight: 384,
    width: wide ? 320 : 240,
    maxWidth: 384,
  };
}

function pickerClasses(open: boolean, hasValue: boolean, toolbar: boolean) {
  const size = toolbar ? TOOLBAR_CONTROL : 'min-h-8 gap-1.5 rounded-lg px-2 py-1 text-xs';
  return {
    toolbar,
    button: `ui-focus-ring ui-press-wide inline-flex max-w-full shrink-0 items-center border text-foreground hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-60 [@media(pointer:coarse)]:min-h-11 ${size} ${open ? (toolbar ? 'border-transparent bg-surface-hover' : 'border-border bg-surface-hover') : 'border-transparent'}`,
    value: `min-w-0 max-w-[11rem] truncate text-left font-medium ${hasValue ? '' : 'italic text-muted'}`,
    chevron: `h-3 w-3 shrink-0 text-muted transition-transform duration-snappy ease-spring-snappy ${open ? 'rotate-180' : ''}`,
  };
}

/** Dismiss on a press or focus anywhere outside the trigger and its panel. */
function useDismissOutside(
  visible: boolean,
  panel: RefObject<HTMLDivElement>,
  trigger: RefObject<HTMLButtonElement | null>,
  setOpen: (open: boolean) => void,
) {
  useEffect(() => {
    if (!visible) return;
    function dismiss(event: Event) {
      const target = event.target as Node;
      if (!panel.current?.contains(target) && !trigger.current?.contains(target)) setOpen(false);
    }
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('focusin', dismiss);
    return () => {
      document.removeEventListener('pointerdown', dismiss);
      document.removeEventListener('focusin', dismiss);
    };
  }, [visible, panel, trigger, setOpen]);
}

/**
 * The button that opens the menu. Assistive technology names it by `label`
 * and describes it by the value. On screen the value follows `lead`: the label
 * on a wide control, or a short word such as "Reasoning:". A compact control's
 * word shows from the `sm` width up: on a phone it would push the composer's
 * Send to a row of its own, and the button's name still says what it is.
 */
function PickerTrigger({
  id,
  label,
  lead,
  leadFromSm,
  shown,
  value,
  visible,
  disabled,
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
  disabled: boolean;
  classes: ReturnType<typeof pickerClasses>;
  bind: (element: HTMLButtonElement | null) => void;
  onToggle: () => void;
  onOpen: () => void;
}) {
  return (
    <button
      ref={bind}
      type="button"
      disabled={disabled}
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
      {classes.toolbar ? (
        <ToolbarChevron open={visible} />
      ) : (
        <svg
          aria-hidden
          viewBox="0 0 20 20"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.6}
          className={classes.chevron}
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="m6 8 4 4 4-4" />
        </svg>
      )}
    </button>
  );
}

/**
 * A compact composer control with a themed, keyboard-accessible option list
 * (`PickerList`) in a popup under it.
 */
export function Picker({
  label,
  value,
  options: suppliedOptions,
  onChange,
  compact = false,
  toolbar = false,
  placeholder,
  triggerRef,
  disabled = false,
  prefix,
  ...list
}: {
  label: string;
  value: string;
  options: string[];
  onChange: (next: string) => void;
  compact?: boolean;
  /** In the new task's toolbar: its taller, borderless size. */
  toolbar?: boolean;
  /**
   * What an empty control reads. Empty is a real state for a setting the owner
   * must choose — the model, which has no safe default — and drawing nothing
   * would look like a rendering fault rather than an answer.
   */
  placeholder?: string;
  /**
   * The trigger button, so a caller can focus the empty control. A callback
   * ref, not a RefObject: this component owns the element and must hand it out
   * without the caller being able to reassign it.
   */
  triggerRef?: (element: HTMLButtonElement | null) => void;
  disabled?: boolean;
  /**
   * A short word before the value on a compact control, such as "Reasoning:",
   * for a value that does not say what it is. A wide control shows its label.
   */
  prefix?: string;
} & Pick<
  PickerListProps,
  | 'optionLabels'
  | 'optionNotes'
  | 'optionFacts'
  | 'factsNote'
  | 'optionTags'
  | 'optionGroups'
  | 'groupTags'
  | 'groupNotes'
  | 'disabledOptions'
>) {
  const options = suppliedOptions.filter((option) => typeof option === 'string');
  const optionLabels = list.optionLabels ?? {};
  const id = useId();
  const trigger = useRef<HTMLButtonElement | null>(null);
  const panel = useRef<HTMLDivElement>(null);
  const shown = (value && (optionLabels[value] ?? value)) || placeholder || '';
  const [open, setOpen] = useState(false);
  const visible = open && !disabled && options.length > 0;
  const classes = pickerClasses(visible, Boolean(value), toolbar);
  const style = useAnchoredPopover(
    visible,
    trigger,
    panel,
    // Beside the composer box when it is a composer's control.
    useComposerPlacement(pickerPlacement(options.length > 7 || Boolean(list.factsNote))),
  );
  const [container, setContainer] = useState<HTMLElement | null>(null);

  useDismissOutside(visible, panel, trigger, setOpen);
  useTopLayerEscape(visible, () => close(), trigger);

  function show() {
    setContainer(popoverContainer(trigger.current));
    setOpen(true);
  }

  function close() {
    setOpen(false);
    trigger.current?.focus();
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
        disabled={disabled}
        classes={classes}
        bind={(element) => {
          trigger.current = element;
          if (typeof triggerRef === 'function') triggerRef(element);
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
            style={style}
            className={`${MENU_SURFACE} ${MENU_POSITIONED}`}
          >
            <span className={`shrink-0 ${MENU_LABEL}`}>{label}</span>
            <PickerList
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
              focusNow={style.visibility !== 'hidden'}
              layout={style}
            />
          </div>,
          container ?? document.body,
        )}
    </>
  );
}
