// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { getAgentConfig } from '@/lib/api/agents';
import * as api from '@/lib/api/skills';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { agentConfig } from '@/test/connectionConfig';
import { englishLeft } from '@/test/englishLeft';
import { skillSummary } from '@/test/skills';
import { SkillsSection } from './SkillsSection';

vi.mock('@/lib/api/skills', () => ({
  listSkills: vi.fn(),
  getSkill: vi.fn(),
  createSkill: vi.fn(),
  updateSkill: vi.fn(),
  deleteSkill: vi.fn(),
  previewSkillImport: vi.fn(),
  importGitHubSkill: vi.fn(),
}));
vi.mock('@/lib/api/agents', () => ({ getAgentConfig: vi.fn() }));

const skill: api.SkillApi = {
  ...skillSummary({ name: 'triage', description: 'Sort new issues' }),
  created_at: '2026-09-17T00:00:00Z',
  instructions: 'Read each issue.',
};
/** Names, code and the reader's own words, which no language changes. */
const KEPT = [
  ...[skill.name, skill.description, skill.instructions],
  ...['Skills', 'Skill', 'SKILL.md', 'Markdown', 'GitHub', 'YAML frontmatter', 'Agent'],
  ...['name', 'description', 'UTF-8', 'NUL', 'KB'],
  'https://github.com/your-org/skills/tree/main/code-review',
];

beforeAll(async () => void (await loadDictionary('zh-CN')));
beforeEach(() => {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  vi.mocked(getAgentConfig).mockResolvedValue(agentConfig());
  vi.mocked(api.listSkills).mockResolvedValue([skill]);
  vi.mocked(api.getSkill).mockResolvedValue(skill);
  vi.mocked(api.updateSkill).mockResolvedValue({ ...skill, default_enabled: true });
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  appQueryClient.clear();
});

async function show() {
  render(
    <LocaleProvider>
      <SkillsSection />
    </LocaleProvider>,
  );
  await screen.findByRole('button', { name: '管理 triage' });
}
const english = () => englishLeft(document.body, KEPT);
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }));

it('lists the skills in Chinese, and says there what a change did', async () => {
  await show();
  expect(document.querySelector('[lang="en"]')).toBeNull();
  expect(english()).toEqual([]);
  fireEvent.click(screen.getByRole('switch', { name: '在新任务中自动使用 triage' }));
  expect(await screen.findByText('新任务的默认设置已更新。')).toBeVisible();
});

it('writes a skill in Chinese', async () => {
  await show();
  press('创建 Skill');
  const dialog = within(screen.getByRole('dialog', { name: '创建 Skill' }));
  expect(await dialog.findByText(/^支持 Markdown，最大/)).toBeVisible();
  expect(dialog.getByLabelText('名称')).toBeVisible();
  expect(english()).toEqual([]);
  fireEvent.change(dialog.getByLabelText('名称'), { target: { value: 'review' } });
  fireEvent.click(dialog.getByRole('button', { name: '取消' }));
  expect(await screen.findByRole('dialog', { name: '放弃未保存的修改？' })).toBeVisible();
  expect(english()).toEqual([]);
});

it('imports a skill in Chinese, and says there why it cannot', async () => {
  await show();
  press('导入 Skill');
  press('预览 Skill');
  expect(await screen.findByRole('alert')).toHaveTextContent('请输入 GitHub 网址。');
  expect(english()).toEqual([]);
  press('上传 SKILL.md');
  press('预览 Skill');
  expect(await screen.findByRole('alert')).toHaveTextContent('请选择一个 SKILL.md 文件。');
  expect(english()).toEqual([]);
});

it('shows a skill and its removal in Chinese', async () => {
  await show();
  press('查看 triage');
  await screen.findByText(skill.instructions);
  expect(english()).toEqual([]);
  press('移除 Skill');
  expect(await screen.findByRole('button', { name: '确认移除' })).toBeVisible();
  expect(english()).toEqual([]);
});
