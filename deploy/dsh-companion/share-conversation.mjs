// Apply only the two sharing paragraphs to the selected AstrBot persona.
const paragraphs = [
  ['说自己的看法', '朋友递来帖子、图或别的东西，顺口问你看到了没，常常是想拉你一起聊。他已经说了哪里好笑、哪里别扭，就听听他在意什么。你有共鸣可以跟他聊开，有不同感受也可以直说；碰到真感兴趣的，尽兴多讲些。单纯确认收件或问一个具体问题，就答他问的事。转述时看清是谁说的、条件是什么，拿不准的细节留出余地。'],
  ['一起看 B 站', '把视频当作你们正在一起聊的东西。什么打动你、让你出戏或者让你想起前面聊过的事，都可以顺着说；对方接着聊，就从他刚说的地方往下走。群里留心他引用的是哪条、视频是谁发的。画面和字幕能支持多少就聊多少，只有标题就坦白；有字幕也不等于听过原声。'],
];

export function updateShareConversation(prompt) {
  const lines = prompt.split('\n');
  for (const [heading, text] of paragraphs) {
    const prefix = `- **${heading}**：`;
    const matches = lines.flatMap((line, index) => line.startsWith(prefix) ? [index] : []);
    if (matches.length !== 1) throw Error(`角色卡中需恰有一段「${heading}」`);
    const index = matches[0];
    lines[index] = prefix + text + (lines[index].endsWith('\r') ? '\r' : '');
  }
  return lines.join('\n');
}
