import type { chatStepsEn } from './chatSteps';

export const chatStepsZhCN: Record<keyof typeof chatStepsEn, string> = {
  'step.run': '运行 {command}',
  'step.read': '读取 {file}',
  'step.create': '创建 {file}',
  'step.write': '写入 {file}',
  'step.edit': '编辑 {file}',
  'step.search': '搜索 {query}',
  'step.fetch': '获取 {url}',
  'step.webSearch': '在网上搜索 {query}',
  'step.edits': '{count} 处编辑',
  'step.lines.one': '{count} 行',
  'step.lines.other': '{count} 行',
  'step.running': '运行中',
  'step.exitCode': '退出码 {code}',

  'step.evidence': '{title}的详情',
  'step.showEarlier': '显示前面的 {count} 行',
  'step.showAllLines': '显示全部 {count} 行',
  'step.showOtherEdits.one': '显示另外 1 处编辑',
  'step.showOtherEdits.other': '显示另外 {count} 处编辑',
  'step.showLess': '收起',
  'step.editNumber': '第 {number} 处编辑，共 {count} 处',
  'step.outputCut': '保存的输出被截断，这里不是全部内容。',
  'step.inTrajectory': '在 Trajectory 中打开',
  'step.inTrajectoryOf': '在 Trajectory 中打开：{title}',

  'stretch.steps.one': '{count} 个步骤',
  'stretch.steps.other': '{count} 个步骤',
  'stretch.failed': '{steps}，{failed} 个失败',
  'stretch.recovered': '{steps}，{failed} 个失败后已恢复',
  'stretch.liveAfter': '{status}，此前已完成 {steps}',
  'stretch.notes': 'Agent 的说明',

  'subagentStep.background': '已在后台启动',

  'reasoning.open': 'Agent 推理：{line}',
};
