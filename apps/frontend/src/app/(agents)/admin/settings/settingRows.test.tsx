// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { FieldRow } from './settingRows';

afterEach(cleanup);

describe('FieldRow', () => {
  it('says a field is changed and what it was, without renaming the field', () => {
    const { rerender } = render(
      <FieldRow label="Template name">
        <input defaultValue="node" />
      </FieldRow>,
    );
    expect(screen.queryByText('Changed')).not.toBeInTheDocument();

    rerender(
      <FieldRow label="Template name" was="node">
        <input defaultValue="node-2" />
      </FieldRow>,
    );
    expect(screen.getByText('Changed')).toBeInTheDocument();
    expect(screen.getByText('Was node.')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Template name' })).toHaveAccessibleDescription(
      'Was node.',
    );
  });

  it('labels the field with all its words, so a press on any of them focuses it', () => {
    render(
      <FieldRow label="Template name" was="node">
        <input defaultValue="node-2" />
      </FieldRow>,
    );
    const field = screen.getByRole('textbox', { name: 'Template name' });
    for (const words of ['Template name', 'Changed', 'Was node.']) {
      expect(screen.getByText(words).closest('label')?.control, words).toBe(field);
    }
  });

  it("keeps the field's own id and name, and what it is for behind an (i)", () => {
    render(
      <FieldRow label="SSH key" about="Add keys below.">
        <input id="ssh-key" aria-label="SSH key every server signs in with" />
      </FieldRow>,
    );
    const field = screen.getByRole('textbox', { name: 'SSH key every server signs in with' });
    expect(field).toHaveAttribute('id', 'ssh-key');
    expect(screen.queryByText('Add keys below.')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'About SSH key' }));
    expect(screen.getByRole('dialog', { name: 'About SSH key' })).toHaveTextContent(
      /^Add keys below\.$/,
    );
  });
});
