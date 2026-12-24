import type { ApiSchemas } from './generated';
import { jsonRequest, requestJson } from './request';

const MANIFEST = '/admin/agent/source-control/github-app/manifest';

const GITHUB_WEB = 'https://github.com';

export { GITHUB_APP_SETUP_PATH } from '@/config/contentSecurityPolicy';

/** An empty `organization` creates the App on the administrator's own account. */
type GitHubAppManifestRequest = ApiSchemas['GitHubAppManifestRequest'];

interface GitHubAppManifestStart {
  action_url: string;
  manifest: string;
}

export interface GitHubAppCreated {
  app_id: number;
  slug: string;
  name: string;
  owner: string;
  html_url: string;
  install_url: string;
  /** Empty when GitHub did not name the bot. */
  coauthor: string;
  revision: number;
}

export async function startGitHubAppManifest(
  request: GitHubAppManifestRequest,
): Promise<GitHubAppManifestStart> {
  return requestJson(MANIFEST, jsonRequest('POST', request));
}

export async function finishGitHubAppManifest(
  code: string,
  state: string,
): Promise<GitHubAppCreated> {
  return requestJson(`${MANIFEST}/finish`, jsonRequest('POST', { code, state }));
}

/** The form post that GitHub's manifest flow requires. */
export function postManifestToGitHub(started: GitHubAppManifestStart) {
  // The page's policy allows GitHub alone; refuse anything else here as well.
  if (!started.action_url.startsWith(`${GITHUB_WEB}/`)) {
    throw new Error('The server answered a GitHub page this app does not post to.');
  }
  const form = document.createElement('form');
  form.method = 'post';
  form.action = started.action_url;
  form.hidden = true;
  const field = document.createElement('input');
  field.type = 'hidden';
  field.name = 'manifest';
  field.value = started.manifest;
  form.appendChild(field);
  document.body.appendChild(form);
  form.submit();
}
