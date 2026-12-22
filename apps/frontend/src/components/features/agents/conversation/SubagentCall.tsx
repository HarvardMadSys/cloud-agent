'use client';

// A call that started a subagent, with the calls that subagent made drawn
// under it: where its work began, then the work, apart from the main agent's
// own calls and from another subagent's working at the same time. The
// subagent goes by the task the model gave it, as the subagent pane and the
// To-dos and subagents pane name it.

import { memo } from 'react';

import { useT } from '@/components/providers';
import { ToolIcon } from './activityIcons';
import { SubagentSwitch } from './SubagentSwitch';
import {
  CallOutcomeMark,
  callDuration,
  toolResultLabel,
  type InspectTranscriptEvent,
  type ToolUseEvent,
} from './ToolCallChip';
import { Status, activityTitle } from './ToolActivityDetails';
import { RichToolActivity, ToolActivity, type ToolActivityItem } from './ToolRun';
import { parseToolActivity } from './toolActivity';
import { toolSummary } from './toolSummary';
import type { TranscriptPresentation } from './transcriptPresentation';

function SubagentCallView({
  event,
  blockKey,
  calls,
  status,
  rich,
  presentation,
  jobId,
  onInspectEvent,
}: {
  /** The call that started the subagent. */
  event: ToolUseEvent;
  blockKey: string;
  /** The calls its subagent made, in the order they were recorded. */
  calls: ToolActivityItem[];
  /** The subagent's recorded state, when its records give one. */
  status?: string;
  /** Whether the starting call draws as its delegation card. */
  rich: boolean;
  presentation?: TranscriptPresentation;
  jobId?: string;
  onInspectEvent?: InspectTranscriptEvent;
}) {
  const t = useT();
  const activity = parseToolActivity(event.tool, event.input, event.mcpServer);
  const delegation = activity?.kind === 'delegation' ? activity : undefined;
  const summary = toolSummary(event);
  const title = delegation?.description ?? (activity ? activityTitle(t, activity.title) : summary);
  const duration = callDuration(event);
  const name = <span className="font-medium text-gray-800 dark:text-gray-200">{title}</span>;
  return (
    <div role="group" aria-label={t('subagent.region', { title })} className="my-1.5 min-w-0">
      {rich ? (
        <RichToolActivity {...{ event, blockKey, presentation, jobId, onInspectEvent }} />
      ) : (
        <div
          data-block-key={blockKey}
          title={`${summary} · ${toolResultLabel(event, t)}`}
          className="inline-flex min-w-0 max-w-full flex-wrap items-center gap-x-2 gap-y-1 rounded-md bg-violet-50 px-2 py-1 text-xs text-secondary ring-1 ring-inset ring-violet-200 dark:bg-violet-500/10 dark:ring-violet-500/30"
        >
          <ToolIcon kind="subagent" className="text-violet-600 dark:text-violet-400" />
          {onInspectEvent && jobId ? (
            <button
              type="button"
              onClick={() => onInspectEvent(event, jobId)}
              aria-label={t('transcript.inspectTool', { summary })}
              className="ui-focus-ring min-w-0 max-w-96 truncate rounded text-left hover:underline"
            >
              {name}
            </button>
          ) : (
            <span className="min-w-0 max-w-96 truncate">{name}</span>
          )}
          {delegation?.agentType ? <span>{delegation.agentType}</span> : null}
          {calls.length ? (
            <span className="tabular-nums">
              {t(calls.length === 1 ? 'subagent.calls.one' : 'subagent.calls.other', {
                count: calls.length,
              })}
            </span>
          ) : null}
          {duration ? <span className="tabular-nums">{duration}</span> : null}
          {status ? <Status value={status} /> : <CallOutcomeMark event={event} />}
          <SubagentSwitch event={event} jobId={jobId} compact />
        </div>
      )}
      {calls.length ? (
        <div className="ml-2 border-l-2 border-violet-200 pl-3 dark:border-violet-500/30">
          <ToolActivity tools={calls} nested {...{ presentation, jobId, onInspectEvent }} />
        </div>
      ) : null}
    </div>
  );
}

// Drawn again only when the call, its subagent's state or one of its calls
// changes: a running turn draws its list for every streamed event.
export const SubagentCall = memo(
  SubagentCallView,
  (previous, next) =>
    previous.event === next.event &&
    previous.blockKey === next.blockKey &&
    previous.status === next.status &&
    previous.rich === next.rich &&
    previous.presentation === next.presentation &&
    previous.jobId === next.jobId &&
    previous.onInspectEvent === next.onInspectEvent &&
    previous.calls.length === next.calls.length &&
    previous.calls.every(
      (call, index) =>
        call.event === next.calls[index].event && call.blockKey === next.calls[index].blockKey,
    ),
);
