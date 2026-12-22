// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { useState } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { SegmentedControl } from './SegmentedControl';

afterEach(cleanup);

const ITEMS = [
  { value: 'files', label: 'All files' },
  { value: 'changes', label: 'Changes', count: '2,464' },
] as const;

function Control({ kind }: { kind: 'radio' | 'tab' | 'pressed' }) {
  const [value, setValue] = useState<string>('files');
  return (
    <SegmentedControl
      {...(kind === 'radio' ? { kind, name: 'list' } : { kind, idPrefix: 'list' })}
      label="File list"
      items={ITEMS}
      value={value}
      onChange={setValue}
    />
  );
}

describe('SegmentedControl', () => {
  it('is a group of native radio buttons for a setting', () => {
    render(<Control kind="radio" />);
    expect(screen.getByRole('radiogroup', { name: 'File list' })).toBeInTheDocument();
    const changes = screen.getByRole('radio', { name: 'Changes 2,464' });
    expect(changes).toHaveAttribute('name', 'list');
    fireEvent.click(changes);
    expect(changes).toBeChecked();
    expect(screen.getByRole('radio', { name: 'All files' })).not.toBeChecked();
  });

  it('is a tablist for panels, with the arrow keys', () => {
    render(<Control kind="tab" />);
    expect(screen.getByRole('tablist', { name: 'File list' })).toBeInTheDocument();
    const [files, changes] = screen.getAllByRole('tab');
    expect(files).toHaveAttribute('id', 'list-tab-files');
    expect(changes).toHaveAttribute('aria-controls', 'list-panel-changes');
    files.focus();
    fireEvent.keyDown(files, { key: 'ArrowRight' });
    expect(changes).toHaveFocus();
    expect(changes).toHaveAttribute('aria-selected', 'true');
    expect(files).toHaveAttribute('tabindex', '-1');
  });

  it('is a group of pressed buttons for a view', () => {
    render(<Control kind="pressed" />);
    expect(screen.getByRole('group', { name: 'File list' })).toBeInTheDocument();
    const changes = screen.getByRole('button', { name: 'Changes 2,464' });
    fireEvent.click(changes);
    expect(changes).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'All files' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
  });
});
