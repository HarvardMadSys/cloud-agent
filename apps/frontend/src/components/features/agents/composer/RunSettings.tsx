'use client';

import { useEffect, useId, useLayoutEffect, useRef, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { useAnchoredPopover } from '@/components/ui/anchoredPopover';
import { MENU_LABEL, MENU_POSITIONED, MENU_SURFACE } from '@/components/ui/menuStyles';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import type { AgentConfigApi, ModelEffortOfferApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import { AUTO_EFFORT, effortLabel, type useOfferedEffort } from './effort';
import { EffortPicker } from './EffortPicker';
import { Picker } from './Picker';
import { PlanBadge } from './SubscriptionMode';
import type { ComposerModes } from './useComposerMode';
import type { useComposerModel } from './useComposerModel';

/**
 * What the chip says, in the order a run uses them: the agent, the model (or
 * that one is still to be chosen), and the reasoning level while the model
 * offers that control.
 */
export function runSettingsSummary(
  t: Translator,
  agent: { value: string; labels: Record<string, string> },
  model: { value: string; optionLabels: Record<string, string> },
  effort: { value: string; offer: ModelEffortOfferApi | null },
): string[] {
  return [
    agent.labels[agent.value] ?? agent.value,
    model.value
      ? (model.optionLabels[model.value] ?? model.value)
      : t('composer.chooseModelPlaceholder'),
    effort.offer ? effortLabel(effort.value || AUTO_EFFORT, t) : '',
  ];
}

/** Which control takes focus when the panel opens: the first, or the model. */
export type RunSettingsFocus = 'first' | 'model';

/**
 * The new task's agent, model and reasoning level behind one chip that reads
 * like a sentence ("Claude Code · glm-5.4 · Auto"). The defaults run a task
 * as they are, so the first screen shows what they are without asking for
 * three decisions; the chip opens a small panel with one labelled picker for
 * each.
 *
 * The panel is a non-modal dialog drawn only while open. It is marked
 * `data-popover-host`, so the pickers' own menus open inside it: a press in
 * one of them is not a press outside the panel, and Escape closes the
 * innermost layer first (`useTopLayerEscape`).
 */
export function RunSettings({
  open,
  onOpenChange,
  focus,
  summary,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  focus: RunSettingsFocus;
  /** What the chip says: the agent, the model (or what to do about it), the level. */
  summary: string[];
  /** One `RunSetting` per control. */
  children: ReactNode;
}) {
  const t = useT();
  const id = useId();
  const chip = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const label = t('composer.runSettings');
  const shown = summary.filter(Boolean).join(' · ');
  const style = useAnchoredPopover(open, chip, panel, {
    gap: 6,
    width: 320,
    maxWidth: 360,
    preferredHeight: 280,
    maxHeight: 440,
  });
  const placed = style.visibility !== 'hidden';
  // Read when the panel opens, and only then: a choice inside must not pull focus back.
  const focusTarget = useRef(focus);
  focusTarget.current = focus;

  useLayoutEffect(() => {
    // A hidden panel cannot take focus, so wait until it is placed.
    if (!open || !placed) return;
    // A Model picker with nothing to choose is disabled; focus the first control instead.
    const model = focusTarget.current === 'model' ? '[data-run-setting="model"] ' : '';
    const target =
      panel.current?.querySelector<HTMLElement>(`${model}button:not(:disabled)`) ??
      panel.current?.querySelector<HTMLElement>('button:not(:disabled)');
    target?.focus();
  }, [open, placed]);

  useTopLayerEscape(open, () => onOpenChange(false), chip);

  // A press or focus anywhere else puts the panel away, leaving focus where it went.
  useEffect(() => {
    if (!open) return;
    function dismiss(event: Event) {
      const target = event.target as Node;
      if (panel.current?.contains(target) || chip.current?.contains(target)) return;
      onOpenChange(false);
    }
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('focusin', dismiss);
    return () => {
      document.removeEventListener('pointerdown', dismiss);
      document.removeEventListener('focusin', dismiss);
    };
  }, [open, onOpenChange]);

  return (
    <>
      <button
        ref={chip}
        type="button"
        aria-label={label}
        aria-describedby={`${id}-value`}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        title={`${label}: ${shown}`}
        onClick={() => onOpenChange(!open)}
        onKeyDown={(event) => {
          if (event.key !== 'ArrowDown' || open) return;
          event.preventDefault();
          onOpenChange(true);
        }}
        className={`ui-focus-ring inline-flex min-h-8 min-w-0 max-w-max grow basis-16 items-center gap-1.5 rounded-lg border px-2 py-1 text-xs text-foreground transition-colors hover:bg-surface-hover [@media(pointer:coarse)]:min-h-11 ${
          open ? 'border-border bg-surface-hover' : 'border-transparent'
        }`}
      >
        <span id={`${id}-value`} className="min-w-0 truncate font-medium">
          {shown}
        </span>
        <svg
          aria-hidden
          viewBox="0 0 20 20"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.6}
          className={`h-3 w-3 shrink-0 text-muted transition-transform ${open ? 'rotate-180' : ''}`}
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="m6 8 4 4 4-4" />
        </svg>
      </button>
      {open ? (
        <div
          ref={panel}
          id={id}
          role="dialog"
          aria-label={label}
          data-popover-host
          style={style}
          className={`${MENU_SURFACE} ${MENU_POSITIONED} overflow-y-auto`}
        >
          <span aria-hidden className={`block ${MENU_LABEL}`}>
            {label}
          </span>
          <div className="space-y-3 px-3.5 pb-3.5 pt-1">{children}</div>
        </div>
      ) : null}
    </>
  );
}

/**
 * One labelled control in the panel. The picker's button names itself; the
 * label shown above it repeats that name for the eye only.
 */
export function RunSetting({
  name,
  label,
  children,
}: {
  name: 'agent' | 'model' | 'reasoning';
  label: string;
  children: ReactNode;
}) {
  return (
    <div data-run-setting={name} className="flex min-w-0 flex-col gap-1">
      <span aria-hidden className="text-xs font-medium text-muted">
        {label}
      </span>
      {children}
    </div>
  );
}

/**
 * The new task's chip and panel: the agent, the model, and the reasoning
 * level while the model offers one. While the agent runs on the owner's own
 * plan, the plan's badge stays beside the chip, where it says so at a glance
 * and offers the way back (`PlanBadge`); leaving opens the panel on the
 * model, which then shows the connection's.
 */
export function TaskRunSettings({
  open,
  onOpenChange,
  focus,
  config,
  modes,
  model,
  effort,
}: {
  open: boolean;
  onOpenChange: (open: boolean, focus?: RunSettingsFocus) => void;
  focus: RunSettingsFocus;
  config: AgentConfigApi | null;
  modes: ComposerModes;
  model: Pick<ReturnType<typeof useComposerModel>, 'picker'>;
  effort: {
    value: string;
    choice: ReturnType<typeof useOfferedEffort>;
    connectionId: string | null;
  };
}) {
  const t = useT();
  const { picker } = model;
  return (
    <>
      <RunSettings
        open={open}
        onOpenChange={onOpenChange}
        focus={focus}
        summary={runSettingsSummary(
          t,
          { value: modes.runtime, labels: modes.agentLabels },
          picker,
          { value: effort.value, offer: effort.choice.offer },
        )}
      >
        <RunSetting name="agent" label={t('composer.agent')}>
          <Picker
            variant="field"
            label={t('composer.agent')}
            value={modes.runtime}
            options={modes.agents}
            optionLabels={modes.agentLabels}
            optionNotes={modes.agentNotes}
            onChange={modes.chooseAgent}
          />
        </RunSetting>
        <RunSetting name="model" label={t('composer.model')}>
          <Picker
            variant="field"
            label={t('composer.model')}
            {...picker}
            // Empty until something resolves for this owner. The model is never
            // filled in for them: see TaskComposer's applyConfig.
            placeholder={t('composer.chooseModelPlaceholder')}
          />
        </RunSetting>
        {effort.choice.offer ? (
          <RunSetting name="reasoning" label={t('composer.reasoning')}>
            <EffortPicker
              variant="field"
              label={t('composer.reasoning')}
              value={effort.value}
              offer={effort.choice.offer}
              connectionId={effort.connectionId}
              dropped={effort.choice.dropped}
              onChange={effort.choice.choose}
            />
          </RunSetting>
        ) : null}
      </RunSettings>
      <PlanBadge config={config} modes={modes} onLeft={() => onOpenChange(true, 'model')} />
    </>
  );
}
