// VS Code's workbench, built for the browser from its open-source code. Only `VsCodeWorkspace`
// imports this module, once the page knows that the deployment offers it.
//
// It has no telemetry or server. The code that runs is what this module imports, and the extensions
// that an administrator lets the owner install (`extensions.ts`).

import '@codingame/monaco-vscode-theme-defaults-default-extension';
import '@codingame/monaco-vscode-all-language-default-extensions';

import {
  ConfigurationTarget,
  getService,
  IConfigurationService,
  IExplorerService,
  initialize,
  IViewsService,
} from '@codingame/monaco-vscode-api/services';
import {
  ConfigurationScope,
  Extensions,
  type IConfigurationRegistry,
} from '@codingame/monaco-vscode-api/vscode/vs/platform/configuration/common/configurationRegistry';
import { Registry } from '@codingame/monaco-vscode-api/vscode/vs/platform/registry/common/platform';
import { IWorkingCopyService } from '@codingame/monaco-vscode-api/vscode/vs/workbench/services/workingCopy/common/workingCopyService.service';
import getConfigurationServiceOverride from '@codingame/monaco-vscode-configuration-service-override';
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

import { WORKSPACE_SCHEME, WorkspaceFileSystem } from './workspaceFileSystem';
import { WorkspaceTerminals } from './workspaceTerminal';

export interface EditorOptions {
  jobId: string;
  theme: ResolvedTheme;
  /** What the owner may install: `publisher.name`, `publisher` or `*`. */
  extensions: string[];
  /** What VS Code shows for what the API cannot do. */
  unsupported: string;
  textOnly: string;
  notAllowed: string;
}

export interface WorkspaceEditor {
  /** Reads the folders and the open files again. */
  refresh(): Promise<void>;
  /** Follows the app, unless the owner chose a theme of an extension's. */
  setTheme(theme: ResolvedTheme): Promise<void>;
  /** Whether something was typed and not saved. */
  hasUnsaved(): boolean;
  closeTerminals(): void;
}

const EXPLORER = 'workbench.view.explorer';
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
  { jobId, theme, extensions, unsupported, textOnly, notAllowed }: EditorOptions,
): Promise<WorkspaceEditor> {
  const support = extensions.length ? await import('./extensions') : null;
  (window as Window & { MonacoEnvironment?: unknown }).MonacoEnvironment = {
    getWorker: startWorker,
    getWorkerUrl: () => support?.extensionHostWorkerUrl,
  };
  const files = new WorkspaceFileSystem(jobId, unsupported, textOnly);
  const terminals = new WorkspaceTerminals(jobId);
  terminals.setReady();
  registerCustomProvider(WORKSPACE_SCHEME, files);
  const extensionServices = await support?.extensionServices(extensions, notAllowed);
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
      ...extensionServices,
    },
    container,
    {
      configurationDefaults: {
        [THEME_SETTING]: COLOR_THEMES[theme],
        'workbench.startupEditor': 'none',
        'files.autoSave': 'off',
        'redhat.telemetry.enabled': false,
      },
      ...support?.extensionOptions(extensions),
      workspaceProvider: {
        trusted: false,
        workspace: { folderUri: files.root },
        open: async () => false,
      },
    },
  );
  const [configuration, explorer, copies, views] = await Promise.all([
    getService(IConfigurationService),
    getService(IExplorerService),
    getService(IWorkingCopyService),
    getService(IViewsService),
  ]);
  // It starts empty, and VS Code opens the next view that is not.
  await views.openViewContainer(EXPLORER);
  const setTheme = async (next: ResolvedTheme) => {
    const { userValue } = configuration.inspect<string>(THEME_SETTING);
    if (userValue && !Object.values(COLOR_THEMES).includes(userValue)) return;
    await configuration.updateValue(THEME_SETTING, COLOR_THEMES[next], ConfigurationTarget.USER);
  };
  await setTheme(theme);
  return {
    async refresh() {
      files.refresh();
      await explorer.refresh();
    },
    setTheme,
    hasUnsaved: () => copies.hasDirty,
    closeTerminals: () => terminals.closeAll(),
  };
}
