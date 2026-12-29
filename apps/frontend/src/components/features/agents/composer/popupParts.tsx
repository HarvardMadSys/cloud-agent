import { useEffect, useLayoutEffect, useRef, type ComponentProps, type ReactNode } from 'react';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand, useArrived } from '@/lib/onDemand';
import { whenIdle } from '@/lib/whenIdle';

/** The id that `describedBy` gives the popup for what the part says while it waits. */
interface WaitingId {
  waitingId: string;
}

/** What a composer's popup holds, left out of the page's first load. */
function popupPart<P extends object>(importer: () => Promise<(props: P) => ReactNode>) {
  return onDemand<P & WaitingId>(importer, ({ waitingId }, waiting) => (
    <div className="px-4 pb-4">
      <PartWaiting {...waiting} textId={waitingId} />
    </div>
  ));
}

type Choices = typeof import('./RunSettingsChoices');

export const PickerList = popupPart<ComponentProps<typeof import('./PickerList').PickerList>>(
  async () => (await import('./PickerList')).PickerList,
);
export const McpSubmenu = popupPart<ComponentProps<typeof import('../mcp/McpSubmenu').McpSubmenu>>(
  async () => (await import('../mcp/McpSubmenu')).McpSubmenu,
);
export const SshSubmenu = popupPart<ComponentProps<typeof import('../ssh/SshSubmenu').SshSubmenu>>(
  async () => (await import('../ssh/SshSubmenu')).SshSubmenu,
);
/** Comes with the models, which say meanwhile that the panel is loading, or that it could not. */
export const ReasoningChoice = onDemand<ComponentProps<Choices['ReasoningChoice']>>(
  async () => (await import('./RunSettingsChoices')).ReasoningChoice,
  () => null,
);
export const ModelChoices = popupPart<ComponentProps<Choices['ModelChoices']>>(async () => {
  const choices = await import('./RunSettingsChoices');
  ReasoningChoice.provide(choices.ReasoningChoice);
  return choices.ModelChoices;
});

/**
 * Downloads `part` once the page is idle, so that its popup opens whole. Returns whether it is
 * there: focus moves on to it when a reader was faster.
 */
export function usePopupPart(
  part: Parameters<typeof useArrived>[0] & { load: () => Promise<void> },
): boolean {
  // Opening the popup downloads again, and shows a failure then.
  useEffect(() => whenIdle(() => void part.load().catch(() => undefined)), [part]);
  return useArrived(part);
}

/** The `aria-describedby` of a popup, from the ids of what describes it now. */
export function describedBy(...ids: (string | false | undefined)[]): string | undefined {
  return ids.filter(Boolean).join(' ') || undefined;
}

/**
 * Gives an open popup focus once it is `placed`, since a hidden one cannot take it. If what it
 * holds comes later (`arrived`), focus goes on to it, unless the reader has moved focus meanwhile.
 * `start` says where focus begins with what is there now.
 */
export function useFocusOnArrival(
  placed: boolean,
  arrived: boolean,
  start: () => HTMLElement | null | undefined,
): void {
  const given = useRef<HTMLElement | null>(null);
  const latest = useRef(start);
  latest.current = start;
  useLayoutEffect(() => {
    if (!placed) {
      given.current = null;
      return;
    }
    // A Retry that had focus is gone once the download it asked for is in.
    const active = document.activeElement;
    if (given.current && active !== given.current && active !== document.body) return;
    given.current = latest.current() ?? null;
    given.current?.focus();
  }, [placed, arrived]);
}
