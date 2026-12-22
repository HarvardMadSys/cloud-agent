import { useT } from '@/components/providers';
import type { TreeRow } from './sidebarTree';
import type { ForkOptions } from './useForkTree';

/** One step under the parent for each level, up to a share of the row that leaves a title room. */
const INDENT_STEP_PX = 12;
const INDENT_MOST = '18%';

/** Where a row's content starts, past where its list's rows do. */
export function forkIndent(tree: TreeRow | undefined) {
  if (!tree?.depth) return undefined;
  return { marginLeft: `min(${tree.depth * INDENT_STEP_PX}px, ${INDENT_MOST})` };
}

/**
 * How a parent row makes room for its chevron, which is not in the row's link but over it. The
 * chevron keeps one place, clear of the buttons that show on hover: it must not move from under the
 * pointer that comes to press it. `title` ends the title before it, and `fade` is the row's fade
 * under those buttons.
 */
interface ParentLayout {
  title: string;
  chevron: string;
  fade: string;
  time: string;
  actions: string;
}

const PLAIN = { title: '', chevron: '', time: '', actions: '' };
/** Beside a row's end at rest: its status, unread dot and a time such as `3h` or `Dec 12`. */
const WIDE = {
  ...PLAIN,
  title: 'mr-auto max-w-[calc(100%-3rem)] md:[@media(pointer:fine)]:max-w-[calc(100%-6.5rem)]',
  chevron: 'md:[@media(pointer:fine)]:right-[5.5rem]',
};
/** The same with a date of another year. */
const DATED = {
  ...PLAIN,
  title: 'mr-auto max-w-[calc(100%-3rem)] md:[@media(pointer:fine)]:max-w-[calc(100%-9.5rem)]',
  chevron: 'md:[@media(pointer:fine)]:right-[8.5rem]',
};
/**
 * In a narrow list a parent row is laid out as in the phone's drawer: More is its only button, and
 * its time is in its status's label.
 */
const NARROW: ParentLayout = {
  title: 'mr-auto max-w-[calc(100%-3rem)]',
  chevron: 'md:[@media(pointer:fine)]:right-8',
  fade: 'md:[@media(pointer:fine)]:group-hover:[mask-image:linear-gradient(to_left,transparent_1.5rem,#000_1.5rem)] md:[@media(pointer:fine)]:group-focus-within:[mask-image:linear-gradient(to_left,transparent_1.5rem,#000_1.5rem)]',
  time: 'hidden',
  actions: '[&>button[data-row-action]]:hidden',
};
const LONGEST_SHORT_TIME = 6;

export function parentLayout(
  tree: TreeRow | undefined,
  forks: ForkOptions | undefined,
  time: string | null,
  /** The fade of a row with every button. */
  fade: string,
): ParentLayout {
  if (!tree?.hasForks) return { ...PLAIN, fade };
  if (forks?.narrow) return NARROW;
  return { ...((time?.length ?? 0) > LONGEST_SHORT_TIME ? DATED : WIDE), fade };
}

/** Folds and unfolds a task's forks: down while they show, right while they do not. */
export function ForkChevron({
  tree,
  forks,
  className,
  describedBy,
}: {
  tree: TreeRow | undefined;
  forks: ForkOptions | undefined;
  className: string;
  /** While folded: the row's status, which says what the hidden forks are doing. */
  describedBy: string;
}) {
  const t = useT();
  if (!tree?.hasForks || !forks) return null;
  const { row, folded } = tree;
  return (
    <button
      type="button"
      aria-expanded={!folded}
      aria-label={t('sidebar.forksOf', { title: row.job.title })}
      aria-describedby={folded ? describedBy : undefined}
      title={t(folded ? 'sidebar.showForks' : 'sidebar.hideForks')}
      onClick={() => forks.setFolded([row.key], !folded)}
      className={`ui-focus-ring absolute inset-y-0 right-16 my-auto flex h-11 w-11 items-center justify-center rounded text-muted transition-colors hover:text-foreground md:[@media(pointer:fine)]:h-6 md:[@media(pointer:fine)]:w-6 md:[@media(pointer:fine)]:hover:bg-border ${className}`}
    >
      <svg
        className={`h-2.5 w-2.5 transition-transform duration-snappy ease-spring-snappy ${folded ? '-rotate-90' : ''}`}
        viewBox="0 0 10 10"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.4"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="m2.5 3.75 2.5 2.5 2.5-2.5" />
      </svg>
    </button>
  );
}
