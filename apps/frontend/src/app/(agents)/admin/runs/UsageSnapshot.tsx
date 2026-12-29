import type { AgentJobUsageApi } from '@/lib/api/agents';
import { Section } from '@/components/ui/Section';
import { Fact, Facts } from '@/components/ui/Facts';

import { number } from '../shared';
import { SECTION_TEXT } from './detail';

/**
 * Pure presentation: what the turn's agent reported, and who bills it. When
 * the agent reported nothing, one line says so instead of a column of gaps.
 */
export function UsageSnapshot({ usage }: { usage: AgentJobUsageApi }) {
  const { runtime } = usage;
  const reported = [runtime.input_tokens, runtime.output_tokens, runtime.cache_read_tokens].some(
    (value) => typeof value === 'number',
  );
  const rows = [
    { label: 'Input', value: number(runtime.input_tokens) },
    { label: 'Output', value: number(runtime.output_tokens) },
    { label: 'Read from cache', value: number(runtime.cache_read_tokens) },
    { label: 'Cost', value: 'Billed by the owner’s provider' },
  ];

  return (
    <Section id="tokens-heading" title="Tokens">
      {reported ? (
        <Facts label="Tokens">
          {rows.map((row) => (
            <Fact key={row.label} label={row.label}>
              {row.value}
            </Fact>
          ))}
        </Facts>
      ) : (
        <p className={SECTION_TEXT}>The agent reported no token usage for this turn.</p>
      )}
    </Section>
  );
}
