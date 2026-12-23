// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { useState } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { SectionList } from './SectionList';

afterEach(cleanup);

const ITEMS = [
  { value: 'General', label: 'General', count: 4, controls: 'general-fields' },
  { value: 'Content', label: 'Content', count: 2, controls: 'content-fields', lang: 'zh-CN' },
];

function Sections({ kind }: { kind: 'tab' | 'pressed' }) {
  const [current, setCurrent] = useState('General');
  return (
    <nav aria-label="Sections">
      <SectionList
        kind={kind}
        idPrefix="settings"
        items={ITEMS}
        current={current}
        onChange={setCurrent}
      />
    </nav>
  );
}

describe('SectionList', () => {
  it('moves up and down its tabs as well as along them', () => {
    render(<Sections kind="tab" />);
    const [general, content] = screen.getAllByRole('tab');
    expect(content).toHaveAttribute('aria-controls', 'settings-panel-Content');
    expect(content).toHaveAttribute('lang', 'zh-CN');
    general.focus();
    fireEvent.keyDown(general, { key: 'ArrowDown' });
    expect(content).toHaveFocus();
    expect(content).toHaveAttribute('aria-selected', 'true');
    fireEvent.keyDown(content, { key: 'ArrowRight' });
    expect(general).toHaveFocus();
    fireEvent.keyDown(general, { key: 'ArrowUp' });
    expect(content).toHaveFocus();
  });

  it('is a list of pressed buttons, named without their counts', () => {
    render(<Sections kind="pressed" />);
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
    const content = screen.getByRole('button', { name: 'Content' });
    expect(content).toHaveTextContent('2');
    expect(content).toHaveAttribute('aria-controls', 'content-fields');
    fireEvent.click(content);
    expect(content).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'General' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
  });
});
