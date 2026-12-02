import {createHash} from 'node:crypto';

export function compactBinding(binding) {
  return createHash('sha256').update('qq-compact-v1:' + binding).digest('hex');
}

export function compactContext(turn, resume, checkpoint) {
  const seen = resume ? checkpoint?.message_id ?? 0 : 0;
  const history = (turn.history ?? []).filter(row => row.id > seen && (!seen || row.role !== 'bot'));
  const memory = Array.isArray(turn.memory) ? turn.memory : [];
  return {
    question: turn.question,
    history,
    intentHistory: (turn.history ?? []).slice(-4).map(row => row.text.slice(0, 220)),
    memory,
    extra: turn.extra,
  };
}
