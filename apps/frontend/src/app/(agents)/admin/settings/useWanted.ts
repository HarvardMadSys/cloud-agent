'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import type { SettingField } from '@/components/features/admin/values/types';

/** A setting that a link, a refusal or the bar leads to, until its row is on screen. */
export type Wanted = Pick<SettingField, 'document' | 'key'>;

/** What the administrator has done since the link was followed. */
interface Since {
  acted?: boolean;
  /** Something was pressed or turned that may scroll the page: a scroll is theirs from then on. */
  mayScroll?: boolean;
  scrolled?: boolean;
  /** What had the focus when the link was followed, undefined until it has settled. */
  focus?: Element | null;
}

const WATCHED = ['pointerdown', 'keydown', 'wheel', 'scroll'];
const UNSEEN = { capture: true, passive: true };

/** Tints the row of `control` for a moment: a switch shows no ring once a click has led to it. */
function markFound(control: HTMLElement) {
  const row = control.closest<HTMLElement>('[data-setting]');
  row?.animate?.(
    { backgroundColor: ['rgb(var(--accent) / 0.12)', 'rgb(var(--accent) / 0)'] },
    { duration: 2000, easing: 'ease-in' },
  );
}

/**
 * The setting that is led to. Its row may be drawn seconds later: it is scrolled to then unless the
 * administrator has scrolled or gone to another control, and gets the focus if they have done
 * nothing at all.
 */
export function useWanted() {
  const [wanted, want] = useState<Wanted | null>(null);
  const since = useRef<Since>({});

  /** A link is followed, or a setting asked for: one that was wanted before is not any more. */
  const arrived = useCallback(() => {
    const now: Since = (since.current = {});
    // What closes with the click, such as the console's search, gives the focus back first.
    setTimeout(() => (now.focus = document.activeElement));
    want(null);
  }, []);

  useEffect(() => {
    arrived();
    const follow = (event: Event) => {
      const { type, target, altKey, ctrlKey, metaKey } = event as KeyboardEvent;
      const now = since.current;
      if (type === 'scroll') {
        now.scrolled ||= now.mayScroll && (target as Element).id === 'agents-workspace';
        return;
      }
      now.mayScroll = true;
      // Not the keys that go to another window, for one.
      now.acted ||= type !== 'wheel' && !(altKey || ctrlKey || metaKey);
    };
    WATCHED.forEach((name) => document.addEventListener(name, follow, UNSEEN));
    window.addEventListener('popstate', arrived);
    return () => {
      WATCHED.forEach((name) => document.removeEventListener(name, follow, UNSEEN));
      window.removeEventListener('popstate', arrived);
    };
  }, [arrived]);

  /** Its row is drawn, with `control` in it. */
  const land = useCallback((control: HTMLElement) => {
    const { acted, scrolled, focus } = since.current;
    const now = document.activeElement as HTMLElement;
    // The heading of a page takes the focus too, which nobody goes on from.
    const isElsewhere = focus !== undefined && now !== focus && now.tabIndex >= 0;
    if (!scrolled && !isElsewhere) {
      if (!acted) control.focus({ preventScroll: true });
      control.scrollIntoView?.({ block: 'center' });
    }
    markFound(control);
    want(null);
  }, []);
  return { wanted, want, arrived, land };
}

export type Leads = ReturnType<typeof useWanted>;
