'use client';

import { useRef, type HTMLAttributes, type ReactNode } from 'react';
import { AroundChange } from '@/lib/aroundChange';
import { isInertCopy } from '@/lib/exitGhost';
import { arriveInOrder, glideAround } from '@/lib/glide';

function rowsOf(list: HTMLElement): HTMLElement[] {
  return [...list.children].filter(
    (child): child is HTMLElement => child instanceof HTMLElement && !isInertCopy(child),
  );
}

type Rows = readonly (string | number)[] | null;

/** Whether `now` is what a change left of `was`, and not another list. */
function altered(was: Rows, now: Rows): boolean {
  if (!was || !now) return false;
  return !was.length || !now.length || now.some((id) => was.includes(id));
}

/**
 * A list whose rows come, go and change places: one that is deleted fades out where it was, one
 * that is added fades in, and the other rows and what is around the list slide to their places,
 * whatever changed them: a press, an answer, a read that found another one.
 *
 * The rows are the list's children, and `rows` says which they are, in order: null until they are
 * read. The first that are read are simply there. What stands in for no rows is a child too.
 */
export function MovingRows({
  as = 'div',
  rows,
  children,
  ...rest
}: {
  as?: 'div' | 'ul' | 'ol' | 'dl';
  rows: Rows;
  children?: ReactNode;
} & HTMLAttributes<HTMLElement>) {
  const list = useRef<HTMLElement>(null);
  const shown = useRef(rows);
  const note = () => {
    const was = shown.current;
    shown.current = rows;
    if (!list.current || !altered(was, rows)) return null;
    const before = rowsOf(list.current);
    glideAround(list.current, { rows: before });
    return before;
  };
  const arrive = (before: HTMLElement[]) => {
    if (list.current) arriveInOrder(rowsOf(list.current).filter((row) => !before.includes(row)));
  };
  // The tags take the same props; the type of `ref` alone tells them apart.
  const List = as as 'section';
  return (
    <List ref={list} {...rest}>
      <AroundChange on={rows && JSON.stringify(rows)} before={note} after={arrive} />
      {children}
    </List>
  );
}
