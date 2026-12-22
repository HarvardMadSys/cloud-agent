'use client';

import { useT } from '@/components/providers/LocaleProvider';
import { isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import { UserMessage } from '../conversation/MessageBubbles';
import type { TaskOpening } from '../taskOpening';
import { CHAT_COLUMN_MAX_WIDTH, CHAT_PROSE_MEASURE } from './TranscriptOverlays';
import { useHeaderRows } from './useHeaderRows';

const BONE = 'rounded-md bg-surface-hover motion-safe:animate-pulse';

/**
 * A task's page while its conversation loads: the header with the task's
 * title, an outline of the transcript, and a composer that takes no input.
 * It is laid out as `JobDetail` is, so the conversation replaces it in place.
 *
 * `opening` is what the reader opened the task from, when the page knows it:
 * the sidebar row's title, or the message that just created the task, drawn
 * as the transcript's first bubble. Without one (an address opened directly)
 * the title is an outline too.
 */
export function TaskOpeningView({ opening }: { opening: TaskOpening | null }) {
  const t = useT();
  const repo = opening?.repo;
  // The rows the task's header will have at this width (`JobDetailHeader`).
  const { oneRow, headerRef, titleRef, probeRef } = useHeaderRows();
  return (
    <section
      aria-busy="true"
      data-task-opening=""
      className="flex h-full min-h-0 flex-col bg-surface"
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
                <span aria-hidden="true" className={`h-4 w-48 max-w-full ${BONE}`} />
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
              <div aria-hidden="true" className={`my-3 ml-auto h-10 w-56 max-w-[88%] ${BONE}`} />
            )}
            <div aria-hidden="true" className="mt-5 space-y-3">
              <div className={`h-3.5 w-11/12 ${BONE}`} />
              <div className={`h-3.5 w-4/5 ${BONE}`} />
              <div className={`h-3.5 w-3/5 ${BONE}`} />
            </div>
            <p role="status" className="sr-only">
              {t('jobPage.loading')}
            </p>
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
