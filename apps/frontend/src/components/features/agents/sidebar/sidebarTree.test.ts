import { describe, expect, it } from 'vitest';

import { jobRow } from '@/test/agentJobs';
import { forkPath, forkTree, type TreeRow } from './sidebarTree';
import { conversationRow } from './useConversationList';

function row(id: string, from?: string) {
  return conversationRow({
    job: jobRow({ id, thread_id: id, turn_no: 1, task_prompt: id, state: 'succeeded' }),
    title: id,
    archived: false,
    last_activity_at: null,
    forked_from_thread_id: from ?? null,
  });
}

/** Each row as `depth:key`, in the order drawn. */
const drawn = (tree: TreeRow[]) => tree.map(({ row: { key }, depth }) => `${depth}:${key}`);
const keys = (rows: { key: string }[]) => rows.map(({ key }) => key);

describe('forkTree', () => {
  it('leaves a list without forks in its order', () => {
    const tree = forkTree([row('b'), row('a')]);
    expect(drawn(tree)).toEqual(['0:b', '0:a']);
    expect(tree.some(({ hasForks }) => hasForks)).toBe(false);
  });

  it('draws forks of forks under their tasks, whichever comes first in the list', () => {
    const rows = [row('grandchild', 'child'), row('root'), row('child', 'root'), row('other')];
    const tree = forkTree(rows);
    expect(drawn(tree)).toEqual(['0:root', '1:child', '2:grandchild', '0:other']);
    expect(tree.map(({ hasForks }) => hasForks)).toEqual([true, true, false, false]);
    expect(tree.map(({ parent }) => parent?.row.key)).toEqual([
      undefined,
      'root',
      'child',
      undefined,
    ]);
  });

  it('places a family by its newest member and keeps the order of siblings', () => {
    const rows = [row('b2', 'b'), row('a'), row('b1', 'b'), row('b'), row('c')];
    expect(drawn(forkTree(rows))).toEqual(['0:b', '1:b2', '1:b1', '0:a', '0:c']);
  });

  it('lifts a branch by the work inside it too', () => {
    const rows = [row('deep', 'old'), row('new', 'root'), row('old', 'root'), row('root')];
    expect(drawn(forkTree(rows))).toEqual(['0:root', '1:old', '2:deep', '1:new']);
  });

  it('places a family where its parent was put by hand', () => {
    const rows = [row('b1', 'b'), row('a'), row('b'), row('b2', 'b')];
    expect(drawn(forkTree(rows, { ownPlace: true }))).toEqual(['0:a', '0:b', '1:b1', '1:b2']);
  });

  it('keeps a fork whose task is not in the list at the top, and nests it once it is', () => {
    const fork = row('fork', 'source');
    expect(drawn(forkTree([row('a'), fork]))).toEqual(['0:a', '0:fork']);
    expect(drawn(forkTree([row('a'), fork, row('source')]))).toEqual(['0:a', '0:source', '1:fork']);
  });

  it('keeps every row of a circle, cutting it at one of them', () => {
    const rows = [row('a', 'c'), row('b', 'a'), row('c', 'b'), row('self', 'self')];
    const tree = forkTree(rows);
    expect(keys(tree.map(({ row: item }) => item)).sort()).toEqual(['a', 'b', 'c', 'self']);
    expect(tree.filter(({ depth }) => depth === 0)).toHaveLength(2);
  });

  it('leaves out what a fold hides and names it', () => {
    const rows = [row('root'), row('child', 'root'), row('grandchild', 'child'), row('other')];
    const outer = forkTree(rows, { folded: ['root', 'child', 'other'] });
    expect(drawn(outer)).toEqual(['0:root', '0:other']);
    expect(outer.map(({ folded }) => folded)).toEqual([true, false]);
    expect(keys(outer[0].hidden)).toEqual(['child', 'grandchild']);
    const inner = forkTree(rows, { folded: ['child'] });
    expect(drawn(inner)).toEqual(['0:root', '1:child', '0:other']);
    expect(inner[0].hidden).toEqual([]);
    expect(keys(inner[1].hidden)).toEqual(['grandchild']);
  });

  it('names the siblings of each row and where each family ends', () => {
    const rows = [row('root'), row('one', 'root'), row('two', 'root'), row('deep', 'two')];
    const tree = forkTree([...rows, row('other')]);
    expect(tree.map(({ siblings }) => keys(siblings))).toEqual([
      ['root', 'other'],
      ['one', 'two'],
      ['one', 'two'],
      ['deep'],
      ['root', 'other'],
    ]);
    expect(tree.map(({ closes }) => closes)).toEqual([
      [],
      ['one'],
      [],
      ['deep', 'two', 'root'],
      ['other'],
    ]);
  });
});

describe('forkPath', () => {
  const rows = [row('grandchild', 'child'), row('child', 'root'), row('root')];

  it('names the tasks above a row, the nearest first', () => {
    expect(forkPath(rows, 'grandchild')).toEqual(['child', 'root']);
    expect(forkPath(rows, 'root')).toEqual([]);
  });

  it('is empty for no row and for one that is not in the list', () => {
    expect(forkPath(rows, null)).toEqual([]);
    expect(forkPath(rows, 'missing')).toEqual([]);
  });
});
