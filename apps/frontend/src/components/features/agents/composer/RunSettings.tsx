'use client';

import { onDemand } from '@/lib/onDemand';
import { PopupChevron } from '@/components/ui/PopupChevron';
import { useId, useLayoutEffect, useRef, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { useAnchoredPopover } from '@/components/ui/anchoredPopover';
import { MENU_POSITIONED, MENU_SURFACE } from '@/components/ui/menuStyles';
import { useDismissOutside } from '@/components/ui/useDismissOutside';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import { SCROLL_AREA_BOTH } from '@/components/ui/ScrollArea';
import type { AgentConfigApi, ModelEffortOfferApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import { USABLE_HEIGHT, useComposerPlacement } from './composerFrame';
import { TOOLBAR_CONTROL } from './composerMenuStyles';
import {
  AUTO_EFFORT,
  effortLabel,
  type useOfferedEffort,
} from '@/components/features/agents/models/effort';
import {
  describedBy,
  ModelChoices,
  ReasoningChoice,
  useFocusOnArrival,
  usePopupPart,
} from './popupParts';
import { ChoiceRows } from './ChoiceRows';
import type { ComposerModes } from './useComposerMode';
import type { useComposerModel } from './useComposerModel';
import { NEW_MODELS_SECTION, useNewModels } from './useNewModels';

// In a narrow box an icon replaces the agent name. Reserve its space
// until the shared account artwork is ready, keeping the button's full accessible name.
const CompactAgentMark = onDemand<{ runtime: string; label: string }>(
  () => import('../SubscriptionMark').then((module) => module.SubscriptionMark),
  ({ label }) => <span className="w-4 text-center">{label.slice(0, 1)}</span>,
);

/**
 * What the chip says: the agent, the model (or that one is still to be chosen), and the reasoning
 * level while the model offers that control.
 */
function runSettingsSummary(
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

/** Wide enough for the agents' names beside a model's id, its tag and its figures. */
const PANEL_PLACEMENT = { width: 520, maxHeight: 480 } as const;

/** The room the models are owed where the agents are a row over them. */
const MODELS_ROOM = 180;
/** What else is in the panel there: the agents' row (45px), the reasoning row (65px) and edges. */
const STACKED_ROWS = 122;

/**
 * The room the panel asks for under the composer, which rises where there is less. Beside the
 * agents it asks for what any composer popover does (`USABLE_HEIGHT`), so in a laptop's window the
 * box stays where it is. Where the agents are a row over the models, it asks for the models' room
 * and the rows'.
 */
function roomNeeded(): number {
  const stacked =
    typeof window.matchMedia === 'function' && !window.matchMedia('(min-width: 640px)').matches;
  return stacked ? MODELS_ROOM + STACKED_ROWS : USABLE_HEIGHT;
}

/**
 * Where focus goes as the panel opens: the model list, or its search field, while it has a choice
 * to make; else the chosen agent.
 */
function initialFocus(panel: HTMLElement | null): HTMLElement | null | undefined {
  const models = panel?.querySelector<HTMLElement>('[data-run-setting="model"]');
  const search = models?.querySelector<HTMLElement>('[role="combobox"]');
  if (search) return search;
  const list = models?.querySelector<HTMLElement>('[role="listbox"]');
  if (list?.querySelector('[role="option"]')) return list;
  return (
    panel?.querySelector<HTMLElement>('input[type="radio"]:checked') ??
    panel?.querySelector<HTMLElement>('button:not(:disabled), input, [tabindex="0"]')
  );
}

/**
 * The new task's agent, model and reasoning level behind one chip ("Claude Code · glm-5.4 · Auto").
 * A dot says that new models are on offer and unseen. The chip opens a non-modal dialog with the
 * agents and models side by side and the reasoning level under them; a choice leaves it open for
 * the next.
 */
export function RunSettings({
  open,
  onOpenChange,
  summary,
  runtime,
  unseen = 0,
  quiet = false,
  waitingId,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  summary: string[];
  runtime: string;
  /** How many new models are on offer that the owner has not seen. */
  unseen?: number;
  /** The level is the default, Auto: said, but not shown on the chip. */
  quiet?: boolean;
  /** While what the panel holds downloads: the id of the words that say so. */
  waitingId?: string;
  children: ReactNode;
}) {
  const t = useT();
  const id = useId();
  const chip = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const label = t('composer.runSettings');
  const [agent, model, level] = summary;
  const shown = summary.filter(Boolean).join(' · ');
  const style = useAnchoredPopover(
    open,
    chip,
    panel,
    useComposerPlacement({ ...PANEL_PLACEMENT, preferredHeight: open ? roomNeeded() : undefined }),
  );
  const placed = style.visibility !== 'hidden';

  useFocusOnArrival(open && placed, !waitingId, () => initialFocus(panel.current));
  useLayoutEffect(() => {
    if (!open || !placed) return;
    // The chosen agent may be past the end of its list in a short panel.
    const chosen = panel.current
      ?.querySelector('[data-run-setting="agent"] input:checked')
      ?.closest('label');
    if (typeof chosen?.scrollIntoView === 'function') {
      chosen.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
  }, [open, placed]);

  const close = () => onOpenChange(false);
  useTopLayerEscape(open, close, chip);
  useDismissOutside(open, [panel, chip], close);

  const fresh = unseen
    ? t(`composer.newModels.${unseen === 1 ? 'one' : 'other'}`, { count: unseen })
    : '';
  return (
    <>
      <button
        ref={chip}
        type="button"
        aria-label={label}
        aria-describedby={unseen ? `${id}-value ${id}-new` : `${id}-value`}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        title={[`${label}: ${shown}`, fresh].filter(Boolean).join(' · ')}
        onClick={() => onOpenChange(!open)}
        onKeyDown={(event) => {
          if (event.key !== 'ArrowDown' || open) return;
          event.preventDefault();
          onOpenChange(true);
        }}
        className={`ui-focus-ring inline-flex min-w-0 max-w-max grow basis-48 items-center text-foreground ui-press-wide hover:bg-surface-hover [@media(pointer:coarse)]:min-h-11 ${TOOLBAR_CONTROL} ${
          open ? 'bg-surface-hover' : ''
        }`}
      >
        {/* The whole sentence describes the chip; what is drawn leaves Auto out. */}
        <span id={`${id}-value`} className="sr-only">
          {shown}
        </span>
        <span data-run-mark="" aria-hidden className="hidden">
          <CompactAgentMark runtime={runtime} label={agent} />
        </span>
        <span aria-hidden className="min-w-0 truncate font-medium">
          <span data-run-agent="">{agent}</span>
          {model ? (
            <span data-run-model="" className="ml-[7px] font-normal text-secondary">
              {model}
            </span>
          ) : null}
          {level && !quiet ? <span className="font-normal text-secondary"> · {level}</span> : null}
        </span>
        {unseen ? (
          <>
            <span
              aria-hidden
              data-new-models=""
              className="h-1.5 w-1.5 shrink-0 rounded-full bg-accent"
            />
            <span id={`${id}-new`} className="sr-only">
              {fresh}
            </span>
          </>
        ) : null}
        <PopupChevron open={open} />
      </button>
      {open ? (
        <div
          ref={panel}
          id={id}
          role="dialog"
          aria-label={label}
          // Says, as focus enters, that new models wait in the panel.
          aria-describedby={describedBy(waitingId, unseen ? `${id}-new` : undefined)}
          // A press on text in the panel focuses the panel rather than the page behind it, which
          // would close it.
          tabIndex={-1}
          style={style}
          className={`${MENU_SURFACE} ${MENU_POSITIONED} outline-none`}
        >
          {children}
        </div>
      ) : null}
    </>
  );
}

/**
 * The way to the new models from the top of the models' column, while any are unseen: gives the
 * first one's Add focus, which brings their section into view.
 */
export function NewModelsJump({ unseen }: { unseen: number }) {
  const t = useT();
  if (!unseen) return null;
  return (
    <button
      type="button"
      onClick={(event) =>
        event.currentTarget
          .closest('[data-run-setting]')
          ?.querySelector<HTMLElement>(`[${NEW_MODELS_SECTION}] [data-focus]`)
          ?.focus()
      }
      className="mx-3.5 mb-0.5 mt-2 min-w-0 shrink-0 self-end truncate rounded text-[12px] leading-4 ui-link focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus [@media(pointer:coarse)]:py-2"
    >
      {t(`composer.newModels.${unseen === 1 ? 'one' : 'other'}`, { count: unseen })}
    </button>
  );
}

/**
 * The agents and the models side by side; below the `sm` width the agents are a row over the
 * models, so a model's line of figures keeps its width.
 */
export function RunSettingColumns({ children }: { children: ReactNode }) {
  return <div className="flex min-h-0 min-w-0 flex-1 flex-col sm:flex-row">{children}</div>;
}

/**
 * One part of the panel. The agents and the models are a column each, without a label; the
 * reasoning level is a labelled row under both.
 */
export function RunSetting({
  name,
  label,
  lead,
  children,
}: {
  name: 'agent' | 'model' | 'reasoning';
  /** Shown beside the reasoning row's segments. */
  label?: string;
  /** Over the models, such as the way to the new ones. */
  lead?: ReactNode;
  children: ReactNode;
}) {
  if (name === 'reasoning') {
    return (
      <div
        data-run-setting={name}
        className="flex min-w-0 shrink-0 items-start gap-2 border-t border-border px-1.5 py-1.5"
      >
        <span
          aria-hidden
          // As tall as one row of segments, so it stays level with the first
          // row when they wrap or a note follows them.
          className="shrink-0 truncate px-2 py-2 text-xs font-medium leading-4 text-secondary [@media(pointer:coarse)]:py-4"
        >
          {label}
        </span>
        <div className="flex min-w-0 flex-1 flex-col gap-1">{children}</div>
      </div>
    );
  }
  if (name === 'agent') {
    return (
      <div
        data-run-setting={name}
        className={`min-w-0 shrink-0 border-b border-border p-1.5 sm:w-44 sm:border-b-0 sm:border-r ${SCROLL_AREA_BOTH}`}
      >
        {children}
      </div>
    );
  }
  return (
    <div data-run-setting={name} className="flex min-h-0 min-w-0 flex-1 flex-col">
      {lead}
      {children}
    </div>
  );
}

/** Model selection stays independent of the task's account control. */
export function TaskRunSettings({
  open,
  onOpenChange,
  config,
  modes,
  model,
  effort,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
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
  const id = useId();
  const { picker } = model;
  const newModels = useNewModels(config, modes.mode === 'subscription');
  const whole = usePopupPart(ModelChoices);
  const waitingId = `${id}-waiting`;
  return (
    <RunSettings
      open={open}
      onOpenChange={onOpenChange}
      runtime={modes.runtime}
      unseen={newModels.unseen}
      waitingId={whole ? undefined : waitingId}
      quiet={!effort.value || effort.value === AUTO_EFFORT}
      summary={runSettingsSummary(t, { value: modes.runtime, labels: modes.agentLabels }, picker, {
        value: effort.value,
        offer: effort.choice.offer,
      })}
    >
      <RunSettingColumns>
        <RunSetting name="agent">
          <ChoiceRows
            // Choosing an agent can move the composer onto a plan or drop a level, so passing one
            // with the arrow keys must not choose it.
            name={`${id}-agent`}
            label={t('composer.agent')}
            value={modes.runtime}
            options={modes.agents}
            optionLabels={modes.agentLabels}
            optionNotes={modes.agentNotes}
            onChange={modes.chooseAgent}
          />
        </RunSetting>
        <RunSetting name="model" lead={whole ? <NewModelsJump unseen={newModels.unseen} /> : null}>
          <ModelChoices
            waitingId={waitingId}
            agent={modes.runtime}
            picker={picker}
            newModels={newModels}
          />
        </RunSetting>
      </RunSettingColumns>
      {effort.choice.offer ? (
        <RunSetting name="reasoning" label={t('composer.reasoning')}>
          <ReasoningChoice
            name={`${id}-reasoning`}
            value={effort.value}
            offer={effort.choice.offer}
            connectionId={effort.connectionId}
            dropped={effort.choice.dropped}
            onChange={effort.choice.choose}
          />
        </RunSetting>
      ) : null}
    </RunSettings>
  );
}
