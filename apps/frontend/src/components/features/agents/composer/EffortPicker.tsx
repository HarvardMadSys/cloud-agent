'use client';

import { useT } from '@/components/providers';
import type { ModelEffortOfferApi } from '@/lib/api/agents';
import { AUTO_EFFORT, effortLabel } from './effort';
import { Picker } from './Picker';
import { isProvidedId, isSubscriptionId } from './providedModels';

/** Why only Auto is offered, for the source the model runs on; `''` when levels are. */
function autoOnlyNote(
  offer: ModelEffortOfferApi,
  connectionId: string | null,
  t: ReturnType<typeof useT>,
): string {
  if (offer.status === 'supported') return '';
  if (isSubscriptionId(connectionId)) return t('effort.subscription');
  if (offer.status === 'unsupported') return t('effort.unsupported');
  return t(isProvidedId(connectionId) ? 'effort.unknownProvided' : 'effort.unknown');
}

/**
 * The reasoning control: Auto, then the levels the model's provider declares
 * for this agent, each named in sentence case ("High", "Extra high"). Compact,
 * it reads "Reasoning: Auto", since a bare level does not say what it is.
 * Auto is the provider's default and is always there. When the
 * provider declares nothing, or nothing this agent can send, Auto is all that
 * is offered and a short note says which. Levels the provider has yet to declare
 * are read again in Settings for the owner's own connection, and by the
 * administrator for a model the deployment provides, so the note names whichever
 * `connectionId` is. On the owner's own plan, a model whose vendor documents no
 * level runs at Auto alone, the agent choosing its level, and the note says
 * that. A level the owner had picked that the newly chosen model does not
 * offer is named once (`dropped`). Nothing renders while there is no runnable
 * model to ask about. As a `field` (the new task's settings panel), it fills
 * its row and its notes go under it.
 */
export function EffortPicker({
  label,
  value,
  offer,
  connectionId,
  onChange,
  dropped = '',
  compact = true,
  variant = 'compact',
}: {
  label: string;
  /** `''` is Auto. */
  value: string;
  offer: ModelEffortOfferApi | null;
  /** The source the model runs on: the owner's own connection, or a provided one. */
  connectionId: string | null;
  onChange: (next: string) => void;
  dropped?: string;
  compact?: boolean;
  variant?: 'compact' | 'field';
}) {
  const t = useT();
  if (!offer) return null;
  const options = [AUTO_EFFORT, ...(offer.status === 'supported' ? offer.levels : [])];
  const chosen = value || AUTO_EFFORT;
  // The chosen level too: an inherited one is shown by name until it is dropped.
  const labels = Object.fromEntries(
    [chosen, ...options].map((level) => [level, effortLabel(level, t)]),
  );
  const note = autoOnlyNote(offer, connectionId, t);
  const field = variant === 'field';
  return (
    <span
      className={
        field ? 'flex min-w-0 flex-col gap-1' : 'inline-flex min-w-0 flex-wrap items-center gap-1'
      }
      title={note || undefined}
    >
      <Picker
        compact={compact && !field}
        variant={variant}
        label={label}
        prefix={compact && !field ? t('effort.prefix') : undefined}
        value={chosen}
        options={options}
        optionLabels={labels}
        onChange={(next) => onChange(next === AUTO_EFFORT ? '' : next)}
      />
      {/* The title and the hidden note keep it where a narrow composer leaves it out. */}
      {note ? (
        <span data-composer-optional="" className="text-xs text-muted">
          {t('effort.autoOnly')}
        </span>
      ) : null}
      {note ? <span className="sr-only">{note}</span> : null}
      {dropped ? (
        <span role="status" className="text-xs text-status-warning">
          {t('effort.dropped', { level: effortLabel(dropped, t) })}
        </span>
      ) : null}
    </span>
  );
}
