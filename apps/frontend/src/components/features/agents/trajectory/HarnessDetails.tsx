'use client';

// The harness a lifecycle event reported, quoted from the stored record. Claude Code never puts its
// system prompt on the wire, and the System Prompt tab says so.

import { useT } from '@/components/providers';
import { About } from '@/components/ui/About';
import { Callout } from '@/components/ui/Callout';
import { DetailSection, EmptyNote, TabPanel, TruncationNote } from './StepDetailParts';
import { Fact, Facts } from '@/components/ui/Facts';
import type { HarnessInventory, TrajectoryStep } from './trajectorySteps';

import type { HarnessTab } from './trajectoryInspectorTabs';

/** A value the runtime reported, or the fact that it reported none. */
function Reported({ value, mono = true }: { value: string | null; mono?: boolean }) {
  const t = useT();
  if (value === null) {
    return <span className="text-muted">{t('stepDetails.notRecorded')}</span>;
  }
  return <span className={mono ? 'font-mono' : undefined}>{value}</span>;
}

function ToolNames({ harness }: { harness: HarnessInventory }) {
  const t = useT();
  if (harness.tools.length === 0) {
    return <EmptyNote>{t('stepDetails.noTools')}</EmptyNote>;
  }
  return (
    <ul className="flex flex-wrap gap-1">
      {harness.tools.map((name) => (
        <li
          key={name}
          className="rounded border border-gray-200 px-1.5 py-0.5 font-mono text-[12px] text-gray-700 dark:border-white/10 dark:text-gray-300"
        >
          {name}
        </li>
      ))}
    </ul>
  );
}

export function HarnessDetails({ step, tab }: { step: TrajectoryStep; tab: HarnessTab }) {
  const t = useT();
  const idPrefix = `step-${step.key}`;
  const harness = step.harness;
  const payload = step.sourceEvents[0]?.payload ?? {};
  if (!harness) {
    return (
      <TabPanel idPrefix={idPrefix} tab={tab}>
        <EmptyNote>{t('stepDetails.noHarness')}</EmptyNote>
      </TabPanel>
    );
  }

  if (tab === 'tools') {
    return (
      <TabPanel idPrefix={idPrefix} tab="tools">
        <TruncationNote payload={payload} />
        <DetailSection
          title={t('stepDetails.toolsReported', { count: harness.tools.length })}
          about={t('stepDetails.toolsNote')}
        >
          <ToolNames harness={harness} />
        </DetailSection>
        {harness.toolsTruncated ? (
          <Callout as="p" role="note" className="text-[12px]">
            {t(
              harness.tools.length === 1
                ? 'stepDetails.toolsTruncated.one'
                : 'stepDetails.toolsTruncated.other',
              { count: harness.tools.length },
            )}
          </Callout>
        ) : null}
        {harness.mcpServers.length ? (
          <DetailSection title={t('stepDetails.mcpServers')}>
            <Facts look="small">
              {harness.mcpServers.map((server) => (
                <Fact key={server.name} label={server.name}>
                  <Reported value={server.status} />
                </Fact>
              ))}
            </Facts>
          </DetailSection>
        ) : null}
      </TabPanel>
    );
  }

  return (
    <TabPanel idPrefix={idPrefix} tab="systemPrompt">
      <TruncationNote payload={payload} />
      <EmptyNote>{t('stepDetails.noSystemPrompt')}</EmptyNote>
      <Facts look="small">
        <Fact label={t('stepDetails.runtimeVersion')}>
          <Reported value={harness.runtimeVersion} />
        </Fact>
        <Fact label={t('stepDetails.model')}>
          <Reported value={harness.model} />
        </Fact>
        <Fact
          label={
            <>
              {t('stepDetails.permissionMode')}{' '}
              <About name={t('stepDetails.permissionMode')}>
                {t('stepDetails.permissionNote')}
              </About>
            </>
          }
        >
          <Reported value={harness.permissionMode} />
        </Fact>
      </Facts>
    </TabPanel>
  );
}
