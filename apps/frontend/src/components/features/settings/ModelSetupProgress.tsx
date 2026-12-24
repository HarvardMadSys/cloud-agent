'use client';

import { useEffect, useRef } from 'react';
import { useT } from '@/components/providers';
import { CrossfadeLabel, useHeldState } from '@/components/ui/CrossfadeLabel';
import { CheckIcon } from '@/components/ui/icons';
import { Spinner } from '@/components/ui/Spinner';
import type { ModelCheckState } from '@/lib/api/modelConnectionEdits';
import type { Translator } from '@/lib/i18n/translate';
import type { ModelSetup } from './modelSetup';
import '@/lib/i18n/dictionaries/modelSetup';

interface Said {
  id: string;
  words: string;
}

function heading({ progress, done }: ModelSetup, t: Translator): Said {
  if (done) return { id: 'done', words: t('modelSetup.done') };
  const usable = progress.stage === 'models' && progress.saved.length > 0;
  return usable
    ? { id: 'usable', words: t('modelSetup.usable') }
    : { id: 'running', words: t('modelSetup.running') };
}

/** What is being done at this moment. Of several models checked at once, the first. */
function activity({ createsAccount, progress, done }: ModelSetup, t: Translator): Said {
  if (progress.stage === 'key') {
    return { id: 'key', words: t(createsAccount ? 'modelSetup.account' : 'modelSetup.key') };
  }
  const { models, saved } = progress;
  if (done) {
    const count = saved.length;
    const key = count === 1 ? 'modelSetup.added.one' : 'modelSetup.added.other';
    return { id: 'done', words: t(key, { count }) };
  }
  const model = models.find(({ state }) => state === 'checking')?.model;
  if (model) return { id: model, words: t('modelSetup.checking', { model }) };
  const over = models.length > 0 && models.every(({ state }) => state === 'checked');
  return over
    ? { id: 'saving', words: t('modelSetup.saving') }
    : { id: 'starting', words: t('modelSetup.starting') };
}

/** One step of the setup: filled once it is over, a light passing along it while it goes on. */
function Segment({ state, className }: { state: ModelCheckState; className: string }) {
  return <span data-state={state} className={`ui-setup-segment ${className}`} />;
}

/**
 * How far setting up the models is: what is being done, and a bar with a part for the key and one
 * for each model. It keeps its height from the press to the end.
 */
export function ModelSetupProgress({ setup }: { setup: ModelSetup }) {
  const t = useT();
  const { progress, done, focus } = setup;
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // The button pressed is gone, and focus with it, unless the owner has put it elsewhere.
    if (focus && document.activeElement === document.body) {
      root.current?.focus({ preventScroll: true });
    }
  }, [focus]);
  const said = heading(setup, t);
  const now = activity(setup, t);
  const line = useHeldState(now, now.id, done);
  const models = progress.stage === 'models' ? progress.models : [];
  const checked = models.filter(({ state }) => state === 'checked').length;
  const keyed = progress.stage !== 'key';
  return (
    <div
      ref={root}
      tabIndex={-1}
      role="group"
      aria-label={t('modelSetup.running')}
      className="min-w-0 outline-none"
    >
      <div className="flex min-w-0 items-center gap-2 text-sm leading-5">
        <span aria-hidden="true" className="grid h-4 w-4 shrink-0 place-items-center">
          {said.id === 'running' ? (
            <Spinner className="text-secondary" />
          ) : (
            <CheckIcon size={16} className="ui-icon-in text-status-success" />
          )}
        </span>
        <span role="status" className="min-w-0 font-medium">
          <CrossfadeLabel id={said.id}>{said.words}</CrossfadeLabel>
        </span>
      </div>
      <div
        role="progressbar"
        aria-label={t('modelSetup.running')}
        aria-valuemin={0}
        aria-valuemax={Math.max(models.length, 1) + 1}
        aria-valuenow={(keyed ? 1 : 0) + checked}
        aria-valuetext={now.words}
        className="mt-3 flex gap-1"
      >
        <Segment state={keyed ? 'checked' : 'checking'} className="flex-[1]" />
        <span className="flex min-w-0 flex-[5] gap-1">
          {models.length ? (
            models.map(({ model, state }) => (
              <Segment key={model} state={state} className="min-w-0 flex-1" />
            ))
          ) : (
            <Segment state={done ? 'checked' : keyed ? 'checking' : 'waiting'} className="flex-1" />
          )}
        </span>
      </div>
      <div className="mt-2 flex min-w-0 items-baseline gap-3 text-[13px] leading-5 text-secondary">
        <CrossfadeLabel id={line.id} className="flex-1">
          {line.words}
        </CrossfadeLabel>
        {models.length && !done ? (
          <span className="ui-enter shrink-0 tabular-nums text-muted">
            {t('modelSetup.count', { checked, total: models.length })}
          </span>
        ) : null}
      </div>
    </div>
  );
}
