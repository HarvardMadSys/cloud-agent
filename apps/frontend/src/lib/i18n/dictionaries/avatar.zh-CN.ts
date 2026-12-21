// The Chinese for `./avatar.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { avatarEn } from './avatar';

export const avatarZhCN: Record<keyof typeof avatarEn, string> = {
  'composer.avatarAlt': '你的宝可梦伙伴头像',
  'composer.avatarDescription': '宝可梦伙伴保持不变，栖息地与环绕徽章会随近期工作变化。',
  'avatarGuide.title': '头像是如何生成的',
  'avatarGuide.choice': '上传的个人图片优先作为头像；没有上传图片时，使用你的宝可梦伙伴。',
  'avatarGuide.generation':
    '宝可梦头像由多层插画图形组合而成，无需照片或图像生成模型。在“新建任务”页上，它的栖息地与工作徽章来自对你在各项目中最近最多 50 条符合条件的请求进行英文关键词匹配。在本页，你的伙伴保持默认栖息地，不显示徽章。',
  'avatarGuide.character': '你的宝可梦伙伴',
  'avatarGuide.characterDescription':
    '账号会分配皮卡丘、妙蛙种子、小火龙、杰尼龟、伊布、耿鬼或胖丁，并保持固定的姿态与表情。轮廓、耳朵、尾巴与面容逐层组合，保留宝可梦熟悉的配色。',
  'avatarGuide.theme': '栖息地配色',
  'avatarGuide.themeDescription':
    '背景、光环与平台的配色反映最常出现的工作领域，为你的伙伴构建一个小小的栖息地。',
  'avatarGuide.badges': '工作徽章轨道',
  'avatarGuide.badgesDescription':
    '右上角最大的徽章表示最常见的工作领域，左侧徽章表示第二常见的领域，下方的小徽章表示其他近期领域。它们反映工作主题，不表示技能水平或成就。',
  'avatarGuide.default': '默认栖息地',
  'avatarGuide.defaultDescription':
    '未识别到工作领域时，伙伴使用账号固定的默认栖息地与装饰细节，不显示工作徽章。',
  'avatarGuide.legend': '工作领域的配色与徽章',
  'avatarGuide.legend.backend': '代码括号 · 蓝色 · 后端与 API',
  'avatarGuide.legend.frontend': '窗口 · 玫瑰色 · 前端与界面',
  'avatarGuide.legend.testing': '对勾 · 绿色 · 测试',
  'avatarGuide.legend.debugging': '虫子 · 金色 · 可靠性与调试',
  'avatarGuide.legend.security': '盾牌 · 紫色 · 安全',
  'avatarGuide.legend.data': '数据库 · 青色 · 数据与存储',
  'avatarGuide.legend.deployment': '云朵 · 桃色 · 部署与基础设施',
  'avatarGuide.controls':
    '栖息地与徽章在每次打开“新建任务”时根据你最近的请求计算，不会保存，也不受记忆设置影响；宝可梦及其姿态与表情始终不变。',
};
