import type { KeyboardEvent } from 'react';
import { stepTarget } from './listKeys';

/** How a control marks its current item: as the tab of a panel, or as a pressed button. */
export type ChoiceKind = 'tab' | 'pressed';

export interface ChoiceItem<T extends string = string> {
  value: T;
  label: string;
}

/** What marks the current item, as `TabStrip`, `SegmentedControl` and `SectionList` write it. */
const CURRENT = '[aria-current="page"], [aria-selected="true"], [aria-pressed="true"], :checked';

/**
 * The attributes of one item's button. With `idPrefix`, a tab is `<prefix>-tab-<value>` and names
 * the panel `<prefix>-panel-<value>`. Only the current tab is in the page's tab order.
 */
export function choiceAttributes(
  kind: ChoiceKind,
  value: string,
  current: boolean,
  idPrefix?: string,
) {
  if (kind === 'pressed') return { type: 'button', 'aria-pressed': current } as const;
  return {
    type: 'button',
    role: 'tab',
    id: idPrefix && `${idPrefix}-tab-${value}`,
    'aria-controls': idPrefix && `${idPrefix}-panel-${value}`,
    'aria-selected': current,
    tabIndex: current ? 0 : -1,
  } as const;
}

/** Moves between the tabs of a `tablist` with the keyboard, showing each as it is reached. */
export function moveBetweenTabs(event: KeyboardEvent<HTMLElement>, vertical = false) {
  if (event.altKey || event.ctrlKey || event.metaKey) return;
  const tabs = [
    ...event.currentTarget.querySelectorAll<HTMLElement>('[role="tab"]:not(:disabled)'),
  ];
  const index = tabs.indexOf(event.target as HTMLElement);
  if (index < 0) return;
  const arrows = vertical ? 'both' : 'horizontal';
  const target = stepTarget(event, index, tabs.length, { wrap: true, arrows });
  if (target === null) return;
  event.preventDefault();
  tabs[target].click();
  tabs[target].focus();
}

/** Scrolls `scroller` sideways, and nothing else, until all of `item` shows. */
export function revealSideways(scroller: HTMLElement | null, item: Element | null | undefined) {
  if (!scroller || !item) return;
  const view = scroller.getBoundingClientRect();
  const at = item.getBoundingClientRect();
  if (at.left < view.left) scroller.scrollLeft += at.left - view.left;
  else if (at.right > view.right) scroller.scrollLeft += at.right - view.right;
}

export function currentItem(control: HTMLElement | null): Element | null | undefined {
  return control?.querySelector(CURRENT);
}
