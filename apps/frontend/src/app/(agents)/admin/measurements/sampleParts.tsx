import { StatusText } from '@/components/ui/StatusText';
import type { MeasurementSummary } from '@/lib/api/adminMeasurements';

import { duration, sampleResult } from './present';

/** How a sample ended. Only one that failed or was partly measured stands out. */
export function SampleResult({ of }: { of: MeasurementSummary }) {
  const { label, tone, title } = sampleResult(of);
  if (tone === 'ok')
    return (
      <span className="text-secondary" title={title}>
        {label}
      </span>
    );
  return (
    <StatusText tone={tone === 'warn' ? 'warning' : 'error'}>
      <span title={title}>{label}</span>
    </StatusText>
  );
}

export function SampleDuration({ of }: { of: MeasurementSummary }) {
  const { display, exact } = duration(of.duration_us);
  return (
    <span className="whitespace-nowrap" title={exact ?? undefined}>
      {display}
    </span>
  );
}
