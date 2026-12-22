import type { SidebarConversation } from './useConversationList';

/** A row of a list whose forks are drawn under the task each came from. */
export interface TreeRow {
  row: SidebarConversation;
  /** How many tasks above it in this list it descends from. */
  depth: number;
  /** The task it is drawn under. */
  parent?: SidebarConversation;
  hasForks: boolean;
  folded: boolean;
  /** Every fork below it that its fold hides. */
  hidden: SidebarConversation[];
  /** The rows under the same parent, itself included: the ones it can be ordered among. */
  siblings: SidebarConversation[];
  /** The tasks whose family is drawn down to this row: itself, its parent, and so on. */
  closes: string[];
}

/** Each row's parent, where the list has it. */
function parentsIn(rows: readonly SidebarConversation[]): Map<string, SidebarConversation> {
  const byKey = new Map(rows.map((row) => [row.key, row]));
  const parents = new Map<string, SidebarConversation>();
  for (const row of rows) {
    const parent = byKey.get(row.forkedFrom ?? '');
    if (!parent) continue;
    // A link that would close a circle is left out, so that every row stays in the list.
    let above: SidebarConversation | undefined = parent;
    while (above && above.key !== row.key) above = parents.get(above.key);
    if (!above) parents.set(row.key, parent);
  }
  return parents;
}

/** The tasks above `key` in this list, the nearest first. */
export function forkPath(rows: readonly SidebarConversation[], key: string | null): string[] {
  const parents = parentsIn(rows);
  const path: string[] = [];
  for (let above = parents.get(key ?? ''); above; above = parents.get(above.key))
    path.push(above.key);
  return path;
}

/**
 * The rows of one list with each fork under its parent. `rows` come in the list's own order, which
 * roots and siblings keep. A family stands where the first of its members would, so with the newest
 * activity first, work in a fork lifts the whole family. With `ownPlace`, for an order made by
 * hand, it stands where its parent does. The forks of a task in `folded` are left out and named in
 * its `hidden`.
 */
export function forkTree(
  rows: readonly SidebarConversation[],
  { folded = [], ownPlace = false }: { folded?: readonly string[]; ownPlace?: boolean } = {},
): TreeRow[] {
  const parents = parentsIn(rows);
  const roots: SidebarConversation[] = [];
  const forks = new Map<string, SidebarConversation[]>();
  const placed = new Set<string>();
  const place = (row: SidebarConversation) => {
    if (placed.has(row.key)) return;
    placed.add(row.key);
    const parent = parents.get(row.key);
    if (!parent) {
      roots.push(row);
      return;
    }
    if (!ownPlace) place(parent);
    forks.set(parent.key, [...(forks.get(parent.key) ?? []), row]);
  };
  rows.forEach(place);

  const closed = new Set(folded);
  const under = (row: SidebarConversation): SidebarConversation[] =>
    (forks.get(row.key) ?? []).flatMap((fork) => [fork, ...under(fork)]);
  const draw = (
    siblings: SidebarConversation[],
    depth: number,
    parent?: SidebarConversation,
  ): TreeRow[] =>
    siblings.flatMap((row) => {
      const own = forks.get(row.key) ?? [];
      const isFolded = own.length > 0 && closed.has(row.key);
      const below = isFolded ? [] : draw(own, depth + 1, row);
      const entry: TreeRow = {
        row,
        depth,
        parent,
        hasForks: own.length > 0,
        folded: isFolded,
        hidden: isFolded ? under(row) : [],
        siblings,
        closes: [],
      };
      const drawn = [entry, ...below];
      drawn[drawn.length - 1].closes.push(row.key);
      return drawn;
    });
  return draw(roots, 0);
}
