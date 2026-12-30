'use client';

import { useLayoutEffect, useReducer, useState } from 'react';

/**
 * A value handed down in a context that stays the same object as the value changes. When a context
 * itself changes, React goes through everything inside its provider to find its readers, which in a
 * long conversation takes longer than drawing them.
 */
export interface Shared<T> {
  read: () => T;
  subscribe: (listener: () => void) => () => void;
}

/** What a context holds outside its provider. */
export function unshared<T>(value: T): Shared<T> {
  return { read: () => value, subscribe: () => () => undefined };
}

function createShared<T>(first: T): Shared<T> & { write: (next: T) => void } {
  let value = first;
  const listeners = new Set<() => void>();
  return {
    read: () => value,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    write: (next) => {
      if (next === value) return;
      value = next;
      for (const listener of listeners) listener();
    },
  };
}

/** Shares `value`. Its readers draw again before the change is painted. */
export function useShared<T>(value: T): Shared<T> {
  const [shared] = useState(() => createShared(value));
  useLayoutEffect(() => shared.write(value), [shared, value]);
  return shared;
}

/**
 * The value, or what `select` takes from it. Draws again only when that is another one.
 *
 * It listens from a layout effect, which runs before the one of the provider around it, so a reader
 * that is drawn for the first time with a change shows it before the paint too. With
 * `useSyncExternalStore` it would listen only after the paint. It compares as it begins to listen,
 * because a drawing that was held back, or hidden, can be older than the value.
 */
export function useSharedValue<T>(shared: Shared<T>): T;
export function useSharedValue<T, R>(shared: Shared<T>, select: (value: T) => R): R;
export function useSharedValue<T>(
  { read, subscribe }: Shared<T>,
  select: (value: T) => unknown = (value) => value,
): unknown {
  const [, drawAgain] = useReducer((times: number) => times + 1, 0);
  const drawn = select(read());
  useLayoutEffect(() => {
    const compare = () => {
      if (!Object.is(select(read()), drawn)) drawAgain();
    };
    compare();
    return subscribe(compare);
  });
  return drawn;
}
