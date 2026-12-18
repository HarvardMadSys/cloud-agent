// The Chinese for `./accounts.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import { accountAdminZh } from './accountAdmin.zh-CN';
import { accountParityZh } from './accountParity.zh-CN';
import { providerSignInZhCN } from './providerSignIn.zh-CN';
import { sessionGateZh } from './sessionGate.zh-CN';
import { termsReaderZh } from './termsReader.zh-CN';

import type { accountsEn } from './accounts';

export const accountsZh: Record<keyof typeof accountsEn, string> = {
  ...accountParityZh,
  ...termsReaderZh,
  ...providerSignInZhCN,
  ...accountAdminZh,
  ...sessionGateZh,
  'common.loading': '加载中…',
  'common.retry': '重试',
  'common.opensInNewTab': '（在新标签页中打开）',
  'common.refreshFailed': '刷新失败，正在显示上次成功读取的内容。',
  'common.failed': '出了点问题，请重试。',
  'common.networkError': '网络错误，请检查网络连接。',
  'common.tooManyRequests': '请求过于频繁，请稍后再试。',
  'common.timedOut': '请求超时，请重试。',
  'common.unavailable': '服务暂时不可用，请稍后再试。',
  'common.serverError': '服务器出错，请稍后再试。',
  'common.unknownError': '发生未知错误，请重试。',

  'account.login': '登录',
  'signup.stepAccount': '账号',
  'signup.stepVerify': '验证邮箱',
  'signup.stepAccess': '获得权限',
  'account.loginDescription': '登录后进入你的工作区。',
  'account.signup': '创建账号',
  'account.email': '邮箱',
  'account.password': '密码',
  'account.confirmPassword': '确认密码',
  'account.passwordRules': '使用 8–1024 个字符，包含大写字母、小写字母和数字。',
  'account.passwordMismatch': '两次输入的密码不一致。',
  'account.ruleLength': '至少 8 个字符',
  'account.ruleUpper': '大写字母',
  'account.ruleLower': '小写字母',
  'account.ruleNumber': '数字',
  'account.showPassword': '显示密码',
  'account.backLogin': '返回登录',
  'account.signingIn': '正在登录…',
  'account.saving': '正在提交…',
  'account.resend': '重新发送验证邮件',
  'account.forgot': '忘记密码？',
  'account.sendLink': '发送邮件',
  'account.checkEmail': '查看邮箱',
  'account.signupSent':
    '如果该邮箱可以注册，你将收到验证链接。验证后登录即可提交申请。若已有账号，请登录或重置密码。',
  'account.signupSentCode':
    '如果该邮箱可以注册，你将收到一封含验证链接和 6 位验证码的邮件。请在下方输入验证码，或打开邮件中的链接。验证后登录即可提交申请。若已有账号，请登录或重置密码。',
  'account.mailSent': '如果该账号符合条件，我们将发送邮件。请检查收件箱和垃圾邮件。',
  'account.mailUnavailable': '此部署无法发送邮件，因此无法发送该链接。请联系服务管理员。',
  'account.resetPassword': '重置密码',
  'account.verifyEmail': '验证邮箱',
  'account.verifyDescription': '确认此邮箱地址以完成账号创建。',
  'account.verifyDone': '邮箱验证成功。请登录并申请使用 Cloud Agent。',
  'account.verifyNeedsPassword':
    '请输入你为此账号设置的密码，或在你注册或登录时使用的浏览器中打开邮件里的链接。忘记密码？可通过邮件重置：重置链接在任何浏览器中都能使用，并会同时验证此邮箱。',
  'account.resetDone': '密码已更新，之前的登录会话已失效。请使用新密码登录。',
  'account.missingToken': '此链接不完整。请重新获取邮件并打开其中的链接。',
  'account.missingTokenCode': '此链接不完整。请改为输入邮件中的验证码，或重新获取邮件。',
  'account.emailCode': '邮件中的验证码',
  'account.emailCodeHint': '请在此输入验证邮件中的 6 位验证码，或打开邮件中的链接。',
  'account.emailCodeNeedsPassword':
    '请连同验证码输入你为此账号设置的密码，或在你注册或登录时使用的浏览器中输入验证码。忘记密码？可通过邮件重置：重置链接在任何浏览器中都能使用，并会同时验证此邮箱。',
  'account.emailCodeInvalid':
    '验证码无效。请输入最新一封验证邮件中的验证码，或打开其中的链接。输错五次后，请重新获取邮件。',
  'account.emailCodeLinkOnly':
    '此邮箱不能用验证码验证。请打开最新一封验证邮件中的链接，或重新获取邮件并打开其中的链接。',
  'account.newLink': '获取新链接',
  'account.unavailable': '账号注册暂不可用',
  'account.registrationClosed': '此服务目前未开放本地账号注册。',
  'account.signout': '退出登录',
  'waitlist.title': 'Cloud Agent 使用申请',
  'waitlist.description': '你的账号已就绪。使用 Agent 需要单独审批。',
  'waitlist.status.not_applied': '申请使用',
  'waitlist.status.pending': '等待审核',
  'waitlist.status.approved': '已获批',
  'waitlist.status.rejected': '申请未通过',
  'waitlist.status.revoked': '使用权限已撤销',
  'waitlist.body.not_applied': '请介绍你计划如何使用 Cloud Agent，管理员将审核你的申请。',
  'waitlist.body.pending': '我们已收到你的申请。你可以随时登录这里查看进度。',
  'waitlist.body.approved': '你现在可以使用 Cloud Agent。配置模型连接后即可开始。',
  'waitlist.body.rejected': '你可以更新使用说明并重新提交申请。',
  'waitlist.body.revoked': '当前无法启动新的 Agent 工作。你可以重新提交申请。',
  'waitlist.purpose': '你计划如何使用 Cloud Agent？',
  'waitlist.purposeHint': '选填，最多 2,000 个字符。请勿填写密钥等敏感信息。',
  'waitlist.apply': '提交申请',
  'waitlist.reapply': '重新申请',
  'waitlist.refresh': '刷新状态',
  'waitlist.openAgent': '进入 Cloud Agent',
  'waitlist.loadFailed': '无法加载申请，请尝试刷新状态。',
};
