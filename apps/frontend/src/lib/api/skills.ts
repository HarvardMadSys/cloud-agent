import type { ApiSchemas } from './generated';
import { jsonRequest, requestJson, requestOk } from './request';

export type SelectedSkillApi = ApiSchemas['SelectedSkill'];

/** Every field is sent, defaults included. */
export type SkillSummaryApi = Required<ApiSchemas['SkillSummary']>;

export type SkillApi = Required<ApiSchemas['SkillView']>;

export type SkillImportPreviewApi = ApiSchemas['SkillImportPreview'];

const PATH = '/v1/agent/skills';

export async function listSkills(): Promise<SkillSummaryApi[]> {
  return (await requestJson<{ skills: SkillSummaryApi[] }>(PATH)).skills;
}

export function getSkill(id: number): Promise<SkillApi> {
  return requestJson(`${PATH}/${id}`);
}

export function createSkill(body: ApiSchemas['CreateSkill']): Promise<SkillApi> {
  return requestJson(PATH, jsonRequest('POST', body));
}

export function updateSkill(id: number, body: ApiSchemas['UpdateSkill']): Promise<SkillApi> {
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

export function importGitHubSkill(body: ApiSchemas['ImportGitHubSkill']): Promise<SkillApi> {
  return requestJson(`${PATH}/import`, jsonRequest('POST', body));
}
