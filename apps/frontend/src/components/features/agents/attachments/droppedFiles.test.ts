import { beforeAll, describe, expect, it, vi } from 'vitest';

import type { DroppedFiles } from '@/lib/dataTransferFiles';
import { loadDictionary, translate, type Translator } from '@/lib/i18n/translate';

import { droppedFiles } from './droppedFiles';

const english: Translator = (key, vars) => translate('en', key, vars);
const chinese: Translator = (key, vars) => translate('zh-CN', key, vars);
const notes = new File(['data'], 'notes.md');

function dropped(unreadable: number, tooDeep: number, tooMany = false): DroppedFiles {
  return { files: [notes], skipped: { unreadable, tooDeep, tooMany } };
}

function noticeFor(drop: DroppedFiles, t: Translator = english) {
  const notify = vi.fn();
  expect(droppedFiles(drop, notify, t)).toEqual([notes]);
  return notify.mock.calls.map(([notice]) => notice);
}

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

describe('droppedFiles', () => {
  it('gives back the files and says nothing when the drop left nothing out', () => {
    expect(noticeFor(dropped(0, 0))).toEqual([]);
  });

  it('counts the items it could not read, one or many', () => {
    expect(noticeFor(dropped(1, 0))).toEqual([
      '1 dropped item was not attached: it could not be read.',
    ]);
    expect(noticeFor(dropped(3, 0))).toEqual([
      '3 dropped items were not attached: they could not be read.',
    ]);
  });

  it('names the depth past which it stops following folders', () => {
    expect(noticeFor(dropped(0, 1))).toEqual([
      '1 dropped item was not attached: it is more than 16 folders deep.',
    ]);
    expect(noticeFor(dropped(0, 2))).toEqual([
      '2 dropped items were not attached: they are more than 16 folders deep.',
    ]);
  });

  it('gives both reasons in one notice', () => {
    expect(noticeFor(dropped(2, 1))).toEqual([
      '2 dropped items were not attached: they could not be read. ' +
        '1 dropped item was not attached: it is more than 16 folders deep.',
    ]);
  });

  it('says how many files it read when the drop held more', () => {
    expect(noticeFor(dropped(0, 0, true))).toEqual([
      'Only the first 1000 dropped files were read.',
    ]);
    expect(noticeFor(dropped(0, 0, true), chinese)).toEqual(['仅读取了拖入的前 1000 个文件。']);
  });

  it('says it in the reader’s language', () => {
    expect(noticeFor(dropped(2, 3), chinese)).toEqual([
      '2 个拖入的项目无法读取，未附加。 3 个拖入的项目嵌套超过 16 层文件夹，未附加。',
    ]);
  });
});
