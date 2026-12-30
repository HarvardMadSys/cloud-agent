'use client';

import { useEffect, useState } from 'react';
import { BAND, useNimboMoment, type NimboReaction } from '../reactions';
import type { NimboRoom } from './index';
import { oneOf } from './promptText';

/** Over what the text brings, while it lasts: the file is in the air now. */
const CATCHING: NimboReaction = {
  id: 'file.over',
  mood: 'amazed',
  priority: BAND.PROMPT + 10,
};
/** Its line is said once; after that it is only glad. */
const CAUGHT: NimboReaction = {
  id: 'file.caught',
  mood: 'happy',
  moodMs: 1_800,
  priority: BAND.PROMPT,
};
/** No line: the file's chip says why it was refused. */
const REFUSED: NimboReaction = {
  id: 'file.refused',
  mood: 'sad',
  moodMs: 1_800,
  priority: BAND.PROMPT,
};

/*
 * Nimbo is no part of the page's first load, and what it knows of the files must not add to that
 * load either. So it reads them where the reader does: the task box's outline while files are over
 * it (`useFileDrop`), and the chips of the files (`AttachmentStrip`), of which a refused one is
 * amber. `fileCatch.test.tsx` draws the real ones, and fails if either changes.
 */
const DROPPING = 'ui-composer-dropping';
const CHIP = '[data-attachment-key]';
const isRefused = (chip: Element) => chip.className.includes('status-warning');

/** The files in `frame` by their keys, and whether each was refused. */
function filesIn(frame: Element): Map<string, boolean> {
  const files = new Map<string, boolean>();
  for (const chip of frame.querySelectorAll(CHIP)) {
    files.set(chip.getAttribute('data-attachment-key')!, isRefused(chip));
  }
  return files;
}

/** What became of the files since `before`: one was taken, or else one was refused. */
function newsOf(before: Map<string, boolean>, files: Map<string, boolean>): NimboReaction | null {
  let refused = false;
  for (const [key, isRefusedNow] of files) {
    const was = before.get(key);
    if (!isRefusedNow && was === undefined) {
      return { ...CAUGHT, says: oneOf(['nimbo.file.caught.1', 'nimbo.file.caught.2']) };
    }
    if (isRefusedNow && was !== true) refused = true;
  }
  return refused ? REFUSED : null;
}

/**
 * Nimbo watches a file that is dragged over the task box, is glad of one that is attached, and
 * sorry for one that is refused.
 */
export function useFileCatch({ taskBox }: Pick<NimboRoom, 'taskBox'>): NimboReaction | null {
  const [moment, fire] = useNimboMoment();
  const [dropping, setDropping] = useState(false);
  useEffect(() => {
    const box = taskBox.current;
    const frame = box?.parentElement;
    if (!frame) return undefined;
    // What was attached before it looked is no news.
    let known = filesIn(frame);
    const look = () => {
      setDropping(frame.classList.contains(DROPPING));
      const files = filesIn(frame);
      const news = newsOf(known, files);
      known = files;
      if (news) fire(news);
    };
    look();
    // React writes the text into the box at every key, which is no news of a file.
    const observer = new MutationObserver((changes) => {
      if (changes.some(({ target }) => target !== box)) look();
    });
    observer.observe(frame, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ['class'],
    });
    return () => observer.disconnect();
  }, [taskBox, fire]);
  return dropping ? CATCHING : moment;
}
