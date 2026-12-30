'use client';

import type { AgentConfigApi } from '@/lib/api/agents';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand, useLoadWhen } from '@/lib/onDemand';
import { isNamedProject, TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { isFirstVisit, useFirstRun, useGuideOnPage } from './firstRun';
import { SUGGESTIONS_ROOM } from './NewTaskHeading';
import { selectableRepos, type SourceControlNeed } from './repositoryChoice';
import type { StarterPlace, StarterTasks } from './StarterTasks';
import type { Starter } from './suggestionStarter';
import type { ComponentProps } from 'react';

/** The examples, for the page to download once its reader is known to be new. */
const StarterTasksPart = onDemand<ComponentProps<typeof StarterTasks>>(
  () => import('./StarterTasks').then((module) => module.StarterTasks),
  (_, waiting) => (
    <div className={SUGGESTIONS_ROOM}>{waiting.retry ? <PartWaiting {...waiting} /> : null}</div>
  ),
);

/**
 * Whether New task speaks to a newcomer, once the page has what it needs (`loading`), and whether
 * Nimbo leaves the first word to the title, also while it is not known who the reader is. A notice
 * over the box (`needs`, `modelNotice`) names the next step too, so that the sidebar does not.
 */
export function useFirstVisit({
  loading,
  needs,
  modelNotice,
}: {
  loading: boolean;
  needs: SourceControlNeed | null;
  modelNotice: boolean;
}) {
  const firstRun = useFirstRun();
  const firstVisit = !loading && isFirstVisit(firstRun);
  useLoadWhen(firstRun.newcomer, StarterTasksPart);
  useGuideOnPage(firstVisit || needs !== null || modelNotice);
  return { firstVisit, hushed: firstRun.newcomer || firstRun.asking };
}

/**
 * Where an example would run, and the project its press chooses. `''` for none: the reader has
 * several repositories and has to say which. The only one is chosen, since the examples' heading
 * names it and nothing runs before Run.
 */
function starterPlace(config: AgentConfigApi | null, repo: string): [StarterPlace, string] {
  const repos = selectableRepos(config);
  const where = repo || (repos.length > 1 ? '' : (repos[0] ?? TEMPORARY_WORKSPACE));
  if (where === TEMPORARY_WORKSPACE) return ['scratch', where];
  return [where && !isNamedProject(where) ? { repo: where } : 'ownCode', where];
}

/**
 * The guide under the task box on a first visit. It leaves the word to a notice over the box: what
 * `needs` say of GitHub, and it says nothing at all while no task could run.
 */
export function FirstVisitGuide({
  config,
  needs,
  locked,
  modelNotice,
  repo,
  chooseRepository,
  askForRepository,
  task,
  onUse,
}: {
  config: AgentConfigApi | null;
  needs: SourceControlNeed | null;
  /** The service cannot start a task. */
  locked: boolean;
  /** A model has to be connected first. */
  modelNotice: boolean;
  repo: string;
  chooseRepository: (repo: string) => void;
  /** Opens the project menu, which hands the caret back to the task. */
  askForRepository: () => void;
  task: string;
  onUse: (starter: Starter) => void;
}) {
  if (locked || modelNotice) return null;
  const [place, where] = starterPlace(config, repo);
  return (
    <StarterTasksPart
      place={place}
      offersGitHub={!needs && !config?.github_connected && Boolean(config?.github_install_url)}
      task={task}
      onUse={(starter) => {
        onUse(starter);
        if (!where) askForRepository();
        else if (where !== repo) chooseRepository(where);
      }}
    />
  );
}
