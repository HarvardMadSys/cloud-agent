import type { SkeletonPhase } from '@/lib/useSkeleton';

const BONE = 'block rounded-md bg-surface-hover motion-safe:animate-pulse';

/**
 * The page's load, for `useSkeleton`: the outline drawn at the click goes on as the list's, and
 * that as each project's.
 */
export const ARCHIVE_LOAD = 'archive';

/** How many rows an outline draws. */
export const SKELETON_ROWS = 3;

/** One archived task's place, as tall as its row (`ArchiveProjectSection`). */
function RowBone() {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2 py-3 sm:flex-nowrap">
      <div className="min-w-0 basis-full sm:flex-1 sm:basis-auto">
        <span className="flex h-4 items-center">
          <span className={`${BONE} h-3 w-3/5`} />
        </span>
        <span className="mt-1 flex h-[18px] items-center">
          <span className={`${BONE} h-2.5 w-2/5`} />
        </span>
      </div>
      <span className={`${BONE} ml-auto h-8 w-24 !rounded-lg`} />
    </div>
  );
}

/**
 * The outline of a project's rows while they are read. Until it is due
 * (`phase`) it holds their place unseen, so the page does not move twice; once
 * they are here, `over` draws it on top of them while it fades out.
 */
export function ArchiveRowsSkeleton({
  rows = SKELETON_ROWS,
  phase,
  carried = false,
  over = false,
}: {
  rows?: number;
  phase: SkeletonPhase;
  /** It took the place of an outline already on screen. */
  carried?: boolean;
  over?: boolean;
}) {
  const look =
    phase === 'waiting'
      ? 'invisible'
      : phase === 'leaving'
        ? 'ui-skeleton-out'
        : carried
          ? ''
          : 'ui-enter';
  return (
    <div
      aria-hidden="true"
      data-archive-skeleton={phase}
      className={`divide-y divide-gray-100 dark:divide-white/5 ${look} ${
        over
          ? 'pointer-events-none absolute inset-0 overflow-hidden rounded-xl !border-t-0 bg-white px-3 sm:px-4 dark:bg-gray-900'
          : ''
      }`}
    >
      {Array.from({ length: rows }, (_, index) => (
        <RowBone key={index} />
      ))}
    </div>
  );
}

/** The outline of the list before it is known which projects are in it. */
export function ArchiveListSkeleton({
  phase,
  carried,
}: {
  phase: SkeletonPhase;
  /** It took the place of the outline drawn at the click (`ArchiveOutline`), already faded in. */
  carried: boolean;
}) {
  const look = phase === 'waiting' ? 'invisible' : carried ? '' : 'ui-enter';
  return (
    <div>
      <div aria-hidden="true" className={`mb-2 flex h-8 items-center ${look}`}>
        <span className={`${BONE} h-3.5 w-40`} />
      </div>
      <div
        className={`rounded-xl border border-gray-200 bg-white px-3 sm:px-4 dark:border-white/10 dark:bg-gray-900 ${look}`}
      >
        <ArchiveRowsSkeleton phase={phase} carried />
      </div>
    </div>
  );
}
