'use client';

import {
  forwardRef,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ForwardedRef,
  type InputHTMLAttributes,
  type KeyboardEvent,
  type CSSProperties,
  type ReactNode,
  type RefObject,
} from 'react';
import { createPortal } from 'react-dom';
import { assignRef, menuName, POPUP_CLASS } from './menuParts';
import { keepInView, pageLanguage, popoverContainer, useAnchoredPopover } from './anchoredPopover';
import { useTopLayerEscape } from './useTopLayerEscape';
import { MENU_SCROLL, menuOptionClass } from './menuStyles';
import { MODAL_POPUP } from './useModalDialog';
import { CheckIcon } from '@/components/ui/icons';
import { isComposingText } from '@/lib/keyboardShortcuts';
import { stepTarget } from './listKeys';

interface SuggestionInputProps extends InputHTMLAttributes<HTMLInputElement> {
  /** Values offered while typing; the field still takes any text. */
  suggestions?: readonly string[] | null;
  /** Called with a chosen suggestion, after `onChange` reports it. */
  onChoose?: (suggestion: string) => void;
}

/** Enter a value as typing would, so the field's own `onChange` reports it. */
function enter(input: HTMLInputElement, value: string) {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, value);
  input.dispatchEvent(new Event('input', { bubbles: true }));
}

function matching(suggestions: readonly string[], filter: string): readonly string[] {
  const needle = filter.trim().toLocaleLowerCase();
  return needle
    ? suggestions.filter((suggestion) => suggestion.toLocaleLowerCase().includes(needle))
    : suggestions;
}

function comboboxRole(combobox: boolean, expanded: boolean) {
  return combobox
    ? ({ role: 'combobox', 'aria-autocomplete': 'list', 'aria-expanded': expanded } as const)
    : {};
}

function SuggestionList({
  ids,
  refs,
  matches,
  position,
  style,
  value,
  name,
  lang,
  onActive,
  onChoose,
}: {
  ids: { owner?: string; base: string };
  refs: { popup: RefObject<HTMLDivElement>; list: RefObject<HTMLDivElement> };
  matches: readonly string[];
  position: number;
  style: CSSProperties;
  value: unknown;
  name: { label?: string; labelledBy?: string };
  lang?: string;
  onActive: (suggestion: string) => void;
  onChoose: (suggestion: string) => void;
}) {
  return (
    <div
      ref={refs.popup}
      {...{ [MODAL_POPUP]: ids.owner }}
      style={style}
      className={POPUP_CLASS}
      // Pointing at a suggestion keeps the caret in the field.
      onMouseDown={(event) => event.preventDefault()}
      onClick={(event) => event.stopPropagation()}
    >
      <div
        ref={refs.list}
        id={`${ids.base}list`}
        role="listbox"
        lang={lang}
        aria-label={name.label}
        aria-labelledby={name.label ? undefined : name.labelledBy}
        className={MENU_SCROLL}
      >
        {matches.map((suggestion, index) => (
          <div
            key={suggestion}
            id={`${ids.base}option-${index}`}
            role="option"
            aria-selected={index === position}
            onPointerMove={() => {
              if (index !== position) onActive(suggestion);
            }}
            onClick={() => onChoose(suggestion)}
            className={menuOptionClass(suggestion === value, index === position)}
          >
            <span className="min-w-0 flex-1 break-words">{suggestion}</span>
            {suggestion === value ? <CheckIcon /> : null}
          </div>
        ))}
      </div>
    </div>
  );
}

function SuggestionInputImpl(
  { suggestions, onChoose, ...props }: SuggestionInputProps,
  forwarded: ForwardedRef<HTMLInputElement>,
) {
  const generated = useId();
  const offered = suggestions ?? [];
  const combobox = offered.length > 0;
  const editable = combobox && !props.disabled && !props.readOnly;
  const id = props.id ?? (combobox ? `${generated}input` : undefined);
  const input = useRef<HTMLInputElement | null>(null);
  const popup = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState('');
  const [active, setActive] = useState<string | null>(null);
  const [container, setContainer] = useState<HTMLElement | null>(null);
  const [listLabel, setListLabel] = useState<string>();
  const [listLang, setListLang] = useState<string>();

  const matches = matching(offered, filter);
  const position = active === null ? -1 : matches.indexOf(active);
  const visible = open && editable && matches.length > 0 && container !== null;
  const activeId = visible && position >= 0 ? `${generated}option-${position}` : undefined;

  const popoverStyle = useAnchoredPopover(visible, input, popup);
  useTopLayerEscape(visible, () => setOpen(false), input);
  useLayoutEffect(() => {
    if (activeId) keepInView(list.current, document.getElementById(activeId));
  }, [activeId]);

  function show(text: string, start: string | null) {
    const node = input.current;
    // Opens even with no matches yet, so suggestions that arrive later show.
    if (!node || props.disabled || props.readOnly) return;
    setListLabel(menuName(node, props['aria-label']));
    setListLang(pageLanguage(node));
    setContainer(popoverContainer(node));
    setFilter(text);
    setActive(start);
    setOpen(true);
  }

  function choose(suggestion: string) {
    if (input.current && input.current.value !== suggestion) enter(input.current, suggestion);
    setOpen(false);
    onChoose?.(suggestion);
  }

  function step(event: KeyboardEvent<HTMLInputElement>) {
    if (!visible) {
      const current = event.currentTarget.value;
      // Opening by arrow offers every suggestion, starting from the current value.
      const edge = event.key === 'ArrowDown' ? offered[0] : offered[offered.length - 1];
      show('', offered.includes(current) ? current : edge);
      return;
    }
    const next = stepTarget(event, position, matches.length);
    if (next !== null) setActive(matches[next]);
  }

  function navigate(event: KeyboardEvent<HTMLInputElement>): boolean {
    const choosing = event.key === 'Enter' && position >= 0;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') step(event);
    else if (visible && (event.key === 'Escape' || choosing)) {
      // Outer Escape and Enter handlers never see the key.
      event.stopPropagation();
      if (choosing) choose(matches[position]);
      else setOpen(false);
    } else {
      // Tab moves on as usual; Enter without a highlighted suggestion submits.
      if (event.key === 'Tab' || event.key === 'Enter') setOpen(false);
      return false;
    }
    event.preventDefault();
    return true;
  }

  let menu: ReactNode = null;
  if (visible && container)
    menu = createPortal(
      <SuggestionList
        ids={{ owner: id, base: generated }}
        refs={{ popup, list }}
        matches={matches}
        position={position}
        style={popoverStyle}
        value={props.value}
        name={{ label: listLabel, labelledBy: props['aria-labelledby'] }}
        lang={listLang}
        onActive={setActive}
        onChoose={choose}
      />,
      container,
    );

  return (
    <>
      <input
        {...props}
        {...comboboxRole(combobox, visible)}
        ref={(node) => {
          input.current = node;
          assignRef(forwarded, node);
        }}
        id={id}
        aria-controls={visible ? `${generated}list` : undefined}
        aria-activedescendant={activeId}
        onChange={(event) => {
          props.onChange?.(event);
          show(event.target.value, null);
        }}
        onKeyDown={(event) => {
          if (isComposingText(event.nativeEvent) || !combobox || !navigate(event))
            props.onKeyDown?.(event);
        }}
        onClick={(event) => {
          props.onClick?.(event);
          if (!visible) show('', event.currentTarget.value);
        }}
        onBlur={(event) => {
          props.onBlur?.(event);
          setOpen(false);
        }}
      />
      {menu}
    </>
  );
}

/**
 * A text input with a themed suggestion list, in place of a native datalist. Focus stays in the
 * field, and every other prop goes to the input.
 */
export const SuggestionInput = forwardRef(SuggestionInputImpl);
