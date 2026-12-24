'use client';

import {
  getCloudLabDefaults,
  saveCloudLabDefaults,
  type CloudLabDefaults,
} from '@/lib/api/compute';
import { Section } from '@/components/ui/Section';

import {
  DefaultField,
  NODE_TYPES_LABEL,
  NodeTypesField,
  ProviderDefaults,
  type ProviderDefaultsProps,
} from './ProviderDefaults';
import type { ReviewField } from './reviewRows';

const FIELDS: ReviewField<CloudLabDefaults>[] = [
  { key: 'project', label: 'CloudLab project' },
  { key: 'duration', label: 'Initial duration (hours)' },
  { key: 'node_types', label: NODE_TYPES_LABEL },
  { key: 'profile_project', label: 'Template project' },
  { key: 'profile_name', label: 'Template name' },
  { key: 'node_type_binding', label: 'Node type profile parameter' },
  { key: 'ssh_username', label: 'CloudLab SSH user' },
];

export default function CloudLabSettings(page: ProviderDefaultsProps) {
  return (
    <ProviderDefaults
      {...page}
      provider="cloudlab"
      name="CloudLab"
      about="New CloudLab servers start from these. Only the initial duration can be changed as a server is added."
      reviewDescription="Servers already added keep theirs."
      savedNotice="CloudLab defaults saved."
      fields={FIELDS}
      read={getCloudLabDefaults}
      write={saveCloudLabDefaults}
      durationProblem={(hours) =>
        Number.isInteger(hours) && hours >= 1 && hours <= 168
          ? null
          : 'Initial duration must be a whole number from 1 to 168 hours.'
      }
    >
      {(editor) => (
        <>
          <Section level={3} ruled={false} title="Allocation defaults">
            <DefaultField
              id="cloudlab-setting-project"
              label="CloudLab project"
              was={editor.was}
              maxLength={128}
              value={editor.draft.project}
              onValue={(value) => editor.edit({ project: value })}
            />
            <DefaultField
              id="cloudlab-setting-duration"
              label="Initial duration (hours)"
              was={editor.was}
              type="number"
              min={1}
              max={168}
              step={1}
              required
              value={editor.draft.duration}
              onValue={(value) => editor.edit({ duration: Number(value) })}
            />
            <NodeTypesField
              editor={editor}
              name={NODE_TYPES_LABEL}
              rows={6}
              about="A new server takes the first type with a free node. One type per line. Leave blank to use the template’s hardware."
            />
          </Section>

          <Section level={3} ruled={false} title="Machine template and access">
            <DefaultField
              id="cloudlab-setting-profile_project"
              label="Template project"
              about="The project that publishes the CloudLab profile."
              was={editor.was}
              maxLength={128}
              value={editor.draft.profile_project}
              onValue={(value) => editor.edit({ profile_project: value })}
            />
            <DefaultField
              id="cloudlab-setting-profile_name"
              label="Template name"
              about="The name of the CloudLab profile."
              was={editor.was}
              maxLength={128}
              value={editor.draft.profile_name}
              onValue={(value) => editor.edit({ profile_name: value })}
            />
            <DefaultField
              label="Node type profile parameter"
              about="The profile parameter that selects the hardware, usually phystype."
              was={editor.was}
              maxLength={64}
              pattern="[A-Za-z][A-Za-z0-9_]{0,63}"
              required
              value={editor.draft.node_type_binding}
              onValue={(value) => editor.edit({ node_type_binding: value })}
            />
            <DefaultField
              id="cloudlab-setting-ssh_username"
              label="CloudLab SSH user"
              was={editor.was}
              maxLength={64}
              autoComplete="off"
              value={editor.draft.ssh_username}
              onValue={(value) => editor.edit({ ssh_username: value })}
            />
          </Section>
        </>
      )}
    </ProviderDefaults>
  );
}
