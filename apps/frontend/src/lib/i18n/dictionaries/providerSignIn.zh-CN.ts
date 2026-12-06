// The Chinese for `./providerSignIn.ts`. Only `./zh-CN.ts` imports it (through
// `./accounts.zh-CN.ts`), so only readers of Chinese download it.

import type { providerSignInEn } from './providerSignIn';

export const providerSignInZhCN: Record<keyof typeof providerSignInEn, string> = {
  'providerSignIn.continue': '使用 {name} 继续',
  'providerSignIn.leaving': '正在打开 {name}…',
  'providerSignIn.termsBefore': '使用 {name} 继续，即表示你同意',
  'providerSignIn.termsLink': '服务条款',
  'providerSignIn.termsAfter': '。',
  'providerSignIn.or': '或',
  'providerSignIn.existingHint':
    '已有这里的账号？请在下方登录，再到“账号”页面关联 {name}，以免出现第二个账号。',
  'providerSignIn.startFailed': '无法开始使用 {name} 登录，请重试。',
  'providerSignIn.signupDescription': '使用 {name} 继续即可创建账号。',

  'providerSignIn.finishing': '正在完成登录…',
  'providerSignIn.finishingLink': '正在关联账号…',
  'providerSignIn.failedTitle': '无法登录',
  'providerSignIn.linkFailedTitle': '无法关联账号',
  'providerSignIn.incomplete': '打开此页面时缺少登录服务返回的信息，请重新开始。',
  'providerSignIn.denied': '登录服务没有让你登录。如需继续，请重新开始。',
  'providerSignIn.expired': '此次登录已过期或已被使用，请重新开始。',
  'providerSignIn.refused': '登录服务无法确认你的身份，请重新开始。',
  'providerSignIn.unavailable': '暂时无法连接登录服务。请几分钟后重试，或用其他方式登录。',
  'providerSignIn.signupClosed':
    '这里没有与你所登录账号关联的账号，且目前无法创建新账号。请用其他方式登录，或联系管理员。',
  'providerSignIn.identityLinked':
    '你登录所用的账号已关联到这里的另一个账号。如要使用那个账号，请退出后再次通过登录服务继续。',
  'providerSignIn.alreadyLinked': '此账号已关联登录服务的一个账号。请先在“账号”页面取消关联。',
  'providerSignIn.accountChanged': '进行期间你的账号发生了变化，请重新开始。',
  'providerSignIn.notOffered': '目前无法使用此登录服务。',
  'providerSignIn.finishFailed': '无法完成登录，请重试。',
  'providerSignIn.backToAccount': '返回“账号”页面',

  'providerSignIn.linked': '已关联',
  'providerSignIn.notLinked': '未关联',
  'providerSignIn.link': '关联',
  'providerSignIn.linkName': '关联 {name} 账号',
  'providerSignIn.linkExplain':
    '先确认是你本人，然后前往 {name} 登录。你在那里登录的 {name} 账号会关联到此账号，之后可以用它登录此账号。',
  'providerSignIn.linkContinue': '前往 {name}',
  'providerSignIn.linkStartFailed': '无法开始关联，请重试。',
  'providerSignIn.linkedNotice': '已关联 {name}。现在可以使用 {name} 继续来登录。',
  'providerSignIn.unlink': '取消关联',
  'providerSignIn.unlinkName': '取消关联 {name}',
  'providerSignIn.unlinkExplain':
    '取消后，使用 {name} 继续将不再登录此账号，此账号的其他会话也会退出登录。之后可以重新关联。',
  'providerSignIn.unlinked': '已取消关联 {name}。此账号的其他会话已退出登录。',
  'providerSignIn.lastMethod': '请先添加手机号，或邮箱和密码：否则此账号将无法登录。',
  'providerSignIn.notLinkedNow': '此账号已不再关联。',
  'providerSignIn.signInAgain': '使用 {name} 重新登录',
};
