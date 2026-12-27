// Extensions from Open VSX, run as VS Code for the Web runs them: in a worker of the owner's
// browser. `startEditor.ts` imports this module only where an administrator allows some.
//
// The worker is in a frame with no origin (`extensionHostPolicy`), so nothing of the page or of the
// owner's session is within an extension's reach. What it asks VS Code for, it gets: the files and
// terminals of this chat's workspace.

import { registerAssets } from '@codingame/monaco-vscode-api/assets';
import {
  getBuiltinExtensions,
  type IExtensionManifest,
} from '@codingame/monaco-vscode-api/extensions';
import type {
  IEditorOverrideServices,
  IWorkbenchConstructionOptions,
} from '@codingame/monaco-vscode-api/services';
import { Event } from '@codingame/monaco-vscode-api/vscode/vs/base/common/event';
import { MarkdownString } from '@codingame/monaco-vscode-api/vscode/vs/base/common/htmlContent';
import { InMemoryStorageDatabase } from '@codingame/monaco-vscode-api/vscode/vs/base/parts/storage/common/storage';
import { IAllowedExtensionsService } from '@codingame/monaco-vscode-api/vscode/vs/platform/extensionManagement/common/extensionManagement.service';
import { StorageScope } from '@codingame/monaco-vscode-api/vscode/vs/platform/storage/common/storage';
import getGalleryServiceOverride from '@codingame/monaco-vscode-extension-gallery-service-override';
import getExtensionsServiceOverride from '@codingame/monaco-vscode-extensions-service-override';
import { createIndexedDBProviders } from '@codingame/monaco-vscode-files-service-override';
import getStorageServiceOverride from '@codingame/monaco-vscode-storage-service-override';

import { EXTENSION_HOST_PATH } from '@/config/contentSecurityPolicy';
import { EXTENSION_REGISTRY } from '@/config/extensionRegistry';

import { isAllowedExtension } from './isAllowedExtension';
import { WorkerUrl } from './workerUrl';

/** Where the frame's worker is loaded from. */
export const extensionHostWorkerUrl = new WorkerUrl(
  /* webpackChunkName: "extension-host" */
  new URL('@codingame/monaco-vscode-api/workers/extensionHost.worker', import.meta.url),
).href;

/**
 * Every owner has these from the start, while the administrator allows them. Each waits for a file
 * of its kind or a command, and changes neither the look nor the typing.
 */
const INCLUDED = ['esbenp.prettier-vscode', 'redhat.vscode-yaml', 'tamasfe.even-better-toml'];

export function extensionOptions(allowed: string[]): IWorkbenchConstructionOptions {
  return {
    additionalBuiltinExtensions: INCLUDED.filter((id) => isAllowedExtension(id, allowed)).map(
      (id) => ({ id }),
    ),
    productConfiguration: {
      extensionsGallery: {
        serviceUrl: `${EXTENSION_REGISTRY}/vscode/gallery`,
        extensionUrlTemplate: `${EXTENSION_REGISTRY}/vscode/gallery/{publisher}/{name}/latest`,
        resourceUrlTemplate: `${EXTENSION_REGISTRY}/vscode/unpkg/{publisher}/{name}/{version}/{path}`,
        controlUrl: '',
        nlsBaseUrl: '',
      },
      // What the Extensions view recommends.
      webExtensionTips: allowed.filter((name) => name.includes('.')),
    },
  };
}

/** What runs extensions, and keeps the installed ones and their settings in this browser. */
export async function extensionServices(
  allowed: string[],
  notAllowed: string,
): Promise<IEditorOverrideServices> {
  registerAssets({
    'vs/workbench/services/extensions/worker/webWorkerExtensionHostIframe.html':
      EXTENSION_HOST_PATH,
  });
  // VS Code's own bring grammars and themes. What code some have is not in the build.
  for (const { manifest } of getBuiltinExtensions()) {
    delete (manifest as { browser?: IExtensionManifest['browser'] }).browser;
  }
  await createIndexedDBProviders();
  const administrator: IAllowedExtensionsService = {
    _serviceBrand: undefined,
    allowedExtensionsConfigValue: undefined,
    onDidChangeAllowedExtensionsConfigValue: Event.None,
    isAllowed: (extension) =>
      isAllowedExtension(
        'identifier' in extension ? extension.identifier.id : extension.id,
        allowed,
      ) || new MarkdownString(notAllowed),
  };
  return {
    ...getExtensionsServiceOverride({ enableWorkerExtensionHost: true }),
    ...getGalleryServiceOverride({ webOnly: true }),
    // One database for each chat would stay behind for good.
    ...getStorageServiceOverride({
      databaseFactories: { [StorageScope.WORKSPACE]: () => new InMemoryStorageDatabase() },
    }),
    [IAllowedExtensionsService.toString()]: administrator,
  };
}
