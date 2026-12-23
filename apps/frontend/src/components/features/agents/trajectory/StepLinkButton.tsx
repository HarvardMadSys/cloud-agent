'use client';

import { useState } from 'react';
import toast from 'react-hot-toast';

import { useT } from '@/components/providers';
import { CopyMark, useCopy } from '@/components/ui/CopyFeedback';
import { announce } from '@/lib/announce';
import { stepLink } from './trajectoryNavigation';
import type { TrajectoryStep } from './trajectorySteps';
import { IconButton } from '@/components/ui/IconButton';

const LINK_ICON = (
  <path
    strokeLinecap="round"
    strokeLinejoin="round"
    d="M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 0 0-5.66-5.66l-1 1M14 10a4 4 0 0 0-5.66 0l-3 3a4 4 0 0 0 5.66 5.66l1-1"
  />
);

/** Copies this page's address with the step's fragment. */
export function StepLinkButton({ step }: { step: TrajectoryStep }) {
  const t = useT();
  const { state, copy } = useCopy();
  // The check is for the step copied, not for the next one shown in its place.
  const [taken, setTaken] = useState<string>();
  const press = async () => {
    setTaken(step.key);
    const what = t('stepDetails.stepLink');
    if (await copy(stepLink(step))) announce(t('stepDetails.copied', { what }));
    else toast.error(t('stepDetails.copyFailed', { what: what.toLowerCase() }));
  };
  const label = t('stepDetails.copyLink');
  return (
    <IconButton onClick={() => void press()} label={label} tip={label} size="sm">
      <CopyMark copied={state === 'copied' && taken === step.key} icon={LINK_ICON} size="h-4 w-4" />
    </IconButton>
  );
}
