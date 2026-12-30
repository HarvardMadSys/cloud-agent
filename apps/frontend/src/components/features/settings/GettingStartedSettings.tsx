'use client';

import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { keptComposerConfig } from '@/components/features/agents/composer/keptComposerConfig';
import { useFirstRun, useFirstRunSteps } from '@/components/features/agents/composer/firstRun';
import {
  StepAction,
  leavesForGitHub,
  stepLabel,
  type ShownStep,
} from '@/components/features/agents/composer/GettingStartedSteps';
import { lastAgentConfig } from '@/components/features/agents/lastAgentConfig';
import { useT } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { Button, buttonClass } from '@/components/ui/Button';
import { SettingsGroup, SettingsRow } from '@/components/ui/SettingsRows';
import { StatusText } from '@/components/ui/StatusText';
import '@/lib/i18n/dictionaries/settings';

/** Before `/config` has said which apply, a model included, and which are done. */
const UNKNOWN: ShownStep[] = [{ id: 'task' }, { id: 'connect' }, { id: 'repository' }];

// What each step that leaves for GitHub says first (`GITHUB_STEPS` in GettingStartedSteps).
const GITHUB_ABOUT = {
  connect: 'gettingStarted.connectAbout',
  repository: 'gettingStarted.repositoryAbout',
} as const;

/** The steps; until `/config` is read for them, as the app's last read of it has them. */
function useSteps() {
  const account = useSignedInAccount();
  const steps = useFirstRunSteps();
  const { configRead } = useFirstRun();
  const unknown = steps === null;
  // Before paint. It is taken once the steps have been asked for, and `configRead` changes then.
  useLayoutEffect(() => {
    if (!unknown || !account) return;
    const last = keptComposerConfig(account)?.config ?? lastAgentConfig(account);
    if (last) configRead(last);
  }, [account, unknown, configRead]);
  return steps;
}

/**
 * One step as a row. A step that leaves for GitHub first opens a sentence on what GitHub will be
 * asked, with the button that goes there.
 */
function StepRow({
  step,
  number,
  next,
  waits,
  open,
  onToggle,
}: {
  step: ShownStep;
  number: number;
  /** The first step still ahead: its control stands out. */
  next: boolean;
  /** GitHub can say which repositories only once it is connected. */
  waits: boolean;
  open: boolean;
  onToggle: () => void;
}) {
  const t = useT();
  const { branding } = useSiteConfig();
  const panelId = useId();
  const aboutId = useId();
  // Kept here, not in the panel: closing the step while GitHub is opening must not allow a second
  // trip.
  const trip = useState(false);
  const label = t(stepLabel(step));
  const title = t('settings.gettingStarted.step', { number, step: label });

  if (step.done) {
    return (
      <SettingsRow
        as="li"
        title={
          <>
            <span aria-hidden="true" className="font-normal text-secondary">
              {title}
            </span>
            <span className="sr-only">{t('gettingStarted.stepDone', { step: label })}</span>
          </>
        }
      >
        <span aria-hidden="true" className="inline-flex">
          <StatusText tone="success">{t('settings.gettingStarted.done')}</StatusText>
        </span>
      </SettingsRow>
    );
  }

  const look = next ? 'secondary' : 'ghost';
  const place = next ? 'shrink-0' : 'shrink-0 ui-ghost-end';
  const verb = (
    <>
      <span aria-hidden="true">
        {t(`settings.gettingStarted.act.${step.enable ? 'enable' : step.id}`)}
      </span>
      <span className="sr-only">{label}</span>
    </>
  );

  if (waits) {
    return (
      <SettingsRow as="li" title={<span className="font-normal text-secondary">{title}</span>} />
    );
  }
  if (leavesForGitHub(step.id)) {
    return (
      <SettingsRow
        as="li"
        title={title}
        details={
          open ? (
            <div id={panelId}>
              <p id={aboutId} className="max-w-lg text-pretty text-[13px] leading-5 text-muted">
                {t(GITHUB_ABOUT[step.id], { app_name: branding.appName })}
              </p>
              <StepAction
                step={step.id}
                describedBy={aboutId}
                trip={trip}
                className={`${buttonClass('secondary')} ui-button-held mt-3 shrink-0`}
              >
                {(leaving) =>
                  leaving ? t('connect.leaving') : t('gettingStarted.continueToGitHub')
                }
              </StepAction>
            </div>
          ) : null
        }
      >
        <Button
          look={look}
          aria-expanded={open}
          aria-controls={open ? panelId : undefined}
          onClick={onToggle}
          className={`${place} gap-1.5`}
        >
          {verb}
          <DisclosureChevron open={open} className="text-muted" />
        </Button>
      </SettingsRow>
    );
  }

  return (
    <SettingsRow as="li" title={title}>
      <StepAction step={step.id} className={`${buttonClass(look)} ui-button-held ${place}`}>
        {() => verb}
      </StepAction>
    </SettingsRow>
  );
}

/** The first steps. Until `/config` is in, those every site can have are listed as still ahead. */
export function GettingStartedProgress() {
  const t = useT();
  const steps = useSteps() ?? UNKNOWN;
  const [open, setOpen] = useState<ShownStep['id'] | null>(null);
  const next = steps.find((step) => step.done === false)?.id;
  const connected = steps.some((step) => step.id === 'connect' && step.done);
  return (
    <SettingsGroup as="ol" aria-label={t('gettingStarted.title')}>
      {steps.map((step, index) => (
        <StepRow
          key={step.id}
          step={step}
          number={index + 1}
          next={step.id === next}
          waits={step.id === 'repository' && !connected}
          open={open === step.id}
          onToggle={() => setOpen((current) => (current === step.id ? null : step.id))}
        />
      ))}
    </SettingsGroup>
  );
}

/** A row that brings the guide back for somebody who skipped it with steps still ahead. */
export function GettingStartedSettings() {
  const firstRun = useFirstRun();
  const t = useT();
  const [shown, setShown] = useState(false);
  const shownNote = useRef<HTMLSpanElement>(null);
  const restored = shown && !firstRun.hidden;

  // Keep keyboard focus on the confirmation when Show again is replaced.
  useEffect(() => {
    if (restored) shownNote.current?.focus();
  }, [restored]);

  if (!firstRun.hidden && !shown) return null;

  return (
    <SettingsRow title={t('gettingStarted.title')}>
      {restored ? (
        <span ref={shownNote} role="status" tabIndex={-1} className="inline-flex outline-none">
          <StatusText tone="success">{t('settings.gettingStarted.shown')}</StatusText>
        </span>
      ) : (
        <Button
          onClick={() => {
            firstRun.show();
            setShown(true);
          }}
          className="shrink-0"
        >
          {t('settings.gettingStarted.show')}
        </Button>
      )}
    </SettingsRow>
  );
}
