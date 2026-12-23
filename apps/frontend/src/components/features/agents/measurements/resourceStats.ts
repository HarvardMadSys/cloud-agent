import type { Translator } from '@/lib/i18n/translate';
import { formatBytes, formatCpu } from '@/lib/metricFormat';
import type { TurnResources } from '../types';

interface Stat {
  label: string;
  value: string;
}

/** What a sampler measured of an attempt as a whole. A number it did not measure is left out. */
export function resourceStats(resources: TurnResources, t: Translator): Stat[] {
  const net =
    formatBytes(resources.netRxBytes) || formatBytes(resources.netTxBytes)
      ? `↓${formatBytes(resources.netRxBytes) ?? '—'} ↑${formatBytes(resources.netTxBytes) ?? '—'}`
      : null;
  // Disk is deliberately absent: its block io counter can miss a write absorbed above the block
  // layer and read zero (tests/external/test_resource_sampler_live.py).
  return [
    { label: 'CPU', value: formatCpu(resources.cpuUsec) },
    { label: t('measurements.peakMemory'), value: formatBytes(resources.memPeakBytes) },
    { label: t('measurements.network'), value: net },
  ].filter((stat): stat is Stat => Boolean(stat.value));
}
