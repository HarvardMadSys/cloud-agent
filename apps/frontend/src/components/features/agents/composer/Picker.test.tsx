// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { useState } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Picker } from './Picker';

const models = [
  'glm-5.3',
  'kimi-k2.7-code-highspeed',
  'deepseek-v4-flash',
  'qwen-next',
  'minimax-m3',
  'gemma-4-31b',
  'llama-3.3-70b',
  'gpt-oss-20b',
];

function ControlledPicker({
  options = models,
  onChange = vi.fn(),
}: {
  options?: string[];
  onChange?: (value: string) => void;
}) {
  const [value, setValue] = useState(options[0]);
  return (
    <Picker
      label="Model"
      value={value}
      options={options}
      onChange={(next) => {
        setValue(next);
        onChange(next);
      }}
    />
  );
}

describe('Picker', () => {
  afterEach(cleanup);

  it('sizes the trigger to its selected value and exposes its name and current choice', () => {
    render(<ControlledPicker />);
    expect(screen.getByText('glm-5.3')).toHaveClass('truncate');
    expect(screen.getByRole('button', { name: 'Model' })).toHaveAccessibleDescription('glm-5.3');
    expect(screen.getByRole('button', { name: 'Model' })).toHaveAttribute('aria-expanded', 'false');
  });

  it('selects from the themed list and returns focus to the trigger', () => {
    const onChange = vi.fn();
    render(<ControlledPicker options={models.slice(0, 2)} onChange={onChange} />);
    const trigger = screen.getByRole('button', { name: 'Model' });
    fireEvent.click(trigger);
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual(
      models.slice(0, 2),
    );
    expect(screen.getByRole('option', { name: 'glm-5.3' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    fireEvent.click(screen.getByRole('option', { name: 'kimi-k2.7-code-highspeed' }));
    expect(onChange).toHaveBeenCalledExactlyOnceWith('kimi-k2.7-code-highspeed');
    expect(trigger).toHaveValue('kimi-k2.7-code-highspeed');
    expect(trigger).toHaveFocus();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('says a note about the list under it, also while a search finds nothing', () => {
    render(
      <Picker label="Branch" value="dev" options={models} onChange={vi.fn()} note="Not all." />,
    );
    expect(screen.queryByText('Not all.')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Branch' }));
    expect(screen.getByRole('dialog')).toHaveAccessibleDescription('Not all.');
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'nothing like it' } });
    expect(screen.queryAllByRole('option')).toEqual([]);
    expect(screen.getByText('Not all.')).toBeVisible();
  });

  it('supports arrows, Home, End and typeahead without committing until Enter', () => {
    const onChange = vi.fn();
    render(
      <ControlledPicker
        options={['claude-code', 'codex', 'kilo', 'opencode', 'pi']}
        onChange={onChange}
      />,
    );
    fireEvent.keyDown(screen.getByRole('button'), { key: 'ArrowDown' });
    const list = screen.getByRole('listbox');
    expect(list).toHaveFocus();
    fireEvent.keyDown(list, { key: 'End' });
    expect(list).toHaveAttribute(
      'aria-activedescendant',
      screen.getByRole('option', { name: 'pi' }).id,
    );
    fireEvent.keyDown(list, { key: 'Home' });
    fireEvent.keyDown(list, { key: 'ArrowDown' });
    expect(list).toHaveAttribute(
      'aria-activedescendant',
      screen.getByRole('option', { name: 'codex' }).id,
    );
    fireEvent.keyDown(list, { key: 'k' });
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.keyDown(list, { key: 'Enter' });
    expect(onChange).toHaveBeenCalledExactlyOnceWith('kilo');
  });

  it('filters long lists case-insensitively and commits the keyboard choice', () => {
    const onChange = vi.fn();
    render(<ControlledPicker onChange={onChange} />);
    fireEvent.click(screen.getByRole('button'));
    const search = screen.getByRole('combobox', { name: 'Search…' });
    expect(search).toHaveFocus();
    fireEvent.change(search, { target: { value: '  KIMI  ' } });
    expect(screen.getAllByRole('option')).toHaveLength(1);
    fireEvent.keyDown(search, { key: 'Enter' });
    expect(onChange).toHaveBeenCalledExactlyOnceWith('kimi-k2.7-code-highspeed');
  });

  it('heads a long list with its name alone, without a bare count of its options', () => {
    render(<ControlledPicker />);
    fireEvent.click(screen.getByRole('button', { name: 'Model' }));
    const dialog = screen.getByRole('dialog', { name: 'Model' });
    expect(dialog.firstElementChild).toHaveTextContent(/^Model$/);
    expect(screen.queryByText(String(models.length))).toBeNull();
  });

  it('names the highlight from the search field alone on a long list, where the list takes no focus', () => {
    render(<ControlledPicker />);
    fireEvent.click(screen.getByRole('button', { name: 'Model' }));
    const search = screen.getByRole('combobox', { name: 'Search…' });
    const list = screen.getByRole('listbox');
    expect(search).toHaveAttribute('aria-activedescendant', screen.getAllByRole('option')[0].id);
    expect(list).not.toHaveAttribute('aria-activedescendant');
    expect(list).not.toHaveAttribute('tabindex');
  });

  it('shows an empty result without selecting or submitting, and clears search on reopening', () => {
    const onChange = vi.fn();
    const submit = vi.fn();
    render(
      <form onSubmit={submit}>
        <ControlledPicker onChange={onChange} />
      </form>,
    );
    const trigger = screen.getByRole('button');
    fireEvent.click(trigger);
    const search = screen.getByRole('combobox');
    fireEvent.change(search, { target: { value: 'missing' } });
    expect(screen.getByRole('status')).toHaveTextContent('No matching options');
    fireEvent.keyDown(search, { key: 'Enter' });
    expect(onChange).not.toHaveBeenCalled();
    expect(submit).not.toHaveBeenCalled();
    fireEvent.keyDown(search, { key: 'Escape' });
    expect(trigger).toHaveFocus();
    fireEvent.click(trigger);
    expect(screen.getByRole('combobox')).toHaveValue('');
    expect(screen.getAllByRole('option')).toHaveLength(models.length);
  });

  it('leaves IME confirmation to the search input', () => {
    const onChange = vi.fn();
    render(<ControlledPicker onChange={onChange} />);
    fireEvent.click(screen.getByRole('button'));
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Enter', isComposing: true });
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('dismisses on outside pointer or focus without moving focus back', () => {
    render(
      <>
        <ControlledPicker />
        <button>Next</button>
      </>,
    );
    const trigger = screen.getByRole('button', { name: 'Model' });
    fireEvent.click(trigger);
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    fireEvent.click(trigger);
    fireEvent.focusIn(screen.getByRole('button', { name: 'Next' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('reads a note as part of the option', () => {
    render(
      <Picker
        label="Model"
        value="first"
        options={['first', 'second']}
        optionNotes={{ first: 'A quieter line' }}
        onChange={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Model' }));
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      'first A quieter line',
      'second',
    ]);
  });

  it('names an option by its label and describes it by its note', () => {
    render(
      <Picker
        label="Agent"
        value="codex"
        options={['codex', 'grok']}
        optionNotes={{ grok: 'Runs only on your own Grok plan' }}
        onChange={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Agent' }));
    const grok = screen.getByRole('option', { name: 'grok' });
    expect(grok).toHaveAccessibleDescription('Runs only on your own Grok plan');
    expect(screen.getByRole('option', { name: 'codex' })).not.toHaveAttribute('aria-describedby');
  });

  it('lists a group’s options together under its label, with its state beside it and its note on hover, and finds them by it', () => {
    const onChange = vi.fn();
    render(
      <Picker
        label="Model"
        value="opus"
        options={['sonnet-5', 'gpt-6', 'opus', 'haiku']}
        optionGroups={{ opus: 'Your Claude plan', haiku: 'Your Claude plan' }}
        groupTags={{ 'Your Claude plan': 'Sign in to use' }}
        groupNotes={{ 'Your Claude plan': 'Sign in once the chat starts.' }}
        onChange={onChange}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Model' }));
    const list = screen.getByRole('listbox');
    const plan = screen.getByRole('group', { name: 'Your Claude plan' });
    expect(plan).toHaveAccessibleDescription('Sign in once the chat starts.');
    expect(screen.getByText('Sign in once the chat starts.')).not.toBeVisible();
    expect(screen.getByRole('option', { name: 'opus' })).toHaveAttribute(
      'title',
      'Sign in once the chat starts.',
    );
    expect(screen.getByRole('option', { name: 'gpt-6' })).not.toHaveAttribute('title');
    const label = screen.getByText('Your Claude plan');
    expect(label.parentElement).not.toHaveClass('uppercase');
    expect(label.parentElement).toHaveTextContent(/^Your Claude plan· Sign in to use$/);
    expect(screen.getByRole('option', { name: 'opus' })).toHaveAccessibleDescription(
      'Sign in to use',
    );
    expect(screen.getByRole('option', { name: 'gpt-6' })).not.toHaveAccessibleDescription();
    expect(
      Array.from(plan.querySelectorAll('[role="option"]')).map((option) => option.textContent),
    ).toEqual(['opus', 'haiku']);
    expect(screen.getAllByRole('group')).toHaveLength(1);
    expect(screen.getByRole('option', { name: 'opus' })).toHaveAttribute('aria-selected', 'true');
    expect(list).toHaveAttribute(
      'aria-activedescendant',
      screen.getByRole('option', { name: 'opus' }).id,
    );
    fireEvent.keyDown(list, { key: 'ArrowDown' });
    fireEvent.keyDown(list, { key: 'Enter' });
    expect(onChange).toHaveBeenCalledExactlyOnceWith('haiku');
  });

  it('sets a tag apart at the end of its row, and describes the option by its tag and note', () => {
    render(
      <Picker
        label="Model"
        value="fast"
        options={['fast', 'strong', 'plain']}
        optionNotes={{ fast: 'Fast', strong: 'Strongest' }}
        optionTags={{ strong: 'Recommended' }}
        onChange={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Model' }));
    const strong = screen.getByRole('option', { name: 'strong' });
    expect(strong).toHaveAccessibleDescription('Recommended Strongest');
    expect(strong).toHaveTextContent('strong Strongest Recommended');
    expect(screen.getByText('Recommended')).toHaveClass('shrink-0');
    expect(screen.getByRole('option', { name: 'fast' })).toHaveAccessibleDescription('Fast');
    expect(screen.getByRole('option', { name: 'plain' })).not.toHaveAttribute('aria-describedby');
  });

  it('finds an option by its note or its tag in a long list', () => {
    render(
      <Picker
        label="Model"
        value=""
        options={models}
        optionNotes={{ 'gemma-4-31b': 'Fast' }}
        optionTags={{ 'glm-5.3': 'Recommended' }}
        onChange={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Model' }));
    const search = screen.getByRole('combobox');
    fireEvent.change(search, { target: { value: 'fast' } });
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      'gemma-4-31b Fast',
    ]);
    fireEvent.change(search, { target: { value: 'recommended' } });
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      'glm-5.3 Recommended',
    ]);
  });

  it('highlights the option whose label fits the search over one matched by its note', () => {
    const agents = ['claude', 'codex', 'opencode', 'kilo', 'gemini', 'qwen', 'cursor', 'pi'];
    const labels = { claude: 'Claude Code', kilo: 'Kilo Code', pi: 'pi', opencode: 'OpenCode' };
    const onChange = vi.fn();
    render(
      <Picker
        label="Agent"
        value="claude"
        options={agents}
        optionLabels={labels}
        optionNotes={{ claude: 'Anthropic’s coding agent', opencode: 'Open source, pick a model' }}
        onChange={onChange}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Agent' }));
    const search = screen.getByRole('combobox');
    fireEvent.change(search, { target: { value: 'pi' } });
    expect(
      screen.getAllByRole('option').map((option) => option.textContent?.split(' ')[0]),
    ).toEqual(['Claude', 'OpenCode', 'pi']);
    expect(search).toHaveAttribute(
      'aria-activedescendant',
      screen.getByRole('option', { name: 'pi' }).id,
    );
    fireEvent.keyDown(search, { key: 'Enter' });
    expect(onChange).toHaveBeenCalledExactlyOnceWith('pi');

    // A label that starts with the query beats earlier labels that only hold it.
    fireEvent.click(screen.getByRole('button', { name: 'Agent' }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'code' } });
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Enter' });
    expect(onChange).toHaveBeenLastCalledWith('codex');
  });

  it('finds a group’s options by its heading in a long list', () => {
    render(
      <Picker
        label="Model"
        value=""
        options={[...models, 'opus']}
        optionGroups={{ opus: 'Your Claude plan' }}
        onChange={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Model' }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'claude' } });
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual(['opus']);
  });

  it('shows a disabled option without letting the pointer or the keyboard choose it', () => {
    const onChange = vi.fn();
    render(
      <Picker
        label="Model"
        value="first"
        options={['first', 'spent', 'last']}
        disabledOptions={['spent']}
        onChange={onChange}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Model' }));
    const spent = screen.getByRole('option', { name: 'spent' });
    expect(spent).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(spent);
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    const list = screen.getByRole('listbox');
    fireEvent.keyDown(list, { key: 'ArrowDown' });
    expect(list).toHaveAttribute(
      'aria-activedescendant',
      screen.getByRole('option', { name: 'last' }).id,
    );
    fireEvent.keyDown(list, { key: 's' });
    fireEvent.keyDown(list, { key: 'Enter' });
    expect(onChange).toHaveBeenCalledExactlyOnceWith('last');
  });

  it('highlights the first option that can be chosen when the current one cannot', () => {
    const onChange = vi.fn();
    render(
      <Picker
        label="Model"
        value="spent"
        options={['spent', 'open']}
        disabledOptions={['spent']}
        onChange={onChange}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Model' }));
    const list = screen.getByRole('listbox');
    expect(screen.getByRole('option', { name: 'spent' })).toHaveAttribute('aria-selected', 'true');
    expect(list).toHaveAttribute(
      'aria-activedescendant',
      screen.getByRole('option', { name: 'open' }).id,
    );
    fireEvent.keyDown(list, { key: 'Enter' });
    expect(onChange).toHaveBeenCalledExactlyOnceWith('open');
  });

  it('removes an open panel when its options disappear', () => {
    const view = render(
      <Picker label="Model" value="glm-5.3" options={models} onChange={vi.fn()} />,
    );
    fireEvent.click(screen.getByRole('button'));
    view.rerender(<Picker label="Model" value="" options={[]} onChange={vi.fn()} />);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('describes a row by its figures and explains them under the rows, in a wider menu', () => {
    const note = 'Listed by the provider.';
    render(
      <Picker
        label="Model"
        value="glm-5.3"
        options={['glm-5.3', 'qwen-next']}
        optionNotes={{ 'glm-5.3': 'Strongest' }}
        optionFacts={{ 'glm-5.3': '200K context' }}
        factsNote={note}
        onChange={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Model' }));
    expect(screen.getByRole('option', { name: 'glm-5.3' })).toHaveAccessibleDescription(
      'Strongest 200K context',
    );
    expect(screen.getByRole('option', { name: 'qwen-next' })).not.toHaveAttribute(
      'aria-describedby',
    );
    expect(screen.getByText(note)).toBeVisible();
    expect(screen.getByRole('listbox')).toHaveAccessibleDescription(note);
    expect(screen.getByRole('dialog', { name: 'Model' })).toHaveStyle({ minWidth: '320px' });
  });

  it('does not search the figures, and drops their note with the last row that has any', () => {
    render(
      <Picker
        label="Model"
        value={models[0]!}
        options={models}
        optionFacts={{ 'glm-5.3': '200K context' }}
        factsNote="Listed by the provider."
        onChange={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Model' }));
    const search = screen.getByRole('combobox', { name: 'Search…' });
    expect(search).toHaveAccessibleDescription('Listed by the provider.');
    fireEvent.change(search, { target: { value: 'context' } });
    expect(screen.queryAllByRole('option')).toEqual([]);
    expect(screen.queryByText('Listed by the provider.')).toBeNull();
    expect(search).not.toHaveAttribute('aria-describedby');
  });
});
