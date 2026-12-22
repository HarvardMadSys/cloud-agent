'use client';

// The step list's to-do sections as the view shows them: the items it draws,
// the steps with a row, and what opens and folds a section.

import { useCallback, useMemo, useRef, type MutableRefObject } from 'react';

import type { InheritedSteps } from '../fork/forkLineage';
import { isLiveRunState } from '../runState';
import { planOf, type TodoSection, type TrajectoryPlan } from './planSections';
import type { TrajectoryLive } from './TrajectoryLiveRow';
import { listItems, trajectoryRows, type ListItem } from './trajectoryRows';
import type { StepFilter } from './trajectoryNavigation';
import type { TrajectoryStep } from './trajectorySteps';
import { callGroups } from './callGroups';
import { useCallGroups, type CallGroupFolds } from './useCallGroups';
import { useSectionFolds, type SectionFolds } from './useSectionFolds';
import type { TrajectoryScroll } from './useTrajectoryScroll';

export interface PlanView {
  plan: TrajectoryPlan;
  items: ListItem[];
  /** The fork's divider goes after the list. */
  dividerAfter: boolean;
  /** The steps with a row: those shown and not folded into a section. */
  drawn: TrajectoryStep[];
  /** The section the live run is on. */
  liveKey: string | null;
  folds: SectionFolds;
  /** The groups of repeated calls, and which are open. A search or filter has none. */
  groups: CallGroupFolds;
  /** The row or section at the top of the view, which the list's scroll keeps. */
  topKey: MutableRefObject<string | null>;
}

/** What the search and the filter narrow the list to, or null while neither does. */
export function narrowingOf(query: string, filter: StepFilter | null): string | null {
  const words = query.trim();
  return words === '' && filter === null ? null : `${filter ?? ''} ${words}`;
}

export function usePlanView({
  steps,
  shown,
  context,
  inherited,
  narrowing,
  live,
  loading,
  selectedKey,
  oneAgent,
}: {
  steps: TrajectoryStep[];
  shown: TrajectoryStep[];
  context: ReadonlySet<string>;
  inherited?: InheritedSteps;
  /** The search and filter that are on, as one text; null without either. */
  narrowing: string | null;
  live?: TrajectoryLive;
  loading: boolean;
  selectedKey: string | null;
  /** Only one subagent's steps are listed: the run's plan is not theirs. */
  oneAgent: boolean;
}): PlanView {
  const plan = useMemo(() => planOf(oneAgent ? [] : steps), [oneAgent, steps]);
  const { items, dividerAfter, groupOf } = useMemo(() => {
    const list = trajectoryRows(shown, inherited?.steps, context);
    return {
      items: listItems(list.rows, plan.sectionOf),
      dividerAfter: list.dividerAfter,
      groupOf: callGroups(narrowing === null ? list.rows : [], plan.sectionOf),
    };
  }, [shown, context, inherited, plan, narrowing]);
  const last = steps.at(-1);
  const isLive = live !== undefined && isLiveRunState(live.run) && last?.jobId === live.job.id;
  const liveKey = (isLive && last && plan.sectionOf.get(last.key)?.key) || null;
  const topKey = useRef<string | null>(null);
  const sections = useSectionFolds({ plan, narrowing, liveKey, loading, selectedKey, topKey });
  const groups = useCallGroups({
    groupOf,
    liveKey: isLive && last ? last.key : null,
    loading,
    selectedKey,
  });
  const { isOpen, reveal: revealSection } = sections;
  const { isOpen: isGroupOpen, reveal: revealGroup } = groups;
  const drawn = useMemo(
    () =>
      shown.filter((step) => {
        const section = plan.sectionOf.get(step.key);
        const group = groupOf.get(step.key);
        return (section === undefined || isOpen(section)) && (!group || isGroupOpen(group));
      }),
    [shown, plan, groupOf, isOpen, isGroupOpen],
  );
  // Reaching a step opens what folds it: its to-do's section and its group of calls.
  const reveal = useCallback(
    (stepKey: string) => {
      revealSection(stepKey);
      revealGroup(stepKey);
    },
    [revealSection, revealGroup],
  );
  const folds = useMemo(() => ({ ...sections, reveal }), [sections, reveal]);
  return { plan, items, dividerAfter, drawn, liveKey, folds, groups, topKey };
}

/** The header of a section on screen. */
function headerOf(sectionKey: string): HTMLElement | undefined {
  const headers = document.querySelectorAll<HTMLElement>('[data-section-key]');
  return [...headers].find((node) => node.dataset.sectionKey === sectionKey);
}

/** Before a section folds: focus on one of its rows goes to its header. Whether it held focus. */
function keepFocus(sectionKey: string): boolean {
  const header = headerOf(sectionKey);
  const holds = header?.closest('[data-section]')?.contains(document.activeElement) ?? false;
  if (holds) header?.focus({ preventScroll: true });
  return holds;
}

/** What a click, `o` and `O` do to the sections on screen. */
export function useSectionToggles(
  { plan, items, folds, topKey }: PlanView,
  selectedKey: string | null,
  { holdSection, isInView }: Pick<TrajectoryScroll, 'holdSection' | 'isInView'>,
  /** Told that the reader opens or folds sections, for the list to move with it. */
  onFold: () => void,
) {
  const { isOpen, setOpen } = folds;
  const sections = items.flatMap(({ section }) => section ?? []);

  const toggle = useCallback(
    (section: TodoSection) => {
      keepFocus(section.key);
      holdSection(section.key);
      onFold();
      setOpen([section], !isOpen(section));
    },
    [holdSection, isOpen, onFold, setOpen],
  );

  /**
   * The section of the focused row or header; of the selected step while its
   * row or its header is in view; or else the one at the top of the view, or
   * the first below it with its header in view. None once the view is past them.
   */
  const current = (focus: Element | null): TodoSection | undefined => {
    const focused = focus
      ?.closest('[data-section]')
      ?.querySelector<HTMLElement>('[data-section-key]')?.dataset.sectionKey;
    const selected = selectedKey === null ? undefined : plan.sectionOf.get(selectedKey);
    const top = topKey.current;
    // A filter can leave out the first step, which a header's key names: match the header itself.
    const atTop = items.find(
      ({ section, rows }) =>
        section !== null && (section.key === top || rows.some((row) => row.step.key === top)),
    );
    return (
      sections.find((section) => section.key === focused) ??
      sections.find(
        ({ key }) =>
          key === selected?.key && (isInView(key) || (selectedKey && isInView(selectedKey))),
      ) ??
      atTop?.section ??
      sections.find(({ key }) => isInView(key))
    );
  };

  /** Both return whether there was a section to act on. */
  return {
    toggle,
    toggleCurrent: (focus: Element | null): boolean => {
      const section = current(focus);
      if (section) toggle(section);
      return section !== undefined;
    },
    toggleAll: (): boolean => {
      const open = !sections.every(isOpen);
      const focused = open ? undefined : sections.find(({ key }) => keepFocus(key));
      if (focused) holdSection(focused.key);
      if (sections.length) {
        onFold();
        setOpen(sections, open);
      }
      return sections.length > 0;
    },
  };
}
