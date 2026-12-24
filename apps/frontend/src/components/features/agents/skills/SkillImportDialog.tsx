'use client';

import { TabStrip } from '@/components/ui/TabStrip';
import { About } from '@/components/ui/About';
import { FormField } from '@/components/ui/FormField';
import { formatFileSize } from '@/lib/metricFormat';

import { useState } from 'react';
import {
  createSkill,
  importGitHubSkill,
  previewSkillImport,
  type SkillApi,
  type SkillImportPreviewApi,
} from '@/lib/api/skills';
import { MAX_SKILL_BYTES } from '@/lib/skillLimits';
import { useAction } from '@/lib/useAction';
import { useSkillLimits } from './useSkillLimits';
import {
  SkillDefault,
  SkillDialog,
  SkillErrorMessage,
  SKILL_BUTTON,
  SKILL_PRIMARY,
} from './SkillDialog';
import { CodeBox } from '@/components/ui/CodeBox';

const IMPORT_SOURCES = [
  { value: 'github', label: 'GitHub' },
  { value: 'upload', label: 'Upload SKILL.md' },
] as const;

const NOT_TEXT = 'SKILL.md must be UTF-8 text without NUL characters.';

/**
 * Decoded strictly: `file.text()` would turn bytes that are not UTF-8 into U+FFFD and send the
 * skill garbled.
 */
async function skillText(file: File): Promise<string> {
  const bytes = await file.arrayBuffer();
  let content: string;
  try {
    content = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  } catch (cause) {
    // The decoder's own refusal is a TypeError; anything else is some other failure.
    if (cause instanceof TypeError) throw new Error(NOT_TEXT, { cause });
    throw cause;
  }
  // NUL is valid UTF-8, but the API refuses any body with one, with a less useful reason.
  if (content.includes('\u0000')) throw new Error(NOT_TEXT);
  return content;
}

export function SkillImportDialog({
  onClose,
  onSaved,
}: {
  onClose: () => void;
  onSaved: (skill: SkillApi) => void;
}) {
  const limits = useSkillLimits();
  const [mode, setMode] = useState<'github' | 'upload'>('github');
  const [url, setUrl] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<SkillImportPreviewApi | null>(null);
  const [name, setName] = useState('');
  const [defaultEnabled, setDefaultEnabled] = useState(false);
  const { busy, error, run, clear } = useAction();

  async function review() {
    let input: { url: string } | { content: string };
    if (mode === 'github') {
      if (!url.trim()) throw new Error('Enter a GitHub URL.');
      input = { url: url.trim() };
    } else {
      if (!file) throw new Error('Choose a SKILL.md file.');
      // Checked before reading the file; without /config, the API's own cap applies.
      const maxBytes = limits?.max_skill_bytes ?? MAX_SKILL_BYTES;
      if (file.size > maxBytes)
        throw new Error(`SKILL.md must be no larger than ${formatFileSize(maxBytes)}.`);
      input = { content: await skillText(file) };
    }
    const result = await previewSkillImport(input);
    setPreview(result);
    setName(result.name);
  }

  async function confirm(reviewed: SkillImportPreviewApi) {
    const chosen = { name: name.trim(), default_enabled: defaultEnabled };
    if (reviewed.source === 'github' && reviewed.source_url && reviewed.content_digest) {
      const { source_url: url, content_digest } = reviewed;
      return onSaved(await importGitHubSkill({ url, content_digest, ...chosen }));
    }
    const { description, instructions } = reviewed;
    return onSaved(await createSkill({ description, instructions, source: 'uploaded', ...chosen }));
  }

  return (
    <SkillDialog
      title={preview ? 'Review skill' : 'Import skill'}
      busy={busy}
      onClose={onClose}
      footer={
        <>
          {preview ? (
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                setPreview(null);
                clear();
              }}
              className={`${SKILL_BUTTON} mr-auto`}
            >
              Back
            </button>
          ) : null}
          <button type="button" disabled={busy} onClick={onClose} className={SKILL_BUTTON}>
            Cancel
          </button>
          <button
            type="button"
            disabled={!busy && !!preview && !name.trim()}
            aria-disabled={busy}
            aria-busy={busy}
            onClick={() => void run(preview ? () => confirm(preview) : review)}
            className={`${SKILL_PRIMARY} ui-button-held`}
          >
            {busy
              ? preview
                ? 'Importing…'
                : 'Reading…'
              : preview
                ? 'Import skill'
                : 'Preview skill'}
          </button>
        </>
      }
    >
      {preview ? (
        <>
          <FormField label="Name">
            <input
              value={name}
              onChange={(event) => setName(event.target.value)}
              maxLength={limits?.max_name_length}
              disabled={busy}
              className="ui-input w-full"
            />
          </FormField>
          <p className="mt-3 whitespace-pre-wrap text-sm text-secondary">{preview.description}</p>
          {preview.source_url ? (
            <a
              href={preview.source_url}
              target="_blank"
              rel="noreferrer"
              className="mt-2 block break-all text-xs text-secondary underline"
            >
              {preview.source_url}
            </a>
          ) : null}
          <div className="mt-5 flex justify-between text-xs text-secondary">
            <span className="inline-flex items-center gap-1">
              SKILL.md
              <About name="SKILL.md">
                Only the instructions in this file are imported. Files and scripts it refers to are
                not included.
              </About>
            </span>
            {preview.source_revision ? (
              <span>Revision {preview.source_revision.slice(0, 7)}</span>
            ) : null}
          </div>
          <CodeBox label="SKILL.md" className="mt-2">
            {preview.instructions}
          </CodeBox>
          <SkillDefault checked={defaultEnabled} onChange={setDefaultEnabled} disabled={busy} />
        </>
      ) : (
        <>
          <TabStrip
            kind="pressed"
            label="Import source"
            items={IMPORT_SOURCES}
            current={mode}
            onChange={(next) => {
              setMode(next);
              clear();
            }}
            disabled={busy}
            className="mb-5"
          />
          {mode === 'github' ? (
            <FormField
              label="GitHub URL"
              hint="A skill folder or its SKILL.md. A private repository is read with your connected GitHub account."
            >
              <input
                type="url"
                value={url}
                onChange={(event) => setUrl(event.target.value)}
                disabled={busy}
                placeholder="https://github.com/your-org/skills/tree/main/code-review"
                className="ui-input w-full"
              />
            </FormField>
          ) : (
            <FormField
              label="Skill file"
              hint={
                <>
                  {limits ? `Up to ${formatFileSize(limits.max_skill_bytes)}. ` : ''}Starts with
                  YAML frontmatter that has a name and a description.
                </>
              }
            >
              <input
                type="file"
                accept=".md,text/markdown,text/plain"
                disabled={busy}
                onChange={(event) => setFile(event.target.files?.[0] ?? null)}
                className="ui-input w-full"
              />
            </FormField>
          )}
        </>
      )}
      <SkillErrorMessage message={error} />
    </SkillDialog>
  );
}
