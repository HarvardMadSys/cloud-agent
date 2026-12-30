// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin-1' } } }),
}));
vi.mock('@/lib/api/admin', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: () => new Promise(() => {}),
}));

import { chooseOption } from '@/components/ui/__tests__/select';
import { control } from '@/test/measurements';
import { TurnOnDialog } from './TurnOnDialog';

it('does not offer to measure startups, also where the control plane still does', () => {
  const selectable = {
    sandbox_startup: ['attempt.startup'],
    terminal_open: ['terminal.open'],
    file_access: ['files.list', 'files.open'],
  };
  const onTurnOn = vi.fn();
  render(
    <TurnOnDialog
      control={control({ operations: { selectable, all: Object.values(selectable).flat() } })}
      busy={false}
      refused={null}
      onTurnOn={onTurnOn}
      onEdit={() => {}}
      onClose={() => {}}
      onDenied={() => {}}
    />,
  );
  expect(screen.getAllByRole('checkbox')).toHaveLength(2);
  expect(screen.queryByText(/startup/i)).toBeNull();
  chooseOption(screen.getByRole('combobox', { name: 'Server' }), 'All servers');
  fireEvent.click(screen.getByRole('button', { name: 'Turn on' }));
  expect(onTurnOn).toHaveBeenCalledWith({
    operations: ['terminal.open', 'files.list', 'files.open'],
    host: null,
  });
});
