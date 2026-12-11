'use client';

import dynamic from 'next/dynamic';
import { lazy } from 'react';
import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/translate';

function PanelLoading({ label }: { label: TranslationKey }) {
  const t = useT();
  return (
    <p role="status" className="p-4 text-sm text-gray-500 dark:text-gray-400">
      {t(label)}
    </p>
  );
}

// These panels are optional: loading a conversation should not also load its
// terminal, file browser, side chats, and execution inspectors. Each loading
// view also keeps its suspended import inside the panel in the App Router.
export const TerminalWorkspace = dynamic(
  () => import('../workspace/TerminalWorkspace').then((module) => module.TerminalWorkspace),
  { loading: () => <PanelLoading label="conversationPage.loadingTerminal" /> },
);
export const WorkspaceFiles = dynamic(
  () => import('../workspace/WorkspaceFiles').then((module) => module.WorkspaceFiles),
  { loading: () => <PanelLoading label="conversationPage.loadingFiles" /> },
);
export const TrajectoryView = dynamic(
  () => import('../trajectory/TrajectoryView').then((module) => module.TrajectoryView),
  { loading: () => <PanelLoading label="conversationPage.loadingTrajectory" /> },
);
export const ContextView = dynamic(
  () => import('../context/ContextView').then((module) => module.ContextView),
  { loading: () => <PanelLoading label="context.loading" /> },
);
export const TrajectoryInspector = dynamic(
  () => import('../trajectory/TrajectoryInspector').then((module) => module.TrajectoryInspector),
  { loading: () => <PanelLoading label="conversationPage.loadingDetails" /> },
);
export const RecordedDiffPanel = dynamic(
  () => import('../workspace/RecordedDiffPanel').then((module) => module.RecordedDiffPanel),
  { loading: () => <PanelLoading label="conversationPage.loadingChanges" /> },
);
export const SideChat = dynamic(
  () => import('../conversation/SideChat').then((module) => module.SideChat),
  {
    loading: () => <PanelLoading label="conversationPage.loadingSideChat" />,
  },
);
export const SkillSelectionDialog = lazy(() =>
  import('../skills/SkillPicker').then((module) => ({ default: module.SkillSelectionDialog })),
);
export const PluginSelectionDialog = lazy(() =>
  import('../plugins/PluginSelectionDialog').then((module) => ({
    default: module.PluginSelectionDialog,
  })),
);
