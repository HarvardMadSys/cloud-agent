// VS Code's workbench, built for the browser from its open-source code. Only `VsCodeWorkspace`
// imports this module, once the page knows that the deployment offers it.
//
// It has no extension host, marketplace, telemetry or server: the code that runs is what this
// module imports.

import '@codingame/monaco-vscode-theme-defaults-default-extension';
import '@codingame/monaco-vscode-all-language-default-extensions';

import {
  ConfigurationTarget,
  getService,
  IConfigurationService,
  IExplorerService,
  initialize,
} from '@codingame/monaco-vscode-api/services';
import { URI } from '@codingame/monaco-vscode-api/vscode/vs/base/common/uri';
import {
  ConfigurationScope,
  Extensions,
  type IConfigurationRegistry,
} from '@codingame/monaco-vscode-api/vscode/vs/platform/configuration/common/configurationRegistry';
import { Registry } from '@codingame/monaco-vscode-api/vscode/vs/platform/registry/common/platform';
import { IWorkingCopyService } from '@codingame/monaco-vscode-api/vscode/vs/workbench/services/workingCopy/common/workingCopyService.service';
import getConfigurationServiceOverride, {
  initUserConfiguration,
} from '@codingame/monaco-vscode-configuration-service-override';
import getDialogsServiceOverride from '@codingame/monaco-vscode-dialogs-service-override';
import getExplorerServiceOverride from '@codingame/monaco-vscode-explorer-service-override';
import { registerCustomProvider } from '@codingame/monaco-vscode-files-service-override';
import getKeybindingsServiceOverride from '@codingame/monaco-vscode-keybindings-service-override';
import getLanguagesServiceOverride from '@codingame/monaco-vscode-languages-service-override';
import getModelServiceOverride from '@codingame/monaco-vscode-model-service-override';
import getNotificationsServiceOverride from '@codingame/monaco-vscode-notifications-service-override';
import getTerminalServiceOverride from '@codingame/monaco-vscode-terminal-service-override';
import getTextmateServiceOverride from '@codingame/monaco-vscode-textmate-service-override';
import getThemeServiceOverride from '@codingame/monaco-vscode-theme-service-override';
import getWorkbenchServiceOverride from '@codingame/monaco-vscode-workbench-service-override';

import type { ResolvedTheme } from '@/lib/theme';

import { WORKSPACE_ROOT, WORKSPACE_SCHEME, WorkspaceFileSystem } from './workspaceFileSystem';
import { WorkspaceTerminals } from './workspaceTerminal';

export interface EditorOptions {
  jobId: string;
  theme: ResolvedTheme;
  /** What VS Code shows for what the API cannot do. */
  unsupported: string;
  textOnly: string;
}

export interface WorkspaceEditor {
  /** Reads the folders and the open files again. */
  refresh(): Promise<void>;
  setTheme(theme: ResolvedTheme): Promise<void>;
  /** Whether something was typed and not saved. */
  hasUnsaved(): boolean;
  closeTerminals(): void;
}

const THEME_SETTING = 'workbench.colorTheme';
const COLOR_THEMES: Record<ResolvedTheme, string> = {
  light: 'Light Modern',
  dark: 'Dark Modern',
};

function startWorker(_module: string, label: string): Worker {
  if (label === 'TextMateWorker') {
    return new Worker(
      new URL('@codingame/monaco-vscode-textmate-service-override/worker', import.meta.url),
      { type: 'module' },
    );
  }
  return new Worker(
    new URL('@codingame/monaco-vscode-api/workers/editor.worker', import.meta.url),
    { type: 'module' },
  );
}

/**
 * The agent writes to the workspace too, so a repository's `.vscode/settings.json` has no say in
 * when a file is saved, or in what happens to a change that the reader has not seen.
 */
function keepSavingToTheReader() {
  const settings = Registry.as<IConfigurationRegistry>(
    Extensions.Configuration,
  ).getConfigurationProperties();
  for (const key of ['files.autoSave', 'files.saveConflictResolution']) {
    settings[key].scope = ConfigurationScope.APPLICATION;
  }
}

/** Once per page load: VS Code cannot be started again, or taken away. */
export async function startEditor(
  container: HTMLElement,
  { jobId, theme, unsupported, textOnly }: EditorOptions,
): Promise<WorkspaceEditor> {
  (window as Window & { MonacoEnvironment?: unknown }).MonacoEnvironment = {
    getWorker: startWorker,
  };
  const files = new WorkspaceFileSystem(jobId, unsupported, textOnly);
  const terminals = new WorkspaceTerminals(jobId);
  terminals.setReady();
  registerCustomProvider(WORKSPACE_SCHEME, files);
  await initUserConfiguration(
    JSON.stringify({
      [THEME_SETTING]: COLOR_THEMES[theme],
      'workbench.startupEditor': 'none',
      'files.autoSave': 'off',
    }),
  );
  keepSavingToTheReader();
  await initialize(
    {
      ...getModelServiceOverride(),
      ...getConfigurationServiceOverride(),
      ...getKeybindingsServiceOverride(),
      ...getLanguagesServiceOverride(),
      ...getTextmateServiceOverride(),
      ...getThemeServiceOverride(),
      ...getDialogsServiceOverride(),
      ...getNotificationsServiceOverride(),
      ...getExplorerServiceOverride(),
      ...getTerminalServiceOverride(terminals),
      ...getWorkbenchServiceOverride(),
    },
    container,
    {
      workspaceProvider: {
        trusted: false,
        workspace: { folderUri: URI.from({ scheme: WORKSPACE_SCHEME, path: WORKSPACE_ROOT }) },
        open: async () => false,
      },
    },
  );
  const [configuration, explorer, copies] = await Promise.all([
    getService(IConfigurationService),
    getService(IExplorerService),
    getService(IWorkingCopyService),
  ]);
  return {
    async refresh() {
      files.refresh();
      await explorer.refresh();
    },
    setTheme: (next) =>
      configuration.updateValue(THEME_SETTING, COLOR_THEMES[next], ConfigurationTarget.USER),
    hasUnsaved: () => copies.hasDirty,
    closeTerminals: () => terminals.closeAll(),
  };
}
