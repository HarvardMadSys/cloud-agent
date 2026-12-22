'use client';

import { useEffect, useMemo, useRef, useState } from 'react';

import { useT } from '@/components/providers';
import type { LiveTool } from '../trajectory/agentLiveStatus';
import { latestOutputLines } from './latestOutputLines';

/** How often the line may change: a command can print faster than anyone reads. */
export const OUTPUT_LINE_MS = 300;

/** `output`, its first text at once and later text at most once per `OUTPUT_LINE_MS`. */
export function usePaced(output: string | undefined): string | undefined {
  const [shown, setShown] = useState(output);
  const latest = useRef(output);
  latest.current = output;
  if (shown === undefined && output !== undefined) setShown(output);
  const waiting = shown !== undefined && shown !== output;
  // Not restarted by output that comes meanwhile, which would put a steady flow off for good.
  useEffect(() => {
    if (!waiting) return undefined;
    const timer = setTimeout(() => setShown(latest.current), OUTPUT_LINE_MS);
    return () => clearTimeout(timer);
  }, [waiting, shown]);
  return shown ?? output;
}

/**
 * The last line a running call has printed, with the lines before it in its tooltip. It is as tall
 * without output as with it, so output that comes or ends moves nothing. Not a live region: it
 * changes too often to be announced. Drawn anew for each call (its `key`).
 */
export function LatestOutputLine({ tool }: { tool?: LiveTool }) {
  const t = useT();
  const output = usePaced(tool?.output);
  const lines = useMemo(() => latestOutputLines(output ?? ''), [output]);
  const cut = tool?.outputCut === true;
  const text = cut ? t('liveStatus.outputLater') : lines.at(-1);
  const shown = text !== undefined;
  return (
    <div
      role={shown ? 'group' : undefined}
      aria-label={shown ? t('liveStatus.output') : undefined}
      aria-hidden={shown ? undefined : true}
      title={cut ? text : lines.join('\n') || undefined}
      data-output-line=""
      className={`ml-[18px] h-4 overflow-hidden text-ellipsis text-[12px] leading-4 text-secondary ${
        cut ? 'whitespace-nowrap' : 'whitespace-pre font-mono'
      }`}
    >
      {text}
    </div>
  );
}
