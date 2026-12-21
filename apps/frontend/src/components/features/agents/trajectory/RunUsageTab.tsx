'use client';

// The run panel's Usage tab: what the agent reported about one turn's model
// calls. Input tokens include the cache, as on every other screen
// (`reportedInput`); the cache rows are parts of them, not additions.

import { useT } from '@/components/providers';
import type { AgentJobUsageApi } from '@/lib/api/agents';

import { DetailRow, DetailRows, DetailSection, EmptyNote, recordedCount } from './StepDetailParts';
import { usageSourceKey } from '../composer/providedModels';
import { reportedInput } from '../conversation/reportedInput';
import { ErrorText } from '@/components/ui/ErrorText';

/** A provided-model turn says it ran on this deployment's key; an owner's turn shows nothing. */
function UsageSourceRow({ usage }: { usage: Parameters<typeof usageSourceKey>[0] }) {
  const t = useT();
  const sourceKey = usageSourceKey(usage);
  if (!sourceKey) return null;
  return (
    <DetailRows>
      <DetailRow label={t('runDetails.cost')}>{t(sourceKey)}</DetailRow>
    </DetailRows>
  );
}

/** The Usage tab's content, for the panel that holds it. */
export function RunUsageTab({
  turnNo,
  usage,
  loaded,
  error,
}: {
  turnNo: number;
  usage: AgentJobUsageApi | null;
  /** Whether a snapshot, or the absence of one, is in hand. */
  loaded: boolean;
  /** Why the last read failed, in the language on screen. */
  error: string | null;
}) {
  const t = useT();
  if (!loaded) {
    return <EmptyNote>{t('runDetails.loadingUsage')}</EmptyNote>;
  }
  if (!usage) {
    return <EmptyNote>{error ?? t('runDetails.noUsage')}</EmptyNote>;
  }
  const input = reportedInput(usage.runtime);
  const own = input !== null && !input.withCache;
  // Whether the cache is part of an agent's own input count is not known.
  const cacheTip = (key: 'metric.cacheRead' | 'metric.cacheWrite') =>
    t(own ? 'metric.cacheUnknown' : key);
  return (
    <>
      <h4 className="text-[12px] font-medium uppercase tracking-wide text-gray-500 dark:text-gray-400">
        {t('runDetails.usageTitle', { number: turnNo })}
      </h4>
      {error ? <ErrorText className="text-[12px]">{error}</ErrorText> : null}
      <UsageSourceRow usage={usage} />
      <DetailSection title={t('runDetails.reported')}>
        <DetailRows>
          <DetailRow
            label={t(own ? 'runDetails.inputRaw' : 'runDetails.inputTokens')}
            tip={t(own ? 'metric.inputRaw' : 'metric.inputTokens')}
          >
            {recordedCount(input?.tokens, t)}
          </DetailRow>
          <DetailRow label={t('stepDetails.outputTokens')}>
            {recordedCount(usage.runtime.output_tokens, t)}
          </DetailRow>
          <DetailRow label={t('runDetails.cacheRead')} tip={cacheTip('metric.cacheRead')}>
            {recordedCount(usage.runtime.cache_read_tokens, t)}
          </DetailRow>
          <DetailRow label={t('runDetails.cacheWrite')} tip={cacheTip('metric.cacheWrite')}>
            {recordedCount(usage.runtime.cache_write_tokens, t)}
          </DetailRow>
        </DetailRows>
        <p className="text-[12px] text-muted">{t('runDetails.usageNote')}</p>
      </DetailSection>
    </>
  );
}
