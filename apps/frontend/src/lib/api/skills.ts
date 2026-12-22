import { jsonRequest, requestJson, requestOk } from './request';

export interface SelectedSkillApi {
  id: number;
  name: string;
  description: string;
  revision: number;
}

export interface SkillSummaryApi extends SelectedSkillApi {
  content_revision?: number;
  instruction_bytes?: number;
  source: 'created' | 'uploaded' | 'github';
  source_url: string | null;
  source_revision: string | null;
  default_enabled: boolean;
  created_at: string;
}

export interface SkillApi extends SkillSummaryApi {
  instructions: string;
}

interface SkillContent {
  name: string;
  description: string;
  instructions: string;
}

export interface SkillImportPreviewApi extends SkillContent {
  source: 'uploaded' | 'github';
  source_url: string | null;
  source_revision: string | null;
  content_digest: string | null;
}

const PATH = '/v1/agent/skills';

export async function listSkills(): Promise<SkillSummaryApi[]> {
  return (await requestJson<{ skills: SkillSummaryApi[] }>(PATH)).skills;
}

export function getSkill(id: number): Promise<SkillApi> {
  return requestJson(`${PATH}/${id}`);
}

export function createSkill(
  body: SkillContent & { source?: 'created' | 'uploaded'; default_enabled: boolean },
): Promise<SkillApi> {
  return requestJson(PATH, jsonRequest('POST', body));
}

export function updateSkill(
  id: number,
  body: Partial<SkillContent> & { revision: number; default_enabled?: boolean },
): Promise<SkillApi> {
  return requestJson(`${PATH}/${id}`, jsonRequest('PATCH', body));
}

export async function deleteSkill(id: number, revision: number): Promise<void> {
  await requestOk(`${PATH}/${id}?revision=${revision}`, { method: 'DELETE' });
}

export function previewSkillImport(
  body: { url: string } | { content: string },
): Promise<SkillImportPreviewApi> {
  return requestJson(`${PATH}/import/preview`, jsonRequest('POST', body));
}

export function importGitHubSkill(body: {
  url: string;
  content_digest: string;
  name: string;
  default_enabled: boolean;
}): Promise<SkillApi> {
  return requestJson(`${PATH}/import`, jsonRequest('POST', body));
}
