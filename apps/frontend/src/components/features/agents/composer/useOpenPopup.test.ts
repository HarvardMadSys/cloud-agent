// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { expect, it } from 'vitest';
import { useOpenPopup } from './useOpenPopup';

it('opens one popup in place of another', () => {
  const { result } = renderHook(useOpenPopup);
  const target = { runtime: 'codex', agent: 'Codex', account: 'ChatGPT' };
  act(() => result.current.open('settings'));
  expect(result.current.isOpen('settings')).toBe(true);
  act(() => result.current.open({ name: 'signIn', target }));
  expect(result.current.isOpen('settings')).toBe(false);
  expect(result.current.signInTarget).toBe(target);
  act(() => result.current.open({ name: 'repository', fromTask: true }));
  expect(result.current).toMatchObject({ signInTarget: null, repositoryFromTask: true });
  act(() => result.current.open({ name: 'repository', fromTask: false }));
  expect(result.current.repositoryFromTask).toBe(false);
});

it('closes only the popup that is named', () => {
  const { result } = renderHook(useOpenPopup);
  act(() => result.current.open('skills'));
  // The panel that the dialog replaced asks to close as it loses the focus.
  act(() => result.current.close('settings'));
  expect(result.current.isOpen('skills')).toBe(true);
  act(() => result.current.close('skills'));
  expect(result.current.isOpen('skills')).toBe(false);
});

it('lets the page ask for a repository only where no popup is open', () => {
  const { result } = renderHook(useOpenPopup);
  act(() => result.current.askForRepository());
  expect(result.current.isOpen('repository')).toBe(true);
  expect(result.current.repositoryFromTask).toBe(true);
  act(() => result.current.open('plugins'));
  act(() => result.current.askForRepository());
  expect(result.current.isOpen('plugins')).toBe(true);
});

it('keeps its functions, which effects depend on', () => {
  const { result } = renderHook(useOpenPopup);
  const { open, close, askForRepository } = result.current;
  act(() => open('settings'));
  expect(result.current).toMatchObject({ open, close, askForRepository });
});
