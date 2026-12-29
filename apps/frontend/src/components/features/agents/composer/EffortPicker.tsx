'use client';

import { useT } from '@/components/providers';
import type { ModelEffortOfferApi } from '@/lib/api/agents';
import { AUTO_EFFORT, effortLabel } from '@/components/features/agents/models/effort';
import { Picker } from './Picker';
import { isProvidedId, isSubscriptionId } from '@/components/features/agents/models/providedModels';

/** Why only Auto is offered, for the source the model runs on; `''` when levels are. */
export function autoOnlyNote(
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
 * The reasoning control: Auto, then the levels the model's provider declares for this agent, with a
 * note where only Auto is offered. `dropped` names a picked level the newly chosen model does not
 * offer. Nothing renders without a runnable model to ask about.
 */
export function EffortPicker({
  label,
  value,
  offer,
  connectionId,
  onChange,
  dropped = '',
  compact = true,
}: {
  label: string;
  /** `''` is Auto. */
  value: string;
  offer: ModelEffortOfferApi | null;
  connectionId: string | null;
  onChange: (next: string) => void;
  dropped?: string;
  compact?: boolean;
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
  return (
    <span className="inline-flex min-w-0 flex-wrap items-center gap-1" title={note || undefined}>
      <Picker
        compact={compact}
        label={label}
        prefix={compact ? t('effort.prefix') : undefined}
        value={chosen}
        options={options}
        optionLabels={labels}
        onChange={(next) => onChange(next === AUTO_EFFORT ? '' : next)}
      />
      {/* The title and the hidden note keep it where a narrow composer leaves it out. */}
      {note ? (
        <span data-composer-optional="" className="text-xs text-secondary">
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
