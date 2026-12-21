'use client';

import { useEffect, useRef, useState, type ReactNode, type RefObject } from 'react';

import { useT } from '@/components/providers';
import { Select } from '@/components/ui/Select';
import type { AgentDiffFile } from '../types';
import { CHANGE_INK } from '@/components/features/agents/changeInks';

// Every changed file of the Changes panel, one after another in the panel's
// own scroll, as a pull request's files are read: the reader scrolls through
// them, and a list of the files jumps to one. A file's contents are drawn,
// and a preview read from the workspace, only once its place comes near the
// part of the panel on screen, so a change of hundreds of files draws a few.

/** How far beyond the panel's visible part a file starts to be drawn. */
const DRAW_AHEAD = '600px 0px';

/** The element whose scrolling moves `node`, or null when only the page does. */
function scrollParent(node: HTMLElement): HTMLElement | null {
  for (let parent = node.parentElement; parent; parent = parent.parentElement) {
    const { overflowY } = getComputedStyle(parent);
    if (overflowY === 'auto' || overflowY === 'scroll') return parent;
  }
  return null;
}

/**
 * Whether the node's place has come near the visible part of what it scrolls
 * in. Once it has, it stays so: a file drawn is not taken away again. Without
 * IntersectionObserver every file is drawn at once.
 */
function useNearView(ref: RefObject<HTMLElement>): boolean {
  const [near, setNear] = useState(() => typeof IntersectionObserver === 'undefined');
  useEffect(() => {
    const node = ref.current;
    if (near || !node) return undefined;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) setNear(true);
      },
      { root: scrollParent(node), rootMargin: DRAW_AHEAD },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [near, ref]);
  return near;
}

function LineCounts({ file }: { file: AgentDiffFile }) {
  return (
    <span className="shrink-0 font-mono">
      <span className={CHANGE_INK.added}>+{file.add}</span>{' '}
      <span className={CHANGE_INK.deleted}>−{file.del}</span>
    </span>
  );
}

/** One file of the stack: its name, held in view while the file is read, then its contents. */
function ChangedFileSection({
  file,
  height,
  children,
}: {
  file: AgentDiffFile;
  height: (file: AgentDiffFile) => string;
  children: (file: AgentDiffFile) => ReactNode;
}) {
  const section = useRef<HTMLDivElement>(null);
  const near = useNearView(section);
  return (
    <div
      ref={section}
      data-changed-file={file.path}
      className="agent-git-file border-b border-gray-200 last:border-b-0 dark:border-white/10"
    >
      <div className="agent-git-file-name sticky z-[1] flex items-center gap-3 border-b border-gray-100 bg-surface-muted px-4 py-2 text-xs text-gray-700 dark:border-white/5 dark:text-gray-300">
        <h3
          tabIndex={-1}
          title={file.path}
          className="ui-focus-ring min-w-0 flex-1 truncate rounded-sm font-mono font-normal"
        >
          {file.path}
        </h3>
        <LineCounts file={file} />
      </div>
      {near ? children(file) : <div aria-hidden="true" style={{ height: height(file) }} />}
    </div>
  );
}

/**
 * The changed files stacked in one scrolling view, beside a list of them when
 * the panel is wide and below a jump selector when it is narrow. Choosing a
 * file in either brings its name to the top of the panel and moves focus to it.
 */
export function ChangedFilesStack({
  files,
  label,
  reveal,
  onReveal,
  height,
  children,
}: {
  files: AgentDiffFile[];
  /** How many files changed, in words. */
  label: string;
  /** A file to bring into view: a new object for each request, the same file again included. */
  reveal: { path: string } | null;
  onReveal: (path: string) => void;
  /**
   * About how tall a file's contents will be, as a CSS length: the space it
   * holds until drawn, so the files near the view, and the scroll's length,
   * are about right from the start.
   */
  height: (file: AgentDiffFile) => string;
  children: (file: AgentDiffFile) => ReactNode;
}) {
  const t = useT();
  const stack = useRef<HTMLDivElement>(null);

  // After the render that follows the choice: the jump selector gives focus
  // back to itself as it closes, and the file must have it in the end.
  useEffect(() => {
    if (!reveal) return;
    const section = Array.from(
      stack.current?.querySelectorAll<HTMLElement>('[data-changed-file]') ?? [],
    ).find((node) => node.dataset.changedFile === reveal.path);
    section?.scrollIntoView?.({ block: 'start' });
    section?.querySelector('h3')?.focus({ preventScroll: true });
  }, [reveal]);

  return (
    <section className="agent-git-diff overflow-clip rounded-xl border border-gray-200 dark:border-white/10">
      <nav
        aria-label={t('gitPanel.fileList')}
        className="agent-git-file-list border-b border-gray-200 bg-gray-50/60 dark:border-white/10 dark:bg-gray-900/60"
      >
        <div className="flex items-center px-3 py-2.5 text-xs text-gray-500 dark:text-gray-400">
          <span>{label}</span>
          <span className="ml-auto font-mono">{t('jobPage.changes')}</span>
        </div>
        <div className="max-h-[min(34rem,calc(100dvh-12rem))] overflow-auto border-t border-gray-200 dark:border-white/10">
          {files.map((file) => (
            <button
              key={file.path}
              type="button"
              onClick={() => onReveal(file.path)}
              title={file.path}
              className="ui-focus-ring flex w-full items-center gap-3 border-b border-gray-100 px-3 py-2.5 text-left text-xs text-gray-600 last:border-b-0 hover:bg-white dark:border-white/5 dark:text-gray-400 dark:hover:bg-white/10"
            >
              <span className="min-w-0 flex-1 truncate font-mono">{file.path}</span>
              <LineCounts file={file} />
            </button>
          ))}
        </div>
      </nav>
      <div ref={stack} className="agent-git-files min-w-0 bg-white dark:bg-gray-900">
        <div className="agent-git-file-picker items-center gap-3 border-b border-border bg-surface-muted px-3 text-xs text-muted">
          <span className="shrink-0 whitespace-nowrap">{label}</span>
          <Select
            aria-label={t('gitPanel.jumpToFile')}
            placeholder={t('gitPanel.jumpToFile')}
            value=""
            onValueChange={onReveal}
            className="ui-input min-w-0 flex-1 py-1.5 text-xs"
            options={files.map((file) => ({
              value: file.path,
              label: `${file.path} (+${file.add} −${file.del})`,
            }))}
          />
        </div>
        {files.map((file) => (
          <ChangedFileSection key={file.path} file={file} height={height}>
            {children}
          </ChangedFileSection>
        ))}
      </div>
    </section>
  );
}
