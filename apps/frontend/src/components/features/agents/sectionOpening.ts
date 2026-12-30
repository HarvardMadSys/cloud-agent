'use client';

import { useSyncExternalStore } from 'react';
import { usePathname } from 'next/navigation';
import { giveUpTaskOpening, taskOpeningSeq, useTaskOpening, type TaskOpening } from './taskOpening';

/**
 * Archived, a settings page or an admin page being opened: its address, from the click until the
 * router has settled. The page on screen would otherwise stay until the route's own request had
 * answered, so the shell draws the section's outline (`SectionStage.tsx`) and the sidebar marks it.
 */
interface SectionOpening {
  path: string | null;
  /** The newest task opening when the click came, so one after it is known to replace this. */
  since: number;
  /** The task drawn in the section's place while the router has yet to settle, or null. */
  task: string | null;
}

const NONE: SectionOpening = { path: null, since: 0, task: null };
let current = NONE;
let open: ((href: string) => void) | null = null;
const listeners = new Set<() => void>();

function publish(next: SectionOpening): void {
  if (current.path === next.path && current.since === next.since && current.task === next.task)
    return;
  current = next;
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/**
 * Move to the section at `href`. False, and nothing done, where no shell would draw the opening or
 * the section is the page already shown: the caller then follows the link itself.
 */
export function openSection(href: string): boolean {
  if (href === window.location.pathname) giveUpTaskOpening();
  if (!open || href === window.location.pathname) {
    settleSectionOpening();
    return false;
  }
  publish({ path: href, since: taskOpeningSeq(), task: null });
  open(href);
  return true;
}

/**
 * Another link was clicked, to `href`, which is not a task's page. One to the page still shown
 * takes the reader back to it at once, from a section or a task on its way; from any other the
 * router's answer is waited for, as without one.
 */
export function returnToPage(href: string): void {
  if (href !== window.location.pathname) return;
  giveUpTaskOpening();
  settleSectionOpening();
}

/** The shell's own way to move to a section. Returns what takes it back. */
export function provideSectionNavigation(navigate: (href: string) => void): () => void {
  open = navigate;
  return () => {
    if (open === navigate) open = null;
    settleSectionOpening();
  };
}

/**
 * The section is no longer on its way: the router has settled, on it or somewhere else, or `task`
 * is drawn in its place until it does.
 */
export function settleSectionOpening(task: string | null = null): void {
  publish({ ...current, path: null, task });
}

function useCurrent(): SectionOpening {
  return useSyncExternalStore(
    subscribe,
    () => current,
    () => NONE,
  );
}

/** The address of the section being opened, or null. */
export function useSectionOpening(): string | null {
  return useCurrent().path;
}

/** The task drawn in a section's place, or null. */
export function useTaskInSection(): string | null {
  return useCurrent().task;
}

/** The task opened since the last click on a section, or null. */
export function useTaskSinceSection(): TaskOpening | null {
  const { since } = useCurrent();
  const task = useTaskOpening();
  return task && task.seq > since ? task : null;
}

/** The address to mark as the current one: the section's being opened, else the page's. */
export function useSectionPath(): string {
  const pathname = usePathname() ?? '';
  return useSectionOpening() ?? pathname;
}
