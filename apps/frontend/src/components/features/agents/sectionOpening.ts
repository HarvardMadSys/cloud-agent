'use client';

import { useSyncExternalStore } from 'react';
import { usePathname } from 'next/navigation';
import { taskOpeningSeq, useTaskOpening, type TaskOpening } from './taskOpening';

/**
 * Archived, a settings page or an admin page being opened: its address, from the click until the
 * router has settled. The page on screen would otherwise stay until the route's own request had
 * answered, so the shell draws the section's outline (`SectionStage.tsx`) and the sidebar marks it.
 */
interface SectionOpening {
  path: string | null;
  /** The newest task opening when the click came, so one after it is known to replace this. */
  since: number;
}

let current: SectionOpening = { path: null, since: 0 };
let open: ((href: string) => void) | null = null;
const listeners = new Set<() => void>();

function publish(next: SectionOpening): void {
  if (current.path === next.path && current.since === next.since) return;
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
  if (!open || href === window.location.pathname) {
    settleSectionOpening();
    return false;
  }
  publish({ path: href, since: taskOpeningSeq() });
  open(href);
  return true;
}

/** The shell's own way to move to a section. Returns what takes it back. */
export function provideSectionNavigation(navigate: (href: string) => void): () => void {
  open = navigate;
  return () => {
    if (open === navigate) open = null;
    settleSectionOpening();
  };
}

/** The router has settled, on the section or somewhere else. */
export function settleSectionOpening(): void {
  publish({ ...current, path: null });
}

const NONE: SectionOpening = { path: null, since: 0 };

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
