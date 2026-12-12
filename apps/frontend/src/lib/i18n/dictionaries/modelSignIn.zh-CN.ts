// The Chinese for `./modelSignIn.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { modelSignInEn } from './modelSignIn';

export const modelSignInZhCN: Record<keyof typeof modelSignInEn, string> = {
  'modelSignIn.action': '创建或关联 {name} 账号',
  'modelSignIn.leaving': '正在打开 {name}…',
  'modelSignIn.description':
    '在 {name} 注册，或登录你在那里已有的账号，并为此账号批准一个 key。回来后它会成为你自己的连接，并且已经验证。费用和使用额度由 {name} 管理。',
  'modelSignIn.noticeDescription':
    '创建 {name} 账号或关联已有账号，一步获得你自己的 key。也可以填写其他服务商的 Base URL、API key 和模型 ID。',
  'modelSignIn.manual': '手动添加连接',
  'modelSignIn.setUp': '设置模型',
  'modelSignIn.settingUp': '正在设置模型…',
  'modelSignIn.setUpDescription':
    '一键获取运行智能体所需的模型。它们会加入你的连接，并且已经验证。',
  'modelSignIn.setUpNoticeDescription':
    '一键设置模型即可运行任务。也可以填写其他服务商的 Base URL、API key 和模型 ID。',
  'modelSignIn.setUpFailed': '无法设置模型，请重试。',
  'modelSignIn.startFailed': '无法开始登录，请重试。',
  'modelSignIn.finishing': '正在保存新的模型连接…',
  'modelSignIn.failedTitle': '无法连接模型服务商',
  'modelSignIn.missingCode': '服务商没有返回授权码，未保存任何内容。请回到模型页面重新开始。',
  'modelSignIn.missingState': '服务商没有返回登录状态，未保存任何内容。请回到模型页面重新开始。',
  'modelSignIn.denied': '服务商那边没有批准 key，未保存任何内容。',
  'modelSignIn.finishFailed': '无法保存连接。请回到模型页面重新开始。',
  'modelSignIn.refused.expired': '此次登录已过期或已被使用。请回到模型页面重新开始。',
  'modelSignIn.refused.inProgress': '你的模型正在设置中。请一分钟后刷新页面。',
  'modelSignIn.refused.rateLimited':
    '过去一小时内你发起登录的次数过多。请稍后再试，或手动添加连接。',
  'modelSignIn.refused.disabled': '此部署尚未开启模型连接功能。',
  'modelSignIn.back': '返回模型',
  'modelSignIn.savedTitle': '已连接 {name}',
  'modelSignIn.skipped':
    '未添加：{models}。它们已在你的其他连接中，或没有 Agent 能用此 key 使用它们。',
  'modelSignIn.continue': '继续',
};
