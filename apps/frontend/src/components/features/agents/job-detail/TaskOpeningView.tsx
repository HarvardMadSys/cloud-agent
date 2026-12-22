'use client';

import { useLayoutEffect, useRef } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import type { SkeletonPhase } from '@/lib/useSkeleton';
import { UserMessage } from '../conversation/MessageBubbles';
import type { TaskOpening } from '../taskOpening';
import { CHAT_COLUMN_MAX_WIDTH, CHAT_PROSE_MEASURE } from './TranscriptOverlays';
import { useHeaderRows } from './useHeaderRows';

const BONE = 'rounded-md bg-surface-hover motion-safe:animate-pulse';

/**
 * Over the conversation that has just been read, the outline is a picture: it
 * takes no input and is not read out, and it stands where the page stood.
 */
function useLeavingPicture(leaving: boolean) {
  const view = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const element = view.current;
    if (!element || !leaving) return undefined;
    // React 18 has no `inert` property.
    element.setAttribute('inert', '');
    const page = element.parentElement?.getBoundingClientRect();
    if (page) {
      const { top, left, width, height } = page;
      Object.assign(element.style, {
        top: `${top}px`,
        left: `${left}px`,
        width: `${width}px`,
        height: `${height}px`,
      });
    }
    return () => {
      element.removeAttribute('inert');
      element.removeAttribute('style');
    };
  }, [leaving]);
  return view;
}

/** The view's own classes: the page itself, or a picture over the one that takes its place. */
function frameClass(leaving: boolean, phase: SkeletonPhase): string {
  const place = leaving ? 'pointer-events-none fixed z-30 overflow-hidden' : 'h-full';
  return `flex min-h-0 flex-col bg-surface ${place} ${phase === 'leaving' ? 'ui-skeleton-out' : ''}`;
}

/**
 * A task's page while its conversation loads: the header with the task's
 * title, an outline of the transcript, and a composer that takes no input.
 * It is laid out as `JobDetail` is, so the conversation replaces it in place.
 *
 * `opening` is what the reader opened the task from, when the page knows it:
 * the sidebar row's title, or the message that just created the task, drawn
 * as the transcript's first bubble. Without one (an address opened directly)
 * the title is an outline too.
 *
 * The header and the message are there at once. The outline of what is not
 * read yet waits for `phase` to say it is due (`useSkeleton`), so a task that
 * opens quickly shows none. `leaving` draws the view over the conversation
 * that takes its place, until `phase` has faded it out.
 */
export function TaskOpeningView({
  opening,
  phase = 'shown',
  carried = false,
  leaving = false,
}: {
  opening: TaskOpening | null;
  phase?: SkeletonPhase;
  /** The outline was on screen before this page was, so it does not fade in again. */
  carried?: boolean;
  leaving?: boolean;
}) {
  const t = useT();
  const view = useLeavingPicture(leaving);
  const bone = `${BONE} ${phase === 'waiting' ? 'invisible' : ''}`;
  const outline = phase === 'shown' && !carried ? 'ui-enter' : '';
  const repo = opening?.repo;
  // The rows the task's header will have at this width (`JobDetailHeader`).
  const { oneRow, headerRef, titleRef, probeRef } = useHeaderRows();
  return (
    <section
      ref={view}
      aria-busy={leaving ? undefined : true}
      aria-hidden={leaving || undefined}
      data-task-opening={leaving ? undefined : ''}
      data-exit-ghost={leaving ? '' : undefined}
      className={frameClass(leaving, phase)}
    >
      <header
        ref={headerRef}
        data-rows={oneRow ? 'one' : 'two'}
        className="agent-conversation-header relative z-20 shrink-0 border-b border-border bg-surface px-3 sm:px-4"
      >
        <span
          ref={probeRef}
          aria-hidden="true"
          className="pointer-events-none invisible absolute inset-x-0 top-0 h-4"
        />
        <div className="agent-conversation-toolbar flex flex-col">
          <div className="agent-conversation-context flex min-w-0 items-center gap-2 py-1.5">
            <div className="agent-conversation-title flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2">
              {opening ? (
                <h1
                  ref={titleRef}
                  title={opening.title}
                  className="max-w-full truncate text-sm font-semibold tracking-tight text-foreground"
                >
                  {opening.title}
                </h1>
              ) : (
                <span aria-hidden="true" className={`h-4 w-48 max-w-full ${bone} ${outline}`} />
              )}
              {repo && !isTemporaryWorkspace(repo) ? (
                <span className="agent-conversation-repo min-w-0 truncate text-xs text-secondary">
                  {repo}
                </span>
              ) : null}
            </div>
            {/* Where the conversation's actions will be. */}
            <span
              aria-hidden="true"
              className="h-8 w-8 shrink-0 [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11"
            />
          </div>
          <div
            aria-hidden="true"
            className="agent-conversation-controls flex min-w-0 items-center gap-2 pb-1.5"
          >
            <span className="my-2.5 h-4 w-44 rounded bg-surface-muted [@media(pointer:coarse)]:my-4" />
            <span className="ml-auto h-9 w-9 rounded-lg bg-surface-muted [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11" />
          </div>
        </div>
      </header>
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
        <div
          className={`mx-auto flex w-full flex-1 flex-col px-4 pb-4 pt-4 ${CHAT_COLUMN_MAX_WIDTH} ${CHAT_PROSE_MEASURE}`}
        >
          <div className="flex-1">
            {opening?.prompt ? (
              <div className="ui-enter">
                <UserMessage text={opening.prompt} />
              </div>
            ) : (
              <div aria-hidden="true" className={`my-3 ml-auto h-10 w-56 max-w-[88%] ${bone}`} />
            )}
            <div aria-hidden="true" className={`mt-5 space-y-3 ${outline}`}>
              <div className={`h-3.5 w-11/12 ${bone}`} />
              <div className={`h-3.5 w-4/5 ${bone}`} />
              <div className={`h-3.5 w-3/5 ${bone}`} />
            </div>
            {leaving ? null : (
              <p role="status" className="sr-only">
                {t('jobPage.loading')}
              </p>
            )}
          </div>
          {/* The composer's place, as `JobComposer` holds it. Nothing here
              takes text: what is typed before the task has loaded would go
              to a conversation the page has not read yet. */}
          <div className="sticky bottom-0 z-10 -mx-1 -mb-4 mt-3 bg-surface px-1 pb-6 pt-2">
            {/* The status line on the composer keeps its height before its first figure. */}
            <div aria-hidden="true" className="h-7 max-sm:hidden" />
            <div aria-hidden="true" className="ui-composer cursor-default rounded-2xl opacity-60">
              <p className="h-16 truncate px-4 pt-3 text-sm leading-6 text-muted">
                {t('composer.followUpPlaceholder')}
              </p>
              <div className="h-11" />
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
