'use client';

import { useLayoutEffect, useRef } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import '@/lib/i18n/dictionaries/taskPage';
import { isNamedProject, isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import { usePhone } from '@/lib/phoneScreen';
import { BarContent, BarOutline, PhoneBar } from '@/components/ui/phoneBar';
import { projectLabel } from '../sidebar/conversations';
import type { SkeletonPhase } from '@/lib/useSkeleton';
import { Bone } from '@/components/ui/Bone';
import { SCROLL_AREA } from '@/components/ui/ScrollArea';
import { UserMessage } from '../conversation/MessageBubbles';
import type { TaskOpening } from '../taskOpening';
import { CHAT_COLUMN_MAX_WIDTH, CHAT_PROSE_MEASURE } from './TranscriptOverlays';
import { useHeaderRows } from './useHeaderRows';

/**
 * Over the conversation that has just been read, the outline is a picture that stands where the
 * page stood. Its parts are inert and it is not: an inert element lets a click through, to a
 * control the reader cannot see. The press is taken without moving the focus.
 */
function useLeavingPicture(leaving: boolean) {
  const view = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const element = view.current;
    if (!element || !leaving) return undefined;
    // React 18 has no `inert` property.
    for (const part of element.children) part.setAttribute('inert', '');
    const keepFocus = (event: MouseEvent) => event.preventDefault();
    element.addEventListener('mousedown', keepFocus);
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
      for (const part of element.children) part.removeAttribute('inert');
      element.removeEventListener('mousedown', keepFocus);
      element.removeAttribute('style');
    };
  }, [leaving]);
  return view;
}

/** The view's own classes: the page itself, or a picture over the one that takes its place. */
function frameClass(leaving: boolean, phase: SkeletonPhase): string {
  const place = leaving ? 'fixed z-30 overflow-hidden' : 'h-full';
  // Once it fades, the page shows through and takes the clicks.
  const exit = phase === 'leaving' ? 'pointer-events-none ui-skeleton-out' : '';
  return `flex min-h-0 flex-col bg-surface ${place} ${exit}`;
}

interface OpeningHeadProps {
  opening: TaskOpening | null;
  /** The classes of a bone. */
  outline: string;
}

/** The task's header at its size, with the title if the page knows it. */
function OpeningHeader({ opening, outline }: OpeningHeadProps) {
  const t = useT();
  const repo = opening?.repo;
  // The rows the task's header will have at this width (`JobDetailHeader`).
  const { oneRow, headerRef, titleRef, probeRef } = useHeaderRows();
  return (
    <header
      ref={headerRef}
      data-rows={oneRow ? 'one' : 'two'}
      className="agent-conversation-header relative z-20 shrink-0 border-b border-border bg-surface px-4"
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
              <Bone aria-hidden="true" className={`h-4 w-48 max-w-full ${outline}`} />
            )}
            {repo && !isTemporaryWorkspace(repo) ? (
              <span className="agent-conversation-repo min-w-0 truncate text-xs text-secondary">
                {isNamedProject(repo) ? projectLabel(repo, t) : repo}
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
          <span className="my-2.5 h-4 w-44 rounded bg-surface-muted [@media(pointer:coarse)]:my-3.5" />
          <span className="ml-auto h-9 w-9 rounded-lg bg-surface-muted [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11" />
        </div>
      </div>
    </header>
  );
}

/** The same in a phone's bar (`PhoneTaskBar`). */
function OpeningBar({ opening, outline }: OpeningHeadProps) {
  const t = useT();
  return (
    <PhoneBar>
      {opening ? (
        <BarContent
          title={opening.title}
          line={
            opening.repo && !isTemporaryWorkspace(opening.repo) ? (
              <span className="truncate">{projectLabel(opening.repo, t)}</span>
            ) : null
          }
        />
      ) : (
        <BarOutline className={outline} />
      )}
    </PhoneBar>
  );
}

/**
 * A task's page while its conversation loads, laid out as `JobDetail` is, so the conversation
 * replaces it in place. `opening` is what the reader opened the task from, when the page knows it.
 * The outline of what is not read yet waits for `phase` (`useSkeleton`); `leaving` draws the view
 * over the conversation until `phase` has faded it out.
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
  const hidden = phase === 'waiting' ? 'invisible' : '';
  const outline = phase === 'shown' && !carried ? 'ui-enter' : '';
  const phone = usePhone();
  return (
    <section
      ref={view}
      aria-busy={leaving ? undefined : true}
      aria-hidden={leaving || undefined}
      data-task-opening={leaving ? undefined : ''}
      data-exit-ghost={leaving ? '' : undefined}
      className={frameClass(leaving, phase)}
    >
      {phone ? (
        leaving ? null : (
          <OpeningBar opening={opening} outline={`${hidden} ${outline}`} />
        )
      ) : (
        <OpeningHeader opening={opening} outline={`${hidden} ${outline}`} />
      )}
      <div className={`flex min-h-0 flex-1 flex-col ${SCROLL_AREA}`}>
        <div
          className={`mx-auto flex w-full flex-1 flex-col px-4 pb-4 pt-4 ${CHAT_COLUMN_MAX_WIDTH} ${CHAT_PROSE_MEASURE}`}
        >
          <div className="flex-1">
            {opening?.prompt ? (
              <div className="ui-enter">
                <UserMessage text={opening.prompt} />
              </div>
            ) : (
              <Bone aria-hidden="true" className={`my-3 ml-auto h-10 w-56 max-w-[88%] ${hidden}`} />
            )}
            <div aria-hidden="true" className={`mt-5 space-y-3 ${outline}`}>
              <Bone className={`h-3.5 w-11/12 ${hidden}`} />
              <Bone className={`h-3.5 w-4/5 ${hidden}`} />
              <Bone className={`h-3.5 w-3/5 ${hidden}`} />
            </div>
            {leaving ? null : (
              <p role="status" className="sr-only">
                {t('jobPage.loading')}
              </p>
            )}
          </div>
          {/* The composer's place, as `JobComposer` holds it. It takes no text: that would go
              to a conversation the page has not read yet. */}
          <div className="sticky bottom-0 z-10 -mx-1 -mb-4 mt-3 bg-surface px-1 pb-[max(0.5rem,calc(1.5rem-var(--ui-safe-bottom)))] pt-2">
            {/* The status line on the composer keeps its height before its first figure. */}
            <div aria-hidden="true" className="h-7 max-sm:hidden" />
            <div
              aria-hidden="true"
              className="ui-composer cursor-default rounded-2xl opacity-60 phone:rounded-[26px]"
            >
              {/* On a phone the box is one row, and the text stands after its + button. */}
              <p className="h-16 truncate px-4 pt-3 text-sm leading-6 text-muted phone:h-[50px] phone:pl-[52px] phone:text-base">
                {t(phone ? 'composer.phonePlaceholder' : 'composer.followUpPlaceholder')}
              </p>
              <div className="h-11 phone:hidden" />
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
