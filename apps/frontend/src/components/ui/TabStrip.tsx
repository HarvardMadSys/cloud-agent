'use client';

import Link from 'next/link';
import { useLayoutEffect, type ReactNode, type RefObject } from 'react';
import {
  choiceAttributes,
  currentItem,
  moveBetweenTabs,
  revealSideways,
  type ChoiceItem,
  type ChoiceKind,
} from './choiceItems';
import { SLIDING_INDICATOR, SLIDING_STRIP, useSlidingIndicator } from './useSlidingIndicator';

export interface TabLink extends ChoiceItem {
  href: string;
}

const SIZES = {
  /** A page's views. */
  md: { strip: 'gap-x-5', tab: 'min-h-11 text-sm' },
  /** The views inside a side panel. */
  sm: { strip: 'gap-x-1', tab: 'px-2.5 py-2 text-[12px]' },
};

type TabStripProps<T extends string> = {
  /** What the strip's tabs are, for a screen reader. */
  label: string;
  /** The current tab's value. One that no tab has marks none. */
  current: string;
  size?: keyof typeof SIZES;
  /** The hairline under the strip. Without it, the strip lies over its parent's own. */
  divider?: boolean;
  className?: string;
  lang?: string;
  title?: string;
} & (
  | { kind: 'link'; items: readonly TabLink[] }
  | {
      kind: ChoiceKind;
      items: readonly ChoiceItem<T>[];
      onChange: (value: T) => void;
      disabled?: boolean;
      /** Names each tab and its panel (`choiceAttributes`). */
      idPrefix?: string;
      /** Whether the pressed buttons are a `nav`, for the sections of a panel. */
      landmark?: boolean;
    }
);

/**
 * Underlined tabs, with one rule that slides to the current one. `tab` is for tabs of panels on
 * the page, `pressed` for buttons that switch a view, and `link` for views with their own address.
 * Every label has one weight, so a tab keeps its width when it becomes current. A strip too narrow
 * for its tabs scrolls sideways and keeps the current one in view.
 */
export function TabStrip<T extends string>(props: TabStripProps<T>) {
  const { label, current, size = 'md', divider = true, className = '', lang, title } = props;
  const rule = useSlidingIndicator<HTMLElement>(
    current,
    props.items.map((item) => item.label).join('\n'),
  );
  useLayoutEffect(() => {
    revealSideways(rule.strip.current, currentItem(rule.strip.current));
  }, [current, rule.strip]);

  const Strip =
    props.kind === 'link' || (props.kind === 'pressed' && props.landmark) ? 'nav' : 'div';
  const roles = { tab: 'tablist', pressed: Strip === 'nav' ? undefined : 'group', link: undefined };
  const tabClass = (value: string) =>
    `ui-tab ui-press-wide inline-flex shrink-0 items-center whitespace-nowrap font-medium disabled:cursor-not-allowed disabled:opacity-50 ${SIZES[size].tab} ${
      value === current ? 'group-data-[sliding]/strip:border-b-transparent' : ''
    }`;
  let tabs: ReactNode;
  if (props.kind === 'link') {
    tabs = props.items.map((item) => (
      <Link
        key={item.value}
        href={item.href}
        prefetch
        aria-current={item.value === current ? 'page' : undefined}
        className={tabClass(item.value)}
      >
        {item.label}
      </Link>
    ));
  } else {
    const { kind, idPrefix, disabled, onChange } = props;
    tabs = props.items.map((item) => (
      <button
        key={item.value}
        {...choiceAttributes(kind, item.value, item.value === current, idPrefix)}
        disabled={disabled}
        onClick={() => onChange(item.value)}
        className={tabClass(item.value)}
      >
        {item.label}
      </button>
    ));
  }
  const strip = (
    <Strip
      ref={rule.strip as RefObject<HTMLDivElement>}
      role={roles[props.kind]}
      aria-label={label}
      lang={lang}
      title={title}
      onKeyDown={props.kind === 'tab' ? moveBetweenTabs : undefined}
      className={`-mb-px flex min-w-0 max-w-full overflow-x-auto ${SIZES[size].strip} ${SLIDING_STRIP} ${divider ? '' : className}`}
    >
      {tabs}
      <span
        ref={rule.indicator}
        aria-hidden="true"
        className={`${SLIDING_INDICATOR} -mt-0.5 h-0.5 bg-accent`}
      />
    </Strip>
  );
  // The strip lies over the hairline, which its own edge would cut off where it scrolls.
  return divider ? <div className={`border-b border-border ${className}`}>{strip}</div> : strip;
}
