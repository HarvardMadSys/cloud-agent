// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { loadDictionary, translate } from '@/lib/i18n/translate';
import { EnvironmentSteps, variableCount } from './EnvironmentStatus';
vi.mock('@/components/providers', () => ({ useT: () => (key: string) => key }));
afterEach(cleanup);

it('shows an installation taken from a snapshot as such, then the update it ran', () => {
  render(
    <EnvironmentSteps
      steps={[
        {
          phase: 'setup',
          state: 'succeeded',
          output: '',
          ran: false,
          snapshot_id: 's',
          detail: 'Installed from a snapshot',
        },
        { phase: 'update', state: 'succeeded', output: 'generated', duration_seconds: 2 },
        { phase: 'start', state: 'succeeded', output: '' },
      ]}
    />,
  );
  expect(screen.getByText('environment.fromSnapshot')).toBeInTheDocument();
  expect(screen.getByText('environment.phase.update')).toBeInTheDocument();
  // A step's time is written as every other duration is.
  expect(screen.getByText('2s')).toBeInTheDocument();
  expect(screen.queryByText('Installed from a snapshot')).toBeNull();
});

it('shows an installation kept through a restore without calling it a snapshot', () => {
  render(
    <EnvironmentSteps
      steps={[
        {
          phase: 'setup',
          state: 'succeeded',
          output: '',
          ran: false,
          detail: 'Installed before a restore',
        },
      ]}
    />,
  );
  expect(screen.getByText('environment.keptAfterRestore')).toBeInTheDocument();
  expect(screen.queryByText('environment.fromSnapshot')).toBeNull();
});

it('says that an empty script had nothing to run, not that a restore kept it', () => {
  render(
    <EnvironmentSteps
      steps={['setup', 'update', 'start'].map((phase) => ({
        phase,
        state: 'succeeded',
        output: '',
        duration_seconds: 0,
        ran: false,
        detail: '',
      }))}
    />,
  );
  expect(screen.getAllByText('environment.nothingToRun')).toHaveLength(3);
  expect(screen.queryByText('environment.keptAfterRestore')).toBeNull();
});

it('shows a phase and state it does not know as sent, even one named like a built-in', () => {
  render(<EnvironmentSteps steps={[{ phase: '__proto__', state: '__proto__', output: '' }]} />);
  expect(screen.getAllByText('__proto__')).toHaveLength(2);
});

it('counts one variable in the singular, in English and Chinese', async () => {
  await loadDictionary('zh-CN');
  const english = (count: number) =>
    variableCount((key, vars) => translate('en', key, vars), count);
  expect(english(1)).toBe('1 variable');
  expect(english(0)).toBe('0 variables');
  expect(english(3)).toBe('3 variables');
  expect(variableCount((key, vars) => translate('zh-CN', key, vars), 1)).toBe('1 个变量');
});
