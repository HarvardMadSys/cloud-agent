'use client';

import { useEffect, useState, type ComponentType } from 'react';
import type { TranslationKey } from '@/lib/i18n/translate';
import { PanelLoading } from '../PanelLoading';

/**
 * A panel whose code loads when it is first shown, or before that with `preload`.
 *
 * It is not a Suspense boundary. A lazy component suspends on its first render even when its code
 * is already here, and React keeps a fallback it has drawn for 300 ms. This draws loaded code in
 * its first render, and code that arrives later as soon as it does.
 */
export function lazyPanel<P extends object>(
  load: () => Promise<ComponentType<P>>,
  label: TranslationKey,
) {
  let loaded: ComponentType<P> | null = null;
  let pending: Promise<ComponentType<P>> | null = null;
  const listeners = new Set<() => void>();
  const read = () => {
    pending ??= load().then(
      (panel) => {
        loaded = panel;
        for (const listener of listeners) listener();
        return panel;
      },
      (cause: unknown) => {
        // The next panel to show asks again.
        pending = null;
        throw cause;
      },
    );
    return pending;
  };

  function LazyPanel(props: P) {
    const [Panel, setPanel] = useState(() => loaded);
    const [failed, setFailed] = useState<{ cause: unknown } | null>(null);
    useEffect(() => {
      if (Panel) return undefined;
      let shown = true;
      read().then(
        (panel) => {
          if (shown) setPanel(() => panel);
        },
        (cause: unknown) => {
          if (shown) setFailed({ cause });
        },
      );
      return () => {
        shown = false;
      };
    }, [Panel]);
    // For the page's error boundary.
    if (failed) throw failed.cause;
    return Panel ? <Panel {...props} /> : <PanelLoading label={label} />;
  }

  /** Loads the code ahead of use. A failure is left to the panel, which asks again. */
  LazyPanel.preload = () => {
    read().catch(() => undefined);
  };
  /** Whether this panel's code is already in memory. */
  LazyPanel.isLoaded = () => loaded !== null;
  /** Subscribes to the panel's code becoming loaded. */
  LazyPanel.subscribe = (listener: () => void) => {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  };
  return LazyPanel;
}
