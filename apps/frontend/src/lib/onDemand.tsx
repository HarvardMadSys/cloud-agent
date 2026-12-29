'use client';

import { useEffect, useState, type ComponentType, type ReactNode } from 'react';
import { whenIdle } from './whenIdle';

type OnDemand<P> = ComponentType<P> & {
  /** Download the code before the component is needed. After a failure it may be called again. */
  load: () => Promise<void>;
  /** Take the component from a page that brings its code itself, which then never waits for it. */
  provide: (component: ComponentType<P>) => void;
};

export interface Waiting {
  failed: boolean;
  /** From the first failure on, so that a button for it keeps focus while the retry runs. */
  retry?: () => void;
}

/**
 * A component whose code stays out of the page's first load. Whatever can open it calls `load`
 * ahead of time (`useLoadWhen`), and it then opens at once. `waiting` is for a reader faster than
 * the download, or one it fails for, and keeps what the component itself keeps, such as a dialog's
 * focus and its way out.
 *
 * Without `lazy`, which hands a failed download to the page's error screen, and whose fallback
 * React keeps up for some 300 ms.
 */
export function onDemand<P extends object>(
  importer: () => Promise<ComponentType<P>>,
  waiting: (props: P, state: Waiting) => ReactNode,
): OnDemand<P> {
  let Loaded: ComponentType<P> | undefined;
  /** What stands in for the component now, to be told when a page brings it. */
  const waits = new Set<() => void>();
  const load = async () => {
    Loaded ??= await importer();
  };
  const provide = (component: ComponentType<P>) => {
    Loaded = component;
    waits.forEach((show) => show());
  };
  function OnDemandComponent(props: P) {
    const [ready, setReady] = useState(Loaded !== undefined);
    const [attempt, setAttempt] = useState(1);
    const [failures, setFailures] = useState(0);
    useEffect(() => {
      if (ready) return undefined;
      let current = true;
      const show = () => setReady(true);
      waits.add(show);
      load().then(
        () => current && show(),
        () => current && setFailures(attempt),
      );
      return () => {
        current = false;
        waits.delete(show);
      };
    }, [ready, attempt]);
    if (ready && Loaded) return <Loaded {...props} />;
    const retry = failures > 0 ? () => setAttempt(failures + 1) : undefined;
    return <>{waiting(props, { failed: failures === attempt, retry })}</>;
  }
  return Object.assign(OnDemandComponent, { load, provide });
}

/** Download `component`'s code once the reader could ask for it. */
export function useLoadWhen(reachable: boolean, component: { load: () => Promise<void> }): void {
  useEffect(() => {
    // Opening it downloads again, and shows a failure then.
    if (reachable) component.load().catch(() => undefined);
  }, [reachable, component]);
}

const ASK_AGAIN_MS = 60_000;

/** Asks again after a minute, and when the network is back or the page is hidden or shown. */
function AskAgain({ retry }: { retry: () => void }) {
  useEffect(() => {
    const timer = setTimeout(retry, ASK_AGAIN_MS);
    window.addEventListener('online', retry);
    document.addEventListener('visibilitychange', retry);
    return () => {
      clearTimeout(timer);
      window.removeEventListener('online', retry);
      document.removeEventListener('visibilitychange', retry);
    };
  }, [retry]);
  return null;
}

/** A part that nobody can see is missing: after a failed download it asks again by itself. */
export function onDemandUnseen(importer: () => Promise<ComponentType<object>>): OnDemand<object> {
  return onDemand<object>(importer, (_, { failed, retry }) =>
    failed && retry ? <AskAgain retry={retry} /> : null,
  );
}

/** Such a part, downloaded and mounted once the page has opened and is idle. */
export function onceIdle(importer: () => Promise<ComponentType<object>>): ComponentType {
  const Part = onDemandUnseen(importer);
  return function OnceIdle() {
    const [idle, setIdle] = useState(false);
    useEffect(() => whenIdle(() => setIdle(true)), []);
    return idle ? <Part /> : null;
  };
}
