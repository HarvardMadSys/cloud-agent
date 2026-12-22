'use client';

import { lazy, Suspense, useEffect, useState, type ComponentType, type ReactNode } from 'react';

type OnDemand<P> = ComponentType<P> & {
  /** Download the code before the component is needed. After a failure it may be called again. */
  load: () => Promise<void>;
};

/**
 * A component whose code stays out of the page's first load. Whatever can open it calls `load`
 * ahead of time (`useLoadWhen`). It then opens at once, without the Suspense pass whose fallback
 * React keeps up for some 300 ms. `fallback` is for a reader faster than the download, and keeps
 * what the component itself keeps, such as a dialog's focus.
 */
export function onDemand<P extends object>(
  importer: () => Promise<ComponentType<P>>,
  fallback: (props: P) => ReactNode,
): OnDemand<P> {
  let loaded: ComponentType<P> | undefined;
  const load = async () => {
    loaded = await importer();
  };
  // Made per opening: React's `lazy` keeps a failure for good.
  const suspending = () =>
    // Typed as what it renders; `lazy` types a component's ref apart from its other props.
    lazy(async () => ({ default: await importer() })) as unknown as ComponentType<P>;
  function OnDemandComponent(props: P) {
    // Kept while it is mounted: code that arrives later must not mount it anew.
    const [{ Component }] = useState(() => ({ Component: loaded ?? suspending() }));
    return (
      <Suspense fallback={fallback(props)}>
        <Component {...props} />
      </Suspense>
    );
  }
  return Object.assign(OnDemandComponent, { load });
}

/** Download `component`'s code once the reader could ask for it. */
export function useLoadWhen(reachable: boolean, component: { load: () => Promise<void> }): void {
  useEffect(() => {
    // Opening it downloads again, and shows a failure then.
    if (reachable) component.load().catch(() => undefined);
  }, [reachable, component]);
}
