import type { AgentJobUsageApi } from '@/lib/api/agents';
import { Section } from '@/components/ui/Section';
import { DATA_ROW, DATA_TABLE, DATA_TD, NUMERIC } from '@/components/ui/dataTable';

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
    { label: 'Input tokens', value: number(runtime.input_tokens) },
    { label: 'Output tokens', value: number(runtime.output_tokens) },
    { label: 'Cache read tokens', value: number(runtime.cache_read_tokens) },
    { label: 'Cost (USD)', value: 'Billed by the owner’s provider' },
  ];

  return (
    <Section id="token-usage-heading" title="Token usage">
      {reported ? (
        <table aria-label="Token usage totals" className={DATA_TABLE}>
          <tbody>
            {rows.map((row) => (
              <tr key={row.label} className={DATA_ROW}>
                <th scope="row" className={`${DATA_TD} pl-0 font-normal text-secondary`}>
                  {row.label}
                </th>
                <td className={`${DATA_TD} pr-0 ${NUMERIC}`}>{row.value}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className={SECTION_TEXT}>
          Unavailable: the agent reported no token usage for this turn.
        </p>
      )}
    </Section>
  );
}
