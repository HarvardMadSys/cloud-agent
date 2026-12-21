// The Chinese for `./goal.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { goalEn } from './goal';

export const goalZhCN: Record<keyof typeof goalEn, string> = {
  // 目标的一切都在这条消息框上方的小状态条里,以及下面的 `/goal` 命令里。
  // 没有弹窗,也就没有弹窗文案。
  'goal.region': '当前目标',
  'goal.options': '目标更多操作',
  'goal.needsInput': '需要你确认',
  'goal.objective': '目标',
  'goal.objectiveTooLong': '目标最多 {max} 个字符。',
  // 轮数是统计值;只有用户自己写了上限时才显示总数。
  'goal.roundsRun': '已执行 {used} 轮',
  'goal.roundsBounded': '已执行 {used} 轮(上限 {max} 轮)',
  'goal.active': '进行中',
  'goal.activeWaiting': '等待下一轮',
  'goal.activeRepairing': '正在更新报告',
  'goal.paused': '已暂停',
  'goal.pausedFork': '这是分叉出的任务,目标不会自动继续',
  'goal.pausedRunning': '正在跑的这一轮会跑完;要立刻结束请点「停止」。',
  'goal.pauseHint': '暂停后正在跑的这一轮会跑完;要立刻中断请点「停止」。',
  'goal.complete': '已完成',
  'goal.completeReported': 'Agent 已报告完成。',
  'goal.pause': '暂停',
  'goal.resume': '继续',
  'goal.edit': '编辑目标',
  'goal.clear': '清除目标',
  'goal.actionFailed': '无法更新目标',
  'goal.commandFailed': '无法设置目标',
  // 按钮名是动作,提示是后果:提示要说清楚每个操作影响到哪一步。
  'goal.resumeHint': '继续这个目标,并安排下一轮',
  'goal.editHint': '修改目标;正在跑的这一轮不受影响',
  'goal.clearHint': '移除目标并停止后续自动续跑;任务和执行历史都会保留',
  'goal.clearConfirm': '清除此目标？后续自动续跑将停止；任务和执行历史都会保留。',
  // 唯一存在的上限是用户自己写的,产品里没有任何地方能改它。
  // 所以「继续」就是解除它的入口,状态条要把这件事说清楚。
  'goal.limitResumeLifts': '点「继续」会解除你为这个目标设置的 {max} 轮上限。',
  'goal.limitResumeLiftsHint': '继续,并解除你设置的轮次上限',
  'goal.editSave': '保存',
  'goal.editSaving': '保存中…',
  'goal.editCancel': '取消',
  'goal.needsObjective': '补上什么算完成——例如 /goal 让单元测试全绿',
  // 目标停下来的原因,每个 pause_reason 一条。
  'goal.pauseUser': '你暂停了它',
  'goal.pauseFork': '这个任务是分叉出来的',
  'goal.pauseNeedsInput': 'Agent 需要你补充信息',
  'goal.pauseRoundLimit': '轮次已用完',
  'goal.pauseExecutionFailed': '有一轮失败了',
  'goal.pauseCancelled': '有一轮被取消了',
  'goal.pauseReportInvalid': '完成报告无法解析',
  'goal.pauseReportUnavailable': 'Agent 的最终消息无法读取',
  'goal.pauseRuntimeUnsupported': '这个任务的 Agent 无法上报目标进展',
  'goal.pauseContextLost': '沙箱上下文丢失',
  'goal.pauseAccessDenied': '仓库访问权限已失效',
  'goal.pauseQuotaUnavailable': '推理配额不可用',
  'goal.pauseSchedulingFailed': '平台没能安排下一轮',
  'goal.pauseArchived': '任务已归档',
  'goal.pauseUnknown': '它停了下来',
  'goal.turnWork': '第 {round} 轮 · 自动继续',
  'goal.turnRepair': '修正轮',
  'goal.reportComplete': '完成',
  'goal.reportNeedsInput': '需要补充信息',
  'goal.reportUnreadable': '报告无法读取',
};
