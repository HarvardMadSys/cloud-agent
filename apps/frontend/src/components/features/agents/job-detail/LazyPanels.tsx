'use client';

import { lazy } from 'react';
import { lazyPanel } from './lazyPanel';

// Optional panels, so loading a conversation does not also load them.
export const TerminalWorkspace = lazyPanel(
  () => import('../workspace/TerminalWorkspace').then((module) => module.TerminalWorkspace),
  'conversationPage.loadingTerminal',
);
export const WorkspaceFiles = lazyPanel(
  () => import('../workspace/WorkspaceFiles').then((module) => module.WorkspaceFiles),
  'conversationPage.loadingFiles',
);
export const WorkspaceEnvironment = lazyPanel(
  () => import('../environment/WorkspaceEnvironment').then((module) => module.WorkspaceEnvironment),
  'conversationPage.loadingEnvironment',
);
export const TrajectoryView = lazyPanel(
  () => import('../trajectory/TrajectoryView').then((module) => module.TrajectoryView),
  'conversationPage.loadingTrajectory',
);
export const ContextView = lazyPanel(
  () => import('../context/ContextView').then((module) => module.ContextView),
  'context.loading',
);
export const TrajectoryInspector = lazyPanel(
  () => import('../trajectory/TrajectoryInspector').then((module) => module.TrajectoryInspector),
  'conversationPage.loadingDetails',
);
export const GitPanel = lazyPanel(
  () => import('./GitPanel').then((module) => module.GitPanel),
  'conversationPage.loadingChanges',
);
export const RecordedDiffPanel = lazyPanel(
  () => import('../workspace/RecordedDiffPanel').then((module) => module.RecordedDiffPanel),
  'conversationPage.loadingChanges',
);
export const SideChat = lazyPanel(
  () => import('../conversation/SideChat').then((module) => module.SideChat),
  'conversationPage.loadingSideChat',
);
export const SkillSelectionDialog = lazy(() =>
  import('../skills/SkillPicker').then((module) => ({ default: module.SkillSelectionDialog })),
);
export const PluginSelectionDialog = lazy(() =>
  import('../plugins/PluginSelectionDialog').then((module) => ({
    default: module.PluginSelectionDialog,
  })),
);
