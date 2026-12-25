'use client';

import { useEffect, useState } from 'react';
import { useSignedInAccount, useT } from '@/components/providers';
import { say } from '@/lib/i18n/translate';
import {
  deleteSkill,
  getSkill,
  updateSkill,
  type SkillApi,
  type SkillSummaryApi,
} from '@/lib/api/skills';
import { useAction } from '@/lib/useAction';
import { SkillDefault, SkillDialog, SkillErrorMessage, SKILL_BUTTON } from './SkillDialog';
import { SkillEditor } from './SkillEditor';
import { SkillImportDialog } from './SkillImportDialog';
import { useSkillLibrary } from './useSkillLibrary';
import { SkillRow, SOURCE_LABELS, type SkillAction } from './SkillRow';
import {
  SettingsLoading,
  SettingsGroup,
  SettingsRow,
  SettingsSection,
} from '@/components/features/settings/layout';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { CodeBox } from '@/components/ui/CodeBox';

function SkillDetailsFooter({
  skill,
  removing,
  busy,
  onStartRemove,
  onCancelRemove,
  onConfirmRemove,
  onEdit,
  onClose,
}: {
  skill: SkillApi;
  removing: boolean;
  busy: boolean;
  onStartRemove: () => void;
  onCancelRemove: () => void;
  onConfirmRemove: () => void;
  onEdit: (skill: SkillApi) => void;
  onClose: () => void;
}) {
  if (removing) {
    return (
      <>
        <p className="w-full pb-2 text-sm leading-6 text-secondary">
          Remove this skill from your library? Existing conversations keep their saved version.
        </p>
        <button type="button" disabled={busy} onClick={onCancelRemove} className={SKILL_BUTTON}>
          Cancel
        </button>
        <button
          type="button"
          aria-disabled={busy}
          aria-busy={busy}
          onClick={onConfirmRemove}
          className="ui-button ui-button-danger ui-button-held"
        >
          {busy ? 'Removing…' : 'Confirm removal'}
        </button>
      </>
    );
  }
  return (
    <>
      <button
        type="button"
        disabled={busy}
        onClick={onStartRemove}
        className="ui-button ui-button-ghost mr-auto text-status-error"
      >
        Remove skill
      </button>
      {skill.source !== 'github' ? (
        <button
          type="button"
          disabled={busy}
          onClick={() => onEdit(skill)}
          className={SKILL_BUTTON}
        >
          Edit skill
        </button>
      ) : null}
      <button
        type="button"
        disabled={busy}
        onClick={onClose}
        className="ui-button ui-button-primary"
      >
        Done
      </button>
    </>
  );
}

function SkillDetails({
  summary,
  action,
  onSaved,
  onClose,
  onEdit,
  onChanged,
  onRemoved,
}: {
  summary: SkillSummaryApi;
  action: SkillAction;
  onSaved: (skill: SkillApi) => void;
  onClose: () => void;
  onEdit: (skill: SkillApi) => void;
  onChanged: (skill: SkillApi) => void;
  onRemoved: (id: number) => void;
}) {
  const [skill, setSkill] = useState<SkillApi | null>(null);
  const [loading, setLoading] = useState(true);
  const { busy, error, run, fail, clear } = useAction();
  const [removing, setRemoving] = useState(action === 'remove');
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let current = true;
    setLoading(true);
    clear();
    getSkill(summary.id)
      .then((result) => {
        if (current) setSkill(result);
      })
      .catch((cause) => {
        if (current) fail(cause);
      })
      .finally(() => {
        if (current) setLoading(false);
      });
    return () => {
      current = false;
    };
  }, [summary.id, retry, clear, fail]);

  async function changeDefault({ id, revision }: SkillApi, value: boolean) {
    const updated = await updateSkill(id, { revision, default_enabled: value });
    setSkill(updated);
    onChanged(updated);
  }

  async function remove({ id, revision }: SkillApi) {
    await deleteSkill(id, revision);
    onRemoved(id);
  }

  if (skill && action === 'edit') {
    return <SkillEditor skill={skill} onClose={onClose} onSaved={onSaved} />;
  }

  return (
    <SkillDialog
      title={skill?.name ?? summary.name}
      description={skill?.description ?? summary.description}
      busy={busy}
      onClose={onClose}
      footer={
        skill && !loading ? (
          <SkillDetailsFooter
            skill={skill}
            removing={removing}
            busy={busy}
            onStartRemove={() => setRemoving(true)}
            onCancelRemove={() => setRemoving(false)}
            onConfirmRemove={() => void run(() => remove(skill))}
            onEdit={onEdit}
            onClose={onClose}
          />
        ) : undefined
      }
    >
      {loading ? (
        <LoadingLine>Loading skill…</LoadingLine>
      ) : skill ? (
        <>
          <div className="flex flex-wrap items-center gap-2 text-xs text-secondary">
            <span>{SOURCE_LABELS[skill.source]}</span>
            <span>· Version {skill.content_revision ?? skill.revision}</span>
            {skill.source_revision ? <span>· {skill.source_revision.slice(0, 7)}</span> : null}
          </div>
          {skill.source_url ? (
            <a
              href={skill.source_url}
              target="_blank"
              rel="noreferrer"
              className="ui-focus-ring mt-2 block break-all rounded text-xs ui-link"
            >
              {skill.source_url}
            </a>
          ) : null}
          <h3 className="mt-5 text-sm font-medium text-foreground">Instructions</h3>
          <CodeBox label="Instructions" className="mt-2">
            {skill.instructions}
          </CodeBox>
          <SkillDefault
            checked={skill.default_enabled}
            onChange={(value) => void run(() => changeDefault(skill, value))}
            disabled={removing}
            busy={busy}
          />
        </>
      ) : null}
      <SkillErrorMessage message={error} />
      {error ? (
        <button
          type="button"
          onClick={() => {
            setRemoving(false);
            setRetry((value) => value + 1);
          }}
          disabled={busy}
          className={`${SKILL_BUTTON} mt-3`}
        >
          Refresh skill
        </button>
      ) : null}
    </SkillDialog>
  );
}

type DialogState =
  | { kind: 'create'; skill?: SkillApi }
  | { kind: 'import' }
  | { kind: 'detail'; skill: SkillSummaryApi; action: SkillAction }
  | null;

export function SkillsSection() {
  const t = useT();
  const { skills, setSkills, loading, error, reload } = useSkillLibrary(useSignedInAccount());
  const [dialog, setDialog] = useState<DialogState>(null);
  const { busy, error: mutationError, run, clear } = useAction();
  const [notice, setNotice] = useState<string | null>(null);

  function changed(skill: SkillApi) {
    setSkills((rows) =>
      [...rows.filter((row) => row.id !== skill.id), skill].sort((a, b) =>
        a.name.localeCompare(b.name),
      ),
    );
  }
  function saved(skill: SkillApi) {
    changed(skill);
    setDialog(null);
    clear();
    setNotice(`${skill.name} saved to your skills.`);
  }
  async function toggle(skill: SkillSummaryApi) {
    setNotice(null);
    try {
      changed(
        await updateSkill(skill.id, {
          revision: skill.revision,
          default_enabled: !skill.default_enabled,
        }),
      );
      setNotice('Defaults updated for new tasks.');
    } catch (cause) {
      void reload();
      throw cause;
    }
  }

  const listed = !loading && !error && skills.length > 0;
  const listError = mutationError || (error && say(t, error));
  return (
    <div lang="en">
      <SettingsSection
        id="skills-heading"
        title={
          listed ? (
            <>
              Skills <span className="tabular-nums">· {skills.length}</span>
            </>
          ) : (
            'Skills'
          )
        }
        action={
          <>
            <button
              type="button"
              onClick={() => setDialog({ kind: 'import' })}
              disabled={loading}
              className="ui-button ui-button-ghost"
            >
              Import skill
            </button>
            <button
              type="button"
              onClick={() => setDialog({ kind: 'create' })}
              disabled={loading}
              className="ui-button ui-button-secondary"
            >
              Create skill
            </button>
          </>
        }
      >
        {notice ? (
          <p role="status" className="mt-3 break-words text-[13px] leading-5 text-foreground/80">
            {notice}
          </p>
        ) : null}
        {listError ? (
          <RetryNotice
            className="mt-3 text-[13px] leading-5"
            message={listError}
            label="Retry"
            onRetry={error ? () => void reload() : undefined}
          />
        ) : null}
        {loading ? (
          <SettingsLoading>Loading skills…</SettingsLoading>
        ) : !error ? (
          <SettingsGroup as="ul" rows={skills.map((skill) => skill.id)}>
            {skills.length === 0 ? <SettingsRow as="li" description="No skills yet." /> : null}
            {skills.map((skill) => (
              <SkillRow
                key={skill.id}
                skill={skill}
                busy={busy}
                onToggle={() => void run(() => toggle(skill))}
                onAction={(action) => setDialog({ kind: 'detail', skill, action })}
              />
            ))}
          </SettingsGroup>
        ) : null}
      </SettingsSection>
      {dialog?.kind === 'create' ? (
        <SkillEditor skill={dialog.skill} onClose={() => setDialog(null)} onSaved={saved} />
      ) : null}
      {dialog?.kind === 'import' ? (
        <SkillImportDialog onClose={() => setDialog(null)} onSaved={saved} />
      ) : null}
      {dialog?.kind === 'detail' ? (
        <SkillDetails
          summary={dialog.skill}
          action={dialog.action}
          onSaved={saved}
          onClose={() => setDialog(null)}
          onEdit={(skill) => setDialog({ kind: 'create', skill })}
          onChanged={changed}
          onRemoved={(id) => {
            setSkills((rows) => rows.filter((row) => row.id !== id));
            setDialog(null);
            setNotice('Skill removed from your library.');
          }}
        />
      ) : null}
    </div>
  );
}
