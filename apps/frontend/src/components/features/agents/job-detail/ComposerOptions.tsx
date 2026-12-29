'use client';

import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from 'react';
import { useT } from '@/components/providers';
import { useAnchoredPopover } from '@/components/ui/anchoredPopover';
import { MENU_POSITIONED } from '@/components/ui/menuStyles';
import { Tooltip, type TooltipSide } from '@/components/ui/Tooltip';
import { SCROLL_AREA } from '@/components/ui/ScrollArea';
import { useDismissOutside } from '@/components/ui/useDismissOutside';
import { AroundChange } from '@/lib/aroundChange';
import { leaveGhost } from '@/lib/exitGhost';
import { useBackCloses } from '@/lib/backCloses';
import { useEscape } from '@/components/ui/escapeLayers';
import { useComposerPlacement } from '../composer/composerFrame';
import { iconButtonSize, iconButtonTone } from '../composer/composerMenuStyles';
import { OptionsIcon } from '../composer/OptionsIcon';
import { isEmptyMessageBoxEscape, isPageEscape } from './escapeStopsRun';

/**
 * Secondary prompt controls behind one toolbar button. The panel stays mounted while closed,
 * because a rewrite in flight and its questions must survive a toggle, and stays open while that
 * work is `active`.
 */
export function useComposerOptions(active: boolean) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const [chosen, setChosen] = useState(false);
  const dismiss = useCallback(() => setChosen(false), []);
  return {
    id,
    trigger,
    open: chosen || active,
    forced: active,
    toggle: () => setChosen((open) => !open),
    dismiss,
  };
}

type ComposerOptions = ReturnType<typeof useComposerOptions>;

export function ComposerOptionsButton({
  options,
  tooltipSide,
  toolbar,
}: {
  options: ComposerOptions;
  tooltipSide?: TooltipSide;
  /** In the new task's toolbar, at its controls' height. */
  toolbar?: boolean;
}) {
  const t = useT();
  return (
    <Tooltip content={t('composer.options')} side={tooltipSide}>
      <button
        ref={options.trigger}
        type="button"
        aria-haspopup="dialog"
        aria-expanded={options.open}
        aria-controls={options.id}
        aria-label={t('composer.options')}
        disabled={options.forced}
        onClick={options.toggle}
        className={`ui-focus-ring ui-press inline-flex shrink-0 items-center justify-center disabled:cursor-default ${iconButtonSize(toolbar)} ${iconButtonTone(options.open, toolbar)}`}
      >
        <OptionsIcon className={toolbar ? 'h-4 w-4' : 'h-[17px] w-[17px]'} />
      </button>
    </Tooltip>
  );
}

/**
 * In a phone's one-row message box the + sheet opens the panel, and its own button is not drawn:
 * focus goes into the panel, and back to the + button, the first of the row.
 */
function useUndrawnTrigger(
  opened: boolean,
  panel: RefObject<HTMLElement>,
  trigger: RefObject<HTMLButtonElement>,
) {
  const undrawn = useCallback(() => trigger.current?.checkVisibility?.() === false, [trigger]);
  useEffect(() => {
    if (opened && undrawn()) panel.current?.focus({ preventScroll: true });
  }, [opened, panel, undrawn]);
  return {
    focusBack: () =>
      (undrawn()
        ? panel.current?.parentElement?.querySelector<HTMLElement>('button')
        : trigger.current
      )?.focus(),
  };
}

/**
 * A non-modal popover beside the composer box, so the draft stays in view. Rendered right after
 * its button, so Tab goes from the button into it.
 */
export function ComposerOptionsPanel({
  options,
  children,
}: {
  options: ComposerOptions;
  children: ReactNode;
}) {
  const t = useT();
  const panel = useRef<HTMLDivElement>(null);
  const style = useAnchoredPopover(
    options.open,
    options.trigger,
    panel,
    useComposerPlacement({ width: 384, maxHeight: 440 }),
  );
  const { open, forced, trigger, dismiss } = options;
  const { focusBack } = useUndrawnTrigger(open && !forced, panel, trigger);
  /**
   * Lets the panel fade out as every other popover does. It is hidden rather
   * than removed, so the exit has to be drawn from what it shows just before
   * the update that hides it, whichever way it closes.
   */
  const leave = () => {
    const shown = panel.current;
    if (!open && shown) leaveGhost(shown, { when: () => shown.hidden });
    return null;
  };

  // Beside the box rather than over it: the draft can have focus, and keeps it, while this is open.
  useDismissOutside(open && !forced, [panel, trigger], dismiss, { focus: false });
  useBackCloses(open && !forced, () => {
    dismiss();
    focusBack();
  });
  // An Escape is the panel's from its own parts, and where it would otherwise stop the run: with
  // nothing focused, as after a click in Safari, or in the empty message box. While work holds the
  // panel open, one pressed in it is taken and closes nothing.
  useEscape(open, 'pane', (event) => {
    const within = [panel, trigger].some((part) => part.current?.contains(event.target as Node));
    // The composer can be out of view with the panel still open in it.
    const fromPage = !forced && isPageEscape(event) && !panel.current?.closest('[hidden]');
    if (!within && !fromPage) return false;
    if (forced) return undefined;
    dismiss();
    if (!isEmptyMessageBoxEscape(event)) focusBack();
    return undefined;
  });

  return (
    <div
      ref={panel}
      id={options.id}
      role="dialog"
      aria-label={t('composer.options')}
      hidden={!open}
      style={style}
      // A press on its padding leaves focus in it.
      tabIndex={-1}
      // Block, not flex, so `hidden` hides it.
      className={`${MENU_POSITIONED} ${SCROLL_AREA} rounded-xl border border-border bg-surface-raised py-2 text-foreground shadow-card outline-none`}
    >
      {children}
      <AroundChange on={open} before={leave} />
    </div>
  );
}
