'use client';

// What the Usage page draws in a row's place until its first answer. Each is as tall as the row it
// stands for; the tiles and the chart keep their own places without figures.

import type { ReactNode } from 'react';
import { useSkeleton } from '@/lib/useSkeleton';

const BONE = 'block rounded bg-surface-hover motion-safe:animate-pulse';

/** Mounted while `id` is read. It holds its place unseen until the outline is due. */
function Outline({
  id,
  className,
  children,
}: {
  id: string;
  className: string;
  children: ReactNode;
}) {
  const { phase } = useSkeleton(true, id);
  return (
    <div aria-hidden="true" data-usage-outline={id} className={`bg-surface px-4 ${className}`}>
      <div className={phase === 'waiting' ? 'invisible' : 'ui-enter'}>{children}</div>
    </div>
  );
}

/** A line of 20px text. */
function Line({ width, className = '' }: { width: string; className?: string }) {
  return (
    <span className={`flex h-5 items-center ${className}`}>
      <span className={`${BONE} h-3 ${width}`} />
    </span>
  );
}

/** One container: its chat's title over its repository. */
export function ContainersOutline() {
  return (
    <Outline id="containers" className="py-3">
      <Line width="w-2/5" />
      <Line width="w-1/4" className="mt-0.5" />
    </Outline>
  );
}

/** The By model table with one model. */
export function ByModelOutline() {
  return (
    <Outline id="by-model" className="pb-1.5">
      <Line width="w-20" className="mb-1 mt-4" />
      <Line width="w-1/2" className="my-1.5" />
      <Line width="w-2/3" className="mb-2 mt-[0.5625rem]" />
    </Outline>
  );
}

/** What the turns recorded: the total, its bar, and a line of the legend. */
export function CompositionOutline() {
  return (
    <Outline id="composition" className="pb-4">
      <Line width="w-1/2" className="mt-0.5" />
      <span className={`${BONE} mt-2 h-2 w-full !rounded-full`} />
      <Line width="w-2/3" className="mt-3" />
    </Outline>
  );
}
