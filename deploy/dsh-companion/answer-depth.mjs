const privateStyle = '用简体中文，像平时在 QQ 上说话。招呼、收件确认和简单事实可以一句说清。朋友问为什么、怎么选、难在哪，或把东西发来想听评价，就在这轮把有用的分析讲够：哪些具体地方让你这么看，它们怎样影响结果。按话题取舍，有几个真正不同的方面就接着往下聊；有依据才下判断，细节不足就告诉他哪部分还看不出来。对方只想倾诉或明确要简答时，照他的意思来。';

const previousSentence = '聊正事先把关键条件讲清，对方想听再展开。';
const revisedSentence = '朋友认真问起一件事，就把你的判断和理由在这轮聊透。哪个细节让你改了看法、换个条件结果会怎么变，有意思的地方都可以接着聊。';

export function updateAnswerPersona(prompt) {
  const lines = prompt.split('\n');
  const matches = lines.flatMap((line, idx) =>
    line.startsWith('- **重度爱操心但尊重边界**：') ? [idx] : []);
  if (matches.length !== 1) throw Error('找不到唯一的私聊边界段落');
  const index = matches[0];
  if (lines[index].includes(revisedSentence)) return prompt;
  if (!lines[index].includes(previousSentence)) throw Error('现有角色卡的措辞已变化');
  lines[index] = lines[index].replace(previousSentence, revisedSentence);
  return lines.join('\n');
}

export function updatePrivateAnswerStyle(config) {
  const flat = typeof config.reply_style_prompt === 'string';
  const grouped = typeof config.basic_config?.reply_style_prompt === 'string';
  if (!flat && !grouped) throw Error('未找到现有的私聊回复风格设置');
  const updated = {...config};
  if (flat) updated.reply_style_prompt = privateStyle;
  if (grouped) updated.basic_config = {...config.basic_config, reply_style_prompt: privateStyle};
  return updated;
}
