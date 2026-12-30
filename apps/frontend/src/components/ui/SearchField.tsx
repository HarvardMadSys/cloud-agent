import {
  forwardRef,
  type ComponentPropsWithoutRef,
  type ForwardedRef,
  type ReactNode,
} from 'react';

import { SearchIcon } from './icons';
import type { SuggestionInput } from './SuggestionInput';

/** `sm` in a side panel's rows, `md` in a page's filters, `lg` beside 36px controls. */
export type SearchFieldSize = 'sm' | 'md' | 'lg' | 'menu' | 'round';

const FRAME =
  'flex min-w-0 items-center rounded-md border border-border-control bg-surface shadow-xs transition-[border-color,box-shadow] duration-fast [&:hover:not(:focus-within,:has(:disabled))]:border-border-strong/75 focus-within:border-focus focus-within:ring-1 focus-within:ring-focus [@media(pointer:coarse)]:min-h-11';

// 16px text on a phone keeps mobile Safari from zooming when the field is focused.
const PHONE = 'max-md:[@media(pointer:coarse)]:text-base';

const FRAMES: Record<SearchFieldSize, string> = {
  sm: `${FRAME} ${PHONE} min-h-7 text-[12px]`,
  md: `${FRAME} ${PHONE} min-h-8 text-sm`,
  lg: `${FRAME} ${PHONE} min-h-9 text-sm`,
  // At the foot of a phone's list, beside a round button.
  round:
    'flex min-h-11 min-w-0 items-center rounded-full border border-transparent bg-border/70 px-1 text-base focus-within:border-border-strong',
  // In a floating menu, over the rows it narrows.
  menu: 'm-1.5 mb-1 flex shrink-0 items-center rounded-lg border border-border bg-surface-muted text-base focus-within:border-focus sm:text-[13px]',
};

interface SearchFieldProps extends Omit<
  ComponentPropsWithoutRef<'input'>,
  'value' | 'onChange' | 'onCompositionEnd' | 'size' | 'className' | 'aria-label' | 'children'
> {
  value: string;
  /**
   * `composing` while an input method has not finished the words. It is called once more with the
   * same value when they are done.
   */
  onChange: (value: string, composing: boolean) => void;
  /** The field's name, and its hint when there is no `placeholder`. */
  label: string;
  size?: SearchFieldSize;
  /** The field's width and its place in the row; the text takes its size from the frame. */
  className?: string;
  /** A control at the field's end. */
  children?: ReactNode;
  /** `SuggestionInput`, to offer what a search found. Passed in, so that only its page loads it. */
  as?: typeof SuggestionInput;
  suggestions?: readonly string[];
  onChoose?: (suggestion: string) => void;
}

function SearchFieldImpl(
  {
    value,
    onChange,
    label,
    size = 'md',
    className = '',
    children,
    placeholder = label,
    type = 'search',
    as,
    ...input
  }: SearchFieldProps,
  ref: ForwardedRef<HTMLInputElement>,
) {
  const Input = (as ?? 'input') as 'input';
  return (
    <div
      data-search-field=""
      className={`${FRAMES[size]} [&:has(input:disabled)]:opacity-50 ${children ? 'pr-1' : ''} ${className}`}
    >
      {/* The label holds the padding and covers the border, so a press at either edge reaches the
          input, whose room under a finger is then the frame's 44px. */}
      <label
        className={`flex min-w-0 flex-1 cursor-text items-center gap-2 self-stretch [@media(pointer:coarse)]:-my-px [&:has(input:disabled)]:cursor-not-allowed ${size === 'sm' ? 'px-2' : 'px-2.5'} ${children ? '!pr-0' : ''}`}
      >
        <SearchIcon size={size === 'round' ? 20 : 14} className="text-muted" />
        <Input
          {...input}
          ref={ref}
          type={type}
          value={value}
          aria-label={label}
          placeholder={placeholder}
          onChange={(event) =>
            onChange(event.target.value, (event.nativeEvent as InputEvent).isComposing === true)
          }
          onCompositionEnd={(event) => onChange(event.currentTarget.value, false)}
          className={`min-w-0 flex-1 text-ellipsis bg-transparent text-foreground outline-none placeholder:text-muted disabled:cursor-not-allowed ${size === 'menu' ? 'h-8' : ''}`}
        />
      </label>
      {children}
    </div>
  );
}

/** The one search box. A click anywhere in it, the icon included, puts the caret in the input. */
export const SearchField = forwardRef(SearchFieldImpl);
