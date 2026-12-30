'use client';

import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import { FormField } from '@/components/ui/FormField';
import { useConfirm } from '@/components/ui/useConfirm';
import { formatFileSize } from '@/lib/metricFormat';

import { useId, useState } from 'react';
import { createSkill, updateSkill, type SkillApi } from '@/lib/api/skills';
import { useAction } from '@/lib/useAction';
import { useSkillLimits } from './useSkillLimits';
import { SkillDialog, SkillErrorMessage } from './SkillDialog';
import { SkillDefault } from './SkillDefault';
import '@/lib/i18n/dictionaries/skillLibrary';

/** What the fields hold when the editor opens. */
function opening(skill?: SkillApi) {
  return {
    name: skill?.name ?? '',
    description: skill?.description ?? '',
    instructions: skill?.instructions ?? '',
    defaultEnabled: skill?.default_enabled ?? false,
  };
}

export function SkillEditor({
  skill,
  onClose,
  onSaved,
}: {
  skill?: SkillApi;
  onClose: () => void;
  onSaved: (skill: SkillApi) => void;
}) {
  const t = useT();
  const editing = Boolean(skill);
  const limits = useSkillLimits();
  const largest = limits && formatFileSize(limits.max_skill_bytes);
  const formId = useId();
  const [opened] = useState(() => opening(skill));
  const [name, setName] = useState(opened.name);
  const [description, setDescription] = useState(opened.description);
  const [instructions, setInstructions] = useState(opened.instructions);
  const [defaultEnabled, setDefaultEnabled] = useState(opened.defaultEnabled);
  const { busy, error, run } = useAction();
  const { confirm, confirmation } = useConfirm({ cancelLabel: t('skillLibrary.keepEditing') });
  const changed =
    name !== opened.name ||
    description !== opened.description ||
    instructions !== opened.instructions ||
    defaultEnabled !== opened.defaultEnabled;

  async function requestClose() {
    const leaves =
      !changed ||
      (await confirm({
        title: t('skillLibrary.discardTitle'),
        children: t('skillLibrary.discardText'),
        confirmLabel: t('skillLibrary.discard'),
        danger: true,
      }));
    if (leaves) onClose();
  }

  async function save() {
    if (limits && new TextEncoder().encode(instructions).length > limits.max_skill_bytes) {
      throw new Error(
        t('skillLibrary.instructionsTooLarge', { size: formatFileSize(limits.max_skill_bytes) }),
      );
    }
    const content = {
      name: name.trim(),
      description: description.trim(),
      instructions: instructions.trim(),
      default_enabled: defaultEnabled,
    };
    onSaved(
      skill
        ? await updateSkill(skill.id, { ...content, revision: skill.revision })
        : await createSkill({ ...content, source: 'created' }),
    );
  }

  return (
    <SkillDialog
      title={t(editing ? 'skillLibrary.edit' : 'skillLibrary.create')}
      busy={busy}
      // It asks before it drops a change.
      closeOnScrim
      onClose={() => void requestClose()}
      footer={
        <>
          <Button disabled={busy} onClick={() => void requestClose()}>
            {t('skills.cancel')}
          </Button>
          <Button type="submit" look="primary" form={formId} busy={busy}>
            {t(
              busy
                ? 'skillLibrary.saving'
                : editing
                  ? 'skillLibrary.saveChanges'
                  : 'skillLibrary.create',
            )}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        onSubmit={(event) => {
          event.preventDefault();
          void run(save);
        }}
        className="space-y-4"
      >
        <FormField label={t('skillLibrary.name')}>
          {/* Read-only, not disabled, while the skill is saved: Enter here submits it, and a
              disabled field would lose focus. */}
          <input
            required
            maxLength={limits?.max_name_length}
            value={name}
            readOnly={busy}
            onChange={(event) => setName(event.target.value)}
            placeholder={t('skillLibrary.namePlaceholder')}
            className="ui-input w-full"
          />
        </FormField>
        <FormField label={t('skillLibrary.description')} about={t('skillLibrary.descriptionAbout')}>
          <textarea
            required
            maxLength={limits?.max_description_length}
            rows={2}
            value={description}
            disabled={busy}
            onChange={(event) => setDescription(event.target.value)}
            placeholder={t('skillLibrary.descriptionPlaceholder')}
            className="ui-input w-full"
          />
        </FormField>
        <FormField
          label={t('skillLibrary.instructions')}
          hint={
            largest ? t('skillLibrary.markdownUpTo', { size: largest }) : t('skillLibrary.markdown')
          }
        >
          <textarea
            required
            rows={8}
            value={instructions}
            disabled={busy}
            onChange={(event) => setInstructions(event.target.value)}
            placeholder={t('skillLibrary.instructionsPlaceholder')}
            className="ui-input w-full font-mono leading-relaxed"
          />
        </FormField>
        <SkillDefault checked={defaultEnabled} onChange={setDefaultEnabled} disabled={busy} />
        <SkillErrorMessage message={error} />
      </form>
      {confirmation}
    </SkillDialog>
  );
}
