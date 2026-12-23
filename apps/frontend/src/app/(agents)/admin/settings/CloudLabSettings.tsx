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
      description="Set up CloudLab once for every new CloudLab server: its project, template, node types and SSH user. Add server uses these and does not ask for them again; only the initial duration can change per server."
      reviewDescription="New CloudLab servers start from these defaults. Servers already added keep theirs. Check the values before applying."
      savedNotice="CloudLab defaults saved. New allocations use the preferred order immediately."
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
          <Section
            level={3}
            ruled={false}
            title="Allocation defaults"
            description="Choose the project, initial lifetime, and preferred hardware for new CloudLab servers."
          >
            <DefaultField
              id="cloudlab-setting-project"
              label="CloudLab project"
              hint="Project that will own new experiments."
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
              hint="New allocations try each type from top to bottom. Put one type per line, or separate with commas. The curated defaults favor newer general-purpose types with more than 20 nodes in total. Leave blank to use the profile’s hardware."
            />
          </Section>

          <Section
            level={3}
            ruled={false}
            title="Machine template and access"
            description="Customize the machine template, and the user new servers are signed in as with the SSH key in Settings → Compute."
          >
            <DefaultField
              id="cloudlab-setting-profile_project"
              label="Template project"
              hint="Project that publishes the CloudLab profile."
              was={editor.was}
              maxLength={128}
              value={editor.draft.profile_project}
              onValue={(value) => editor.edit({ profile_project: value })}
            />
            <DefaultField
              id="cloudlab-setting-profile_name"
              label="Template name"
              hint="Name of the CloudLab profile to use."
              was={editor.was}
              maxLength={128}
              value={editor.draft.profile_name}
              onValue={(value) => editor.edit({ profile_name: value })}
            />
            <DefaultField
              label="Node type profile parameter"
              hint="Profile parameter used to select hardware, usually phystype. An explicit value in an allocation’s profile parameters pins that type."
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
