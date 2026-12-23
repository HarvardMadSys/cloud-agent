// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { FieldRow } from './settingRows';

afterEach(cleanup);

describe('FieldRow', () => {
  it('says a field is changed and what it was, without renaming the field', () => {
    const { rerender } = render(
      <FieldRow label="Template name" hint="Name of the profile.">
        <input defaultValue="node" />
      </FieldRow>,
    );
    expect(screen.queryByText('Changed')).not.toBeInTheDocument();
    expect(screen.getByText('Name of the profile.')).toBeInTheDocument();

    rerender(
      <FieldRow label="Template name" hint="Name of the profile." was="node">
        <input defaultValue="node-2" />
      </FieldRow>,
    );
    expect(screen.getByText('Changed')).toBeInTheDocument();
    expect(screen.getByText('Was node.')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Template name' })).toHaveAccessibleDescription(
      'Name of the profile. Was node.',
    );
  });

  it('labels the field with all its words, so a press on any of them focuses it', () => {
    render(
      <FieldRow label="Template name" hint="Name of the profile." was="node">
        <input defaultValue="node-2" />
      </FieldRow>,
    );
    const field = screen.getByRole('textbox', { name: 'Template name' });
    for (const words of ['Template name', 'Changed', 'Name of the profile.', 'Was node.']) {
      expect(screen.getByText(words).closest('label')?.control, words).toBe(field);
    }
  });

  it("keeps the field's own id and name", () => {
    render(
      <FieldRow label="SSH key" hint="Add keys below.">
        <input id="ssh-key" aria-label="SSH key every server signs in with" />
      </FieldRow>,
    );
    const field = screen.getByRole('textbox', { name: 'SSH key every server signs in with' });
    expect(field).toHaveAttribute('id', 'ssh-key');
    expect(screen.getByText('Add keys below.').closest('label')?.control).toBe(field);
  });
});
