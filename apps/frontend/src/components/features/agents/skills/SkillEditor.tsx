'use client';

import { FormField } from '@/components/ui/FormField';
import { formatBytes } from '@/lib/attachmentLimits';

import { getErrorMessage } from '@/lib/utils/errors';

import { useId, useState, type FormEvent } from 'react';
import { createSkill, updateSkill, type SkillApi } from '@/lib/api/skills';
import { useSkillLimits } from './useSkillLimits';
import {
  SkillDefault,
  SkillDialog,
  SkillErrorMessage,
  SKILL_BUSY,
  SKILL_BUTTON,
  SKILL_PRIMARY,
} from './SkillDialog';

export function SkillEditor({
  skill,
  onClose,
  onSaved,
}: {
  skill?: SkillApi;
  onClose: () => void;
  onSaved: (skill: SkillApi) => void;
}) {
  const editing = Boolean(skill);
  const limits = useSkillLimits();
  const formId = useId();
  const [name, setName] = useState(skill?.name ?? '');
  const [description, setDescription] = useState(skill?.description ?? '');
  const [instructions, setInstructions] = useState(skill?.instructions ?? '');
  const [defaultEnabled, setDefaultEnabled] = useState(skill?.default_enabled ?? false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setError(null);
    if (limits && new TextEncoder().encode(instructions).length > limits.max_skill_bytes) {
      setError(`Skill instructions must be no larger than ${formatBytes(limits.max_skill_bytes)}.`);
      return;
    }
    setBusy(true);
    const content = {
      name: name.trim(),
      description: description.trim(),
      instructions: instructions.trim(),
      default_enabled: defaultEnabled,
    };
    try {
      const result = skill
        ? await updateSkill(skill.id, { ...content, revision: skill.revision })
        : await createSkill({ ...content, source: 'created' });
      onSaved(result);
    } catch (cause) {
      setError(getErrorMessage(cause));
    } finally {
      setBusy(false);
    }
  }

  return (
    <SkillDialog
      title={editing ? 'Edit skill' : 'Create skill'}
      description="Turn a repeatable workflow into reusable instructions."
      busy={busy}
      onClose={onClose}
      footer={
        <>
          <button type="button" className={SKILL_BUTTON} disabled={busy} onClick={onClose}>
            Cancel
          </button>
          <button
            type="submit"
            form={formId}
            className={`${SKILL_PRIMARY} ${SKILL_BUSY}`}
            aria-disabled={busy}
          >
            {busy ? 'Saving…' : editing ? 'Save changes' : 'Create skill'}
          </button>
        </>
      }
    >
      <form id={formId} onSubmit={(event) => void save(event)} className="space-y-4">
        <FormField label="Name">
          {/* Read-only, not disabled, while the skill is saved: Enter here submits it, and a
              disabled field would lose focus. */}
          <input
            required
            maxLength={limits?.max_name_length}
            value={name}
            readOnly={busy}
            onChange={(event) => setName(event.target.value)}
            placeholder="e.g. Code review"
            className="ui-input w-full"
          />
        </FormField>
        <FormField
          label="Description"
          hint="Help the agent understand when this skill is relevant."
        >
          <textarea
            required
            maxLength={limits?.max_description_length}
            rows={2}
            value={description}
            disabled={busy}
            onChange={(event) => setDescription(event.target.value)}
            placeholder="When should the agent use this skill?"
            className="ui-input w-full"
          />
        </FormField>
        <FormField
          label="Instructions"
          hint={
            <>
              Markdown supported{limits ? ` · up to ${formatBytes(limits.max_skill_bytes)}` : ''}.
            </>
          }
        >
          <textarea
            required
            rows={8}
            value={instructions}
            disabled={busy}
            onChange={(event) => setInstructions(event.target.value)}
            placeholder="Describe the steps, conventions, and expected output…"
            className="ui-input w-full font-mono leading-relaxed"
          />
        </FormField>
        <SkillDefault checked={defaultEnabled} onChange={setDefaultEnabled} disabled={busy} />
        <SkillErrorMessage message={error} />
      </form>
    </SkillDialog>
  );
}
