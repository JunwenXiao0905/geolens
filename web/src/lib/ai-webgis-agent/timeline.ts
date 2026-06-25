import type {
  AiWebgisChatMessage,
  AiWebgisToolStatus,
  AiWebgisToolType,
} from './actions';
import type { TimelineEntry } from './langgraph-client';

export function formatTimelineTime(iso?: string): string {
  const date = iso ? new Date(iso) : new Date();
  const valid = !Number.isNaN(date.getTime()) ? date : new Date();
  return new Intl.DateTimeFormat('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  }).format(valid);
}

export function mergeTimeline(prev: TimelineEntry[], incoming: TimelineEntry[]): TimelineEntry[] {
  if (incoming.length === 0) return prev;
  const merged = [...prev];
  const index = new Map<string, number>();
  merged.forEach((entry, i) => { if (entry.id) index.set(entry.id, i); });
  for (const entry of incoming) {
    const existing = entry.id !== undefined ? index.get(entry.id) : undefined;
    if (existing !== undefined) {
      merged[existing] = entry;
    } else {
      if (entry.id !== undefined) index.set(entry.id, merged.length);
      merged.push(entry);
    }
  }
  return merged;
}

export function timelineToMessages(entries: TimelineEntry[]): AiWebgisChatMessage[] {
  const out: AiWebgisChatMessage[] = [];
  let current: Extract<AiWebgisChatMessage, { role: 'assistant' }> | null = null;

  const ensureAssistant = (ts?: string, entryId?: string) => {
    if (!current) {
      // id 用本分组首个 entry 的 id(稳定),避免用数组索引 out.length 导致 key 抖动
      // (timeline 结构变化时索引变 → React key 变 → 消息组件重 mount → 页面闪烁)
      current = { id: `asst-${entryId ?? out.length}`, role: 'assistant', parts: [], timestamp: formatTimelineTime(ts) };
      out.push(current);
    }
    return current;
  };

  for (const entry of entries) {
    if (entry.kind === 'user') {
      current = null;
      out.push({ id: entry.id, role: 'user', content: entry.content, timestamp: formatTimelineTime(entry.timestamp) });
    } else if (entry.kind === 'assistant_text') {
      ensureAssistant(entry.timestamp, entry.id).parts.push({ id: entry.id, kind: 'text', content: entry.content });
    } else if (entry.kind === 'tool') {
      ensureAssistant(entry.timestamp, entry.id).parts.push({
        id: entry.id,
        kind: 'tool',
        toolType: entry.tool_type as AiWebgisToolType,
        status: entry.status as AiWebgisToolStatus,
        detail: entry.detail,
        timestamp: formatTimelineTime(entry.timestamp),
      });
    } else if (entry.kind === 'interaction_card') {
      ensureAssistant(entry.timestamp, entry.id).parts.push({
        id: entry.id,
        kind: 'interaction',
        promptId: entry.prompt_id,
        decisionKind: entry.decision_kind,
        title: entry.title,
        question: entry.question,
        options: entry.options,
        status: (entry.status ?? 'pending') as 'pending' | 'submitting' | 'resolved' | 'error',
        selectedOptionId: entry.selected_option_id,
        detail: entry.detail,
      });
    }
  }

  return out.slice(-60);
}
