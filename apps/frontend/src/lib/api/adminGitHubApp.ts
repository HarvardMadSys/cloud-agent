import { config } from '@/config/env';

import { fetchWithAuth, jsonOrThrow } from './client';

const MANIFEST = '/admin/agent/source-control/github-app/manifest';

/** Where GitHub's App-creation pages live, and the only place the manifest is posted. */
export const GITHUB_WEB = 'https://github.com';

/** The setup page, where GitHub sends the administrator back; reached by a full page load. */
export { GITHUB_APP_SETUP_PATH } from '@/config/contentSecurityPolicy';

/** The App to create on GitHub. */
export interface GitHubAppManifestRequest {
  name: string;
  /** An organization's login; empty creates the App on the administrator's own account. */
  organization: string;
  /** Whether any GitHub account may install the App. */
  public: boolean;
  /** Confirms replacing the App already configured. */
  replace: boolean;
}

/** Post `manifest` as the form field of that name to `action_url`. */
export interface GitHubAppManifestStart {
  action_url: string;
  manifest: string;
}

/** The App this deployment now uses. No secret is answered. */
export interface GitHubAppCreated {
  app_id: number;
  slug: string;
  name: string;
  owner: string;
  html_url: string;
  install_url: string;
  /** The co-author agents' commits name, or empty when GitHub did not name the bot. */
  coauthor: string;
  revision: number;
}

function post(path: string, body: unknown): Promise<Response> {
  return fetchWithAuth(config.apiBase, path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    cache: 'no-store',
  });
}

/** Start creating the App; nothing is saved until GitHub sends the administrator back. */
export async function startGitHubAppManifest(
  request: GitHubAppManifestRequest,
): Promise<GitHubAppManifestStart> {
  return jsonOrThrow<GitHubAppManifestStart>(await post(MANIFEST, request));
}

/** Exchange GitHub's one-time code for the App's credentials and save them all at once. */
export async function finishGitHubAppManifest(
  code: string,
  state: string,
): Promise<GitHubAppCreated> {
  return jsonOrThrow<GitHubAppCreated>(await post(`${MANIFEST}/finish`, { code, state }));
}

/**
 * Send the browser to GitHub with the manifest, as the form post GitHub's
 * manifest flow requires. The page doing this must allow `https://github.com`
 * as a form target (`contentSecurityPolicy.ts`).
 */
export function postManifestToGitHub(started: GitHubAppManifestStart, doc: Document = document) {
  // The page's policy allows GitHub alone; refuse anything else here as well.
  if (!started.action_url.startsWith(`${GITHUB_WEB}/`)) {
    throw new Error('The server answered a GitHub page this app does not post to.');
  }
  const form = doc.createElement('form');
  form.method = 'post';
  form.action = started.action_url;
  form.hidden = true;
  const field = doc.createElement('input');
  field.type = 'hidden';
  field.name = 'manifest';
  field.value = started.manifest;
  form.appendChild(field);
  doc.body.appendChild(form);
  form.submit();
}
