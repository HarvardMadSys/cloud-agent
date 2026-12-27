'use client';

import '@/lib/i18n/dictionaries/projects';

import { useState } from 'react';
import { useT } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import {
  deleteNamedProject,
  type NamedProjectApi,
  type ProjectConversationsAction,
} from '@/lib/api/projects';
import { failure, say } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';

export function DeleteProjectDialog({
  project,
  onClose,
  onDeleted,
}: {
  project: Pick<NamedProjectApi, 'id' | 'name'>;
  onClose: () => void;
  onDeleted?: (action: ProjectConversationsAction) => void;
}) {
  const t = useT();
  const [action, setAction] = useState<ProjectConversationsAction>('keep');
  const { busy, error, run } = useAction((cause) => say(t, failure(cause, 'common.failed')));

  const options: { value: ProjectConversationsAction; label: string }[] = [
    { value: 'keep', label: t('projects.deleteKeep') },
    { value: 'archive', label: t('projects.deleteArchive') },
    { value: 'delete', label: t('projects.deletePurge') },
  ];

  return (
    <DialogFrame
      size="md"
      title={t('projects.deleteTitle', { name: project.name })}
      description={t('projects.deleteHint')}
      closeLabel={t('projects.close')}
      onClose={() => {
        if (!busy) onClose();
      }}
      busy={busy}
      footer={
        <>
          <button
            type="button"
            disabled={busy}
            onClick={onClose}
            className="ui-button ui-button-secondary"
          >
            {t('projects.cancel')}
          </button>
          <button
            type="button"
            aria-disabled={busy}
            aria-busy={busy}
            onClick={() =>
              void run(async () => {
                await deleteNamedProject(project.id, action);
                onDeleted?.(action);
                onClose();
              })
            }
            className="ui-button ui-button-danger ui-button-held"
          >
            {t(busy ? 'projects.deleting' : 'projects.deleteConfirm')}
          </button>
        </>
      }
    >
      <fieldset disabled={busy} className="space-y-2 text-sm">
        <legend className="sr-only">{t('projects.deleteHint')}</legend>
        {options.map((opt) => (
          <label
            key={opt.value}
            className={`flex cursor-pointer items-start gap-2.5 rounded-lg border px-3 py-2.5 transition-colors ${
              action === opt.value
                ? 'border-accent bg-accent-subtle/40'
                : 'border-border hover:bg-surface-hover'
            }`}
          >
            <input
              type="radio"
              name="project-delete-conversations"
              value={opt.value}
              checked={action === opt.value}
              onChange={() => setAction(opt.value)}
              className="mt-0.5"
            />
            <span className="text-foreground">{opt.label}</span>
          </label>
        ))}
      </fieldset>
      {error ? (
        <ErrorText role="alert" className="mt-3 text-xs">
          {error}
        </ErrorText>
      ) : null}
    </DialogFrame>
  );
}
