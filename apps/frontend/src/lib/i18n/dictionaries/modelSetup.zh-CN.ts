import type { modelSetupEn } from './modelSetup';

export const modelSetupZhCN: Record<keyof typeof modelSetupEn, string> = {
  'modelSetup.running': '正在设置你的模型',
  'modelSetup.usable': '你的第一个模型已就绪',
  'modelSetup.done': '你的模型已就绪',
  'modelSetup.account': '正在创建账号',
  'modelSetup.key': '正在获取 key',
  'modelSetup.starting': '正在检查你的模型',
  'modelSetup.checking': '正在检查 {model}',
  'modelSetup.saving': '正在保存你的模型',
  'modelSetup.added.one': '已添加 1 个模型',
  'modelSetup.added.other': '已添加 {count} 个模型',
  'modelSetup.count': '{checked}/{total}',
};
