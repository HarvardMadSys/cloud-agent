'use client';

import { useLayoutEffect, useRef, type FocusEvent } from 'react';
import {
  choiceAttributes,
  currentItem,
  moveBetweenTabs,
  revealSideways,
  type ChoiceItem,
  type ChoiceKind,
} from './choiceItems';
import { TERM_CLASS } from './Term';
import { PILL_BAR, TravellingPill, useTravellingPill } from './travellingPill';

export interface Segment<T extends string = string> extends ChoiceItem<T> {
  /** A quieter number after the label. */
  count?: string;
  /** Its explanation, as hover text. */
  title?: string;
  /** Draws the label as one that `title` explains, as `Term` does. */
  term?: boolean;
  disabled?: boolean;
}

const SIZES = {
  /** In a panel's toolbar or a menu. */
  sm: 'min-h-7 px-2 text-xs',
  /** On a page. */
  md: 'min-h-7 px-3 text-[13px]',
  /** Over a form with tall fields. */
  lg: 'min-h-9 px-3 text-sm',
};

const LAYOUTS = {
  /** As wide as its labels. Where that is too wide, it scrolls sideways. */
  fit: { bar: 'w-max', segment: 'shrink-0' },
  /** The whole width, in equal parts. */
  fill: { bar: 'w-full', segment: 'min-w-0 flex-1' },
  /** The whole width, shared by the labels' lengths, on more rows where one is not enough. */
  wrap: { bar: 'min-w-0 flex-wrap', segment: 'min-w-0 flex-auto' },
};

/** Only the ink is eased: the pill that travels to a segment hands over to its ground. */
const SEGMENT =
  'ui-segment flex cursor-pointer items-center justify-center whitespace-nowrap rounded-md py-1 text-center font-medium transition-[color] group-data-[travelling]/pills:!bg-transparent group-data-[travelling]/pills:!shadow-none [@media(pointer:coarse)]:min-h-11';
/** Lighter than its tray in both themes. */
const CURRENT = 'bg-surface-raised text-foreground shadow-sm dark:bg-surface-hover';
const OTHER = 'text-secondary hover:text-foreground';
const DISABLED = 'ui-button-held cursor-not-allowed opacity-50';

/** `surface-hover` on a page, and as much darker on a sheet, whose ground is that colour. */
const TRAY = 'bg-foreground/[0.065] dark:bg-surface-muted';

type SegmentedControlProps<T extends string> = {
  /** What is chosen, for a screen reader. */
  label: string;
  items: readonly Segment<T>[];
  value: string;
  onChange: (value: T) => void;
  /** Takes no choice for now, as while one is saved, and keeps focus. */
  held?: boolean;
  size?: keyof typeof SIZES;
  layout?: keyof typeof LAYOUTS;
  className?: string;
} & (
  | {
      /** `radio` for a setting, `tab` for panels on the page, `pressed` for a view of one. */
      kind: ChoiceKind;
      /** Names each tab and its panel (`choiceAttributes`). */
      idPrefix?: string;
      /** The tabs share one element, `<idPrefix>-panel`, instead of one each. */
      onePanel?: boolean;
    }
  | {
      kind: 'radio';
      /** The radio group's form name, unique on the page. */
      name: string;
    }
);

const ROLES = { radio: 'radiogroup', tab: 'tablist', pressed: 'group' };

/**
 * One choice among a few, as segments of one bar, with a pill that travels to the one chosen.
 * Every label has one weight, so a segment keeps its width when it is chosen.
 */
export function SegmentedControl<T extends string>(props: SegmentedControlProps<T>) {
  const {
    label,
    items,
    value,
    onChange,
    held,
    size = 'md',
    layout = 'fit',
    className = '',
  } = props;
  const { bar, pill } = useTravellingPill(value);
  const scroller = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    revealSideways(scroller.current, currentItem(scroller.current)?.closest('[data-segment]'));
  }, [value]);

  const content = (item: Segment<T>) => (
    <span className="min-w-0 truncate">
      {item.term ? <span className={TERM_CLASS}>{item.label}</span> : item.label}
      {item.count ? (
        <>
          {' '}
          <span className="text-muted">{item.count}</span>
        </>
      ) : null}
    </span>
  );
  const control = (
    <div
      ref={bar}
      role={ROLES[props.kind]}
      aria-label={label}
      onKeyDown={props.kind === 'tab' ? moveBetweenTabs : undefined}
      className={`${PILL_BAR} flex gap-0.5 rounded-lg ${TRAY} p-0.5 ${LAYOUTS[layout].bar} ${layout === 'fit' ? '' : className}`}
    >
      <TravellingPill pill={pill} />
      {items.map((item) => {
        const current = item.value === value;
        const inactive = held || item.disabled;
        const ink = current ? CURRENT : inactive ? 'text-secondary' : OTHER;
        const look = `${SEGMENT} ${SIZES[size]} ${ink} ${inactive ? DISABLED : ''}`;
        const choose = () => {
          if (!held) onChange(item.value);
        };
        const place = `relative ${LAYOUTS[layout].segment}`;
        return props.kind === 'radio' ? (
          <label
            key={item.value}
            data-segment={item.value}
            title={item.title}
            className={`flex ${place}`}
          >
            <input
              type="radio"
              name={props.name}
              value={item.value}
              checked={current}
              disabled={item.disabled}
              aria-disabled={held}
              onChange={choose}
              className="peer sr-only"
            />
            <span
              className={`${look} w-full peer-focus-visible:outline peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-focus`}
            >
              {content(item)}
            </span>
          </label>
        ) : (
          <button
            key={item.value}
            data-segment={item.value}
            {...choiceAttributes(props.kind, item.value, current, props.idPrefix)}
            {...(props.onePanel ? { 'aria-controls': `${props.idPrefix}-panel` } : null)}
            title={item.title}
            disabled={item.disabled}
            aria-disabled={held}
            onClick={choose}
            className={`${look} ${place} ui-focus-ring`}
          >
            {content(item)}
          </button>
        );
      })}
    </div>
  );
  if (layout !== 'fit') return control;
  return (
    // Its padding leaves room for a focus ring.
    <div
      ref={scroller}
      onFocus={(event: FocusEvent<HTMLDivElement>) =>
        revealSideways(event.currentTarget, event.target.closest('[data-segment]'))
      }
      className={`-m-0.5 w-fit min-w-0 max-w-[calc(100%+4px)] overflow-x-auto p-0.5 [scrollbar-width:none] ${className}`}
    >
      {control}
    </div>
  );
}
