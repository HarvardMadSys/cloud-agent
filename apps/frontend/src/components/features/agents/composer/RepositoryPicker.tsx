'use client';

import { useId, useRef } from 'react';
import { PopupChevron } from '@/components/ui/PopupChevron';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { GitHubMark } from '@/components/ui/icons';
import { useDismissOutside } from '@/components/ui/useDismissOutside';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import { useT } from '@/components/providers';
import type { NamedProjectApi } from '@/lib/api/projects';
import { isNamedProject, namedProjectId, TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { onDemand } from '@/lib/onDemand';
import { MultiRepoProjectMark } from '../projects/ProjectIcons';
import { TOOLBAR_CONTROL } from './composerMenuStyles';
import { splitRepository, TemporaryMark } from './RepositoryLabel';
import type { RepositoryPanelProps } from './RepositoryPanel';

const Panel = onDemand<RepositoryPanelProps>(
  () => import('./RepositoryPanel').then((module) => module.RepositoryPanel),
  ({ panel, id }, waiting) => (
    <div ref={panel} id={id} className="absolute z-50 rounded-lg bg-surface p-3 shadow-lg">
      <PartWaiting {...waiting} />
    </div>
  ),
);

const PROJECT_INK = 'group-data-[chosen=true]:text-muted';

function resolvePickerTrigger(
  value: string,
  namedProjects: readonly NamedProjectApi[],
  t: ReturnType<typeof useT>,
) {
  if (value === TEMPORARY_WORKSPACE) {
    const shown = t('temporaryWorkspace.name');
    return {
      temporary: true,
      named: false,
      shown,
      triggerLabel: shown,
      triggerTitle: t('temporaryWorkspace.optionHint'),
    };
  }
  if (isNamedProject(value)) {
    const selectedProject = namedProjects.find((project) => project.id === namedProjectId(value));
    const shown = selectedProject?.name ?? t('projects.unnamed');
    const summary = selectedProject?.repositories.map((item) => item.repo).join(', ');
    return {
      temporary: false,
      named: true,
      shown,
      triggerLabel: shown,
      triggerTitle: selectedProject && summary ? `${selectedProject.name} (${summary})` : shown,
    };
  }
  const [, name] = splitRepository(value);
  return {
    temporary: false,
    named: false,
    shown: value,
    triggerLabel: value ? name : t('composer.repositoryPlaceholder'),
    triggerTitle: value || t('composer.repositoryPlaceholder'),
  };
}

function PickerTriggerIcon({ temporary, named }: { temporary: boolean; named: boolean }) {
  if (temporary) return <TemporaryMark className={`h-4 w-4 shrink-0 ${PROJECT_INK}`} />;
  if (named) return <MultiRepoProjectMark className={`h-4 w-4 shrink-0 ${PROJECT_INK}`} />;
  return <GitHubMark className={PROJECT_INK} />;
}

type Props = Omit<RepositoryPanelProps, 'id' | 'panel' | 'trigger'> & { open: boolean };

export function RepositoryPicker({ open, ...props }: Props) {
  const { value, namedProjects = [], onOpenChange } = props;
  const t = useT();
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  useDismissOutside(open, [panel, trigger], () => onOpenChange(false));
  useTopLayerEscape(open, () => onOpenChange(false), trigger);

  const { temporary, named, shown, triggerLabel, triggerTitle } = resolvePickerTrigger(
    value,
    namedProjects,
    t,
  );
  return (
    <>
      <button
        ref={trigger}
        type="button"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-label={`${t('composer.repository')}: ${shown || t('composer.repositoryPlaceholder')}`}
        title={triggerTitle}
        onPointerEnter={preloadPanel}
        onFocus={preloadPanel}
        onClick={() => onOpenChange(!open)}
        data-chosen={Boolean(value)}
        className={`ui-focus-ring group inline-flex min-w-0 max-w-full items-center font-medium ui-press-wide hover:bg-surface-hover [@media(pointer:coarse)]:min-h-11 ${TOOLBAR_CONTROL} ${
          open ? 'bg-surface-hover' : ''
        } ${value ? 'text-foreground' : 'text-accent'}`}
      >
        <PickerTriggerIcon temporary={temporary} named={named} />
        {/* The name alone: the owner repeats across most rows and would take the room the name
            needs. */}
        <span className="min-w-0 max-w-[16rem] truncate">{triggerLabel}</span>
        <PopupChevron open={open} />
      </button>
      {open ? <Panel {...props} id={id} trigger={trigger} panel={panel} /> : null}
    </>
  );
}

function preloadPanel() {
  Panel.load().catch(() => undefined);
}
