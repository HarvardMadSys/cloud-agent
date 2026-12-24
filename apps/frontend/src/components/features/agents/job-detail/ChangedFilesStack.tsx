'use client';

import { useEffect, useRef, useState, type ReactNode, type RefObject } from 'react';

import { useT } from '@/components/providers';
import { Select } from '@/components/ui/Select';
import { scrollerOf } from '@/lib/geometry';
import type { AgentDiffFile } from '../types';
import { CHANGE_INK } from '@/components/features/agents/changeInks';

/** How far beyond the panel's visible part a file starts to be drawn. */
const DRAW_AHEAD = '600px 0px';

/**
 * Whether the node's place has come near the visible part of what it scrolls in; once near, it
 * stays so.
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
      { root: scrollerOf(node), rootMargin: DRAW_AHEAD },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [near, ref]);
  return near;
}

/** Long enough for the files above to be drawn, and most of their reads to answer. */
const SETTLE_MS = 1000;
const READER_ACTS = ['wheel', 'touchstart', 'pointerdown', 'keydown'] as const;

/**
 * Brings the section to the top, and again as the files above it are drawn at another height than
 * the one held for them, until the reader does something. Returns what lets go of it.
 */
function holdInView(section: HTMLElement, stack: HTMLElement): () => void {
  const place = () => section.scrollIntoView?.({ block: 'start' });
  place();
  if (typeof ResizeObserver === 'undefined') return () => {};
  const observer = new ResizeObserver(place);
  observer.observe(stack);
  const acted = new AbortController();
  const release = () => {
    observer.disconnect();
    acted.abort();
  };
  for (const act of READER_ACTS)
    window.addEventListener(act, release, { signal: acted.signal, capture: true, passive: true });
  const timer = setTimeout(release, SETTLE_MS);
  acted.signal.addEventListener('abort', () => clearTimeout(timer));
  return release;
}

export function LineCounts({
  of: { add, del },
  className = '',
}: {
  of: Pick<AgentDiffFile, 'add' | 'del'>;
  className?: string;
}) {
  return (
    <span className={`shrink-0 font-mono ${className}`}>
      <span className={CHANGE_INK.added}>+{add}</span>{' '}
      <span className={CHANGE_INK.deleted}>−{del}</span>
    </span>
  );
}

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
        <LineCounts of={file} />
      </div>
      {near ? children(file) : <div aria-hidden="true" style={{ height: height(file) }} />}
    </div>
  );
}

/**
 * The changed files stacked in one scrolling view, beside a list of them when the panel is wide
 * and below a jump selector when it is narrow. A file's contents are drawn, and read, only once it
 * comes near the view, so a change of hundreds of files draws a few.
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
  /** A new object for each request, the same file again included. */
  reveal: { path: string } | null;
  onReveal: (path: string) => void;
  /** The CSS height a file holds until drawn. */
  height: (file: AgentDiffFile) => string;
  children: (file: AgentDiffFile) => ReactNode;
}) {
  const t = useT();
  const stack = useRef<HTMLDivElement>(null);

  // After the render that follows the choice: the jump selector gives focus back to itself as it
  // closes, and the file must have it in the end.
  useEffect(() => {
    if (!reveal) return undefined;
    const section = Array.from(
      stack.current?.querySelectorAll<HTMLElement>('[data-changed-file]') ?? [],
    ).find((node) => node.dataset.changedFile === reveal.path);
    if (!section) return undefined;
    const release = holdInView(section, stack.current!);
    section.querySelector('h3')?.focus({ preventScroll: true });
    return release;
  }, [reveal]);

  return (
    <section className="agent-git-diff overflow-clip rounded-xl border border-gray-200 dark:border-white/10">
      <nav
        aria-label={t('gitPanel.fileList')}
        className="agent-git-file-list border-b border-gray-200 bg-gray-50/60 dark:border-white/10 dark:bg-gray-900/60"
      >
        <div className="flex items-center px-3 py-2.5 text-xs text-secondary">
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
              <LineCounts of={file} />
            </button>
          ))}
        </div>
      </nav>
      <div ref={stack} className="agent-git-files min-w-0 bg-white dark:bg-gray-900">
        <div className="agent-git-file-picker items-center gap-3 border-b border-border bg-surface-muted px-3 text-xs text-secondary">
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
