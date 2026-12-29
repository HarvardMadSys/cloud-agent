// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { expect, it } from 'vitest';
import type { InspectorSelection } from '../trajectory/trajectoryInspectorTabs';
import { useSidePane } from './useSidePane';

const STEP: InspectorSelection = { kind: 'step', stepKey: 'a', tab: 'summary' };
const NEXT: InspectorSelection = { ...STEP, stepKey: 'b' };
const NOTHING = { workspaceOpen: false, workspaceFullScreen: false, inspector: null };
const pane = () => renderHook(useSidePane).result;

it('gives the region to the workspace or to the inspector', () => {
  const side = pane();
  expect(side.current).toMatchObject(NOTHING);
  act(() => side.current.showWorkspace());
  expect(side.current).toMatchObject({ workspaceOpen: true, inspector: null });
  act(() => side.current.showInspector(() => STEP));
  expect(side.current).toMatchObject({ workspaceOpen: false, inspector: STEP });
});

it('keeps full screen while the workspace stays open, and not after', () => {
  const side = pane();
  act(() => side.current.toggleWorkspaceFullScreen());
  expect(side.current).toMatchObject(NOTHING);
  act(() => side.current.showWorkspace());
  act(() => side.current.toggleWorkspaceFullScreen());
  act(() => side.current.showWorkspace());
  expect(side.current.workspaceFullScreen).toBe(true);
  act(() => side.current.closeSidePane('workspace'));
  act(() => side.current.showWorkspace());
  expect(side.current.workspaceFullScreen).toBe(false);
});

it('closes the pane that is named, or any without a name', () => {
  const side = pane();
  act(() => side.current.showWorkspace());
  act(() => side.current.closeSidePane('inspector'));
  expect(side.current.workspaceOpen).toBe(true);
  act(() => side.current.closeSidePane());
  expect(side.current).toMatchObject(NOTHING);
});

it('changes what the inspector shows from what it shows now, and nothing without an answer', () => {
  const side = pane();
  act(() => side.current.showInspector(() => STEP));
  act(() => side.current.showInspector((shown) => (shown === STEP ? NEXT : null)));
  expect(side.current.inspector).toBe(NEXT);
  act(() => side.current.showWorkspace());
  act(() => side.current.showInspector((shown) => shown));
  expect(side.current).toMatchObject({ workspaceOpen: true, inspector: null });
});
