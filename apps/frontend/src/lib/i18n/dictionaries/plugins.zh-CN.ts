// The Chinese for `./plugins.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { pluginsEn } from './plugins';

export const pluginsZhCN: Record<keyof typeof pluginsEn, string> = {
  'plugins.title': '插件',
  'plugins.description': '在这个任务的沙箱启动时安装 {runtime} 插件。',
  'plugins.dismiss': '关闭插件弹窗',
  'plugins.plugin': '插件',
  'plugins.package': 'npm 包',
  'plugins.packageHint': '使用包名，可以指定精确版本。npm: 前缀可选。',
  'plugins.marketplace': '插件市场来源',
  'plugins.marketplaceHint': 'GitHub owner/repo，或不含凭据、查询参数和片段的 HTTPS Git URL。',
  'plugins.empty': '尚未选择插件。',
  'plugins.add': '添加插件',
  'plugins.remove': '移除',
  'plugins.removeNamed': '移除 {name}',
  'plugins.done': '完成',
  'plugins.manage': '管理插件',
  'plugins.limit': '最多选择 {limit} 个插件。',
  'plugins.invalidName':
    '按 name@marketplace 格式填写插件，例如 code-review@claude-plugins-official。',
  'plugins.invalidPackage': '请输入 npm 包名，可以指定精确版本，例如 @scope/plugin@1.2.3。',
  'plugins.invalidCodexName':
    '请按 name@marketplace 格式填写，只使用字母、数字、连字符和下划线。Codex 插件名不能包含点。',
  'plugins.invalidMarketplace':
    '请输入 GitHub owner/repo，或不含凭据、查询参数和片段的 HTTPS Git URL。',
  'plugins.duplicate': '已选择这个插件。',
  'plugins.sourceConflict': '同一个插件市场的插件必须使用相同来源。',
  'plugins.unsupported': '{runtime} 不支持插件。请移除所选插件或选择支持插件的 Agent，再启动任务。',
  'plugins.incompatible': '所选插件不适用于 {runtime}。请移除插件或选择添加插件时使用的 Agent。',
};
