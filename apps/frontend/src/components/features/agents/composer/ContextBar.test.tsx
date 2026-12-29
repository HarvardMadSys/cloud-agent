// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { createRef, useRef, useState, type ComponentProps } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { useModalDialog } from '@/components/ui/useModalDialog';
import type { SelectedSkillApi } from '@/lib/api/skills';
import { FollowUpContextBar } from '../job-detail/FollowUpContextBar';
import { LatestRequestProvider } from '../job-detail/latestRequestContext';
import type { StoredEvent } from '../trajectory/trajectorySteps';
import { ContextBar } from './ContextBar';
import { NewTaskContextBar } from './NewTaskContextBar';

afterEach(cleanup);

const skill = (id: number, name: string): SelectedSkillApi => ({
  id,
  name,
  description: '',
  revision: 1,
});

/** One MCP server that is on, and one that is off. */
function servers(toolCount = 12) {
  const choice = (id: number, label: string, selected: boolean) => ({
    connection: { id, label },
    selected,
    toolCount,
    busy: false,
    blocked: false,
  });
  return { choices: [choice(1, 'Notion', true), choice(2, 'Linear', false)], toggle: vi.fn() };
}
const none = { choices: [], toggle: vi.fn() };

const line = () => screen.queryByRole('list', { name: 'Selected for this message' });
const chips = () =>
  within(line()!)
    .getAllByRole('listitem')
    .map((item) => item.textContent?.trim());

describe('the new task’s line', () => {
  type Props = ComponentProps<typeof NewTaskContextBar>;
  const base: Props = {
    task: '',
    environment: { name: 'Default', chosen: false },
    onOpenEnvironment: vi.fn(),
    skills: [],
    skillsChosen: false,
    onOpenSkills: vi.fn(),
    mcp: none as unknown as Props['mcp'],
    ssh: none as unknown as Props['ssh'],
    plugins: 0,
    onOpenPlugins: vi.fn(),
    disabled: false,
    returnFocus: createRef(),
  };
  function Dialog({ onRemove, onClose }: { onRemove: () => void; onClose: () => void }) {
    const panel = useRef<HTMLDivElement>(null);
    useModalDialog(panel, { onClose });
    return (
      <div>
        <div ref={panel} role="dialog">
          <button onClick={onRemove}>Remove plugin</button>
          <button onClick={onClose}>Close</button>
        </div>
      </div>
    );
  }
  function show(props: Partial<Props> = {}) {
    const open = { environment: vi.fn(), skills: vi.fn(), plugins: vi.fn() };
    render(
      <NewTaskContextBar
        {...base}
        skills={[skill(1, 'review')]}
        onOpenEnvironment={open.environment}
        onOpenSkills={open.skills}
        onOpenPlugins={open.plugins}
        {...props}
      />,
    );
    return open;
  }

  it('is not there while everything is a default', () => {
    show();
    expect(line()).toBeNull();
  });

  it('counts one MCP tool in the singular', () => {
    show({ mcp: servers(1) as unknown as Props['mcp'] });
    expect(screen.getByTitle('Notion · 1 tool')).toBeInTheDocument();
  });

  it('names what was added, then the skills, without a token count', () => {
    const mcp = servers();
    const ssh = {
      choices: [
        { id: 's1', name: 'gpu', login: 'me@gpu:22', selected: true, blocked: false },
        { id: 's2', name: 'old', login: 'me@old:22', selected: true, blocked: true },
      ],
      toggle: vi.fn(),
    };
    const open = show({
      task: '/goal all tests pass',
      mcp: mcp as unknown as Props['mcp'],
      ssh: ssh as unknown as Props['ssh'],
      plugins: 2,
    });
    expect(chips()).toEqual(['MCP Notion', 'SSH gpu', 'Plugins 2', 'Goal', 'Skills review']);
    fireEvent.click(screen.getByRole('button', { name: 'Skills review' }));
    fireEvent.click(screen.getByRole('button', { name: 'Plugins 2' }));
    expect(open.skills).toHaveBeenCalledOnce();
    expect(open.plugins).toHaveBeenCalledOnce();
    expect(screen.getAllByRole('button', { name: /^Remove/ })).toHaveLength(2);
    fireEvent.click(screen.getByRole('button', { name: 'Remove Notion' }));
    expect(mcp.toggle).toHaveBeenCalledWith({ id: 1, label: 'Notion' }, false);
    fireEvent.click(screen.getByRole('button', { name: 'Remove gpu' }));
    expect(ssh.toggle).toHaveBeenCalledWith('s1', false);
  });

  it('names an environment only when it is not the default', () => {
    const open = show({ environment: { name: 'No environment', chosen: true }, skills: [] });
    expect(chips()).toEqual(['Environment No environment']);
    fireEvent.click(screen.getByRole('button', { name: 'Environment No environment' }));
    expect(open.environment).toHaveBeenCalledOnce();
  });

  it('leaves focus in the message box when the dialog takes its chip away', () => {
    function Composer() {
      const box = useRef<HTMLTextAreaElement>(null);
      const [open, setOpen] = useState(false);
      const [plugins, setPlugins] = useState(1);
      return (
        <>
          <textarea ref={box} aria-label="Message" />
          <NewTaskContextBar
            {...base}
            plugins={plugins}
            onOpenPlugins={() => setOpen(true)}
            returnFocus={box}
          />
          {open ? <Dialog onRemove={() => setPlugins(0)} onClose={() => setOpen(false)} /> : null}
        </>
      );
    }
    render(<Composer />);
    const chip = screen.getByRole('button', { name: 'Plugins 1' });
    chip.focus();
    fireEvent.click(chip);
    fireEvent.click(screen.getByRole('button', { name: 'Remove plugin' }));
    expect(screen.queryByText('Plugins')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveFocus();
  });
});

describe('the follow-up’s line', () => {
  type Props = ComponentProps<typeof FollowUpContextBar>;
  const measured: StoredEvent[] = [
    {
      event_type: 'lifecycle',
      payload: {
        phase: 'request_prefix',
        prefix: { tools: { count: 34, chars: 83_600, ascii: 83_600, cjk: 0 } },
      },
    },
    { event_type: 'usage', payload: { input_tokens: 38_800 } },
  ].map((row, index) => ({ ...row, id: index + 1, seq: index + 1, attempt_id: 1, created_at: '' }));

  function show(props: Partial<Props> = {}, events: StoredEvent[] = []) {
    render(
      <LatestRequestProvider events={events} loading={false}>
        <FollowUpContextBar
          draft=""
          settings={{} as Props['settings']}
          skills={[skill(1, 'review')]}
          sentSkills={[skill(1, 'review')]}
          onOpenSkills={vi.fn()}
          mcp={none as unknown as Props['mcp']}
          mcpBlocked={false}
          disabled={false}
          hidden={false}
          returnFocus={createRef()}
          {...props}
        />
      </LatestRequestProvider>,
    );
  }
  const mcp = servers() as unknown as Props['mcp'];

  it('is not there while the message carries what the last turn did', () => {
    show({}, measured);
    expect(line()).toBeNull();
  });

  it('shows for changed skills', () => {
    show({ skills: [skill(1, 'review'), skill(2, 'deploy')] });
    expect(chips()).toEqual(['Skills 2']);
  });

  it('gives the tool schemas’ size only when the latest request’s was measured', () => {
    show({ mcp }, measured);
    expect(chips()).toEqual(['MCP Notion', 'Skills review', 'Tool schemas 20.9K']);
    cleanup();
    show({ mcp }, measured.slice(1));
    expect(chips()).toEqual(['MCP Notion', 'Skills review']);
  });

  it('names the SSH servers that are on once they are known', () => {
    const ssh = {
      choices: [{ id: 's1', name: 'gpu', login: 'me@gpu:22', selected: true, blocked: false }],
      saving: false,
      toggle: vi.fn(),
    };
    show({ ssh: ssh as unknown as Props['ssh'] });
    expect(chips()).toEqual(['SSH gpu', 'Skills review']);
    fireEvent.click(screen.getByRole('button', { name: 'Remove gpu' }));
    expect(ssh.toggle).toHaveBeenCalledWith('s1', false);
  });

  it('has the goal alone for /goal, which sends nothing else', () => {
    const changed = [skill(2, 'deploy')];
    show({ draft: '/goal all tests pass', mcp, skills: changed }, measured);
    expect(chips()).toEqual(['Goal']);
  });

  it('says that the tool schemas’ size is estimated', () => {
    show({ mcp }, measured);
    expect(screen.getByTitle(/^Estimated size/)).toHaveTextContent('Tool schemas 20.9K');
  });

  it('leaves out servers the task’s agent cannot be given, and hides while the composer rests', () => {
    show({ mcp, mcpBlocked: true });
    expect(line()).toBeNull();
    cleanup();
    show({ mcp, hidden: true });
    expect(line()).toBeNull();
  });
});

it('gives focus to the next Remove, then to the message box, as chips go', () => {
  function Composer() {
    const box = useRef<HTMLTextAreaElement>(null);
    const [names, setNames] = useState(['Notion', 'Linear']);
    const bar = names.map((name) => ({
      key: name,
      kind: 'MCP',
      value: name,
      onRemove: () => setNames((held) => held.filter((other) => other !== name)),
    }));
    return (
      <>
        <textarea ref={box} aria-label="Message" />
        <ContextBar chips={bar} returnFocus={box} />
      </>
    );
  }
  render(<Composer />);
  const press = (name: string) => {
    const button = screen.getByRole('button', { name });
    button.focus();
    fireEvent.click(button);
  };
  press('Remove Notion');
  expect(screen.getByRole('button', { name: 'Remove Linear' })).toHaveFocus();
  press('Remove Linear');
  expect(screen.getByRole('textbox', { name: 'Message' })).toHaveFocus();
});
