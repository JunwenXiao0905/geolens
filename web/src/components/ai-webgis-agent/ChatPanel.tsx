
import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react';
import { AlertCircle, Bot, Check, Clock3, HelpCircle, Send, Upload, User, ChevronLeft, ChevronRight, CheckCircle2, XCircle, Trash2 } from 'lucide-react';
import type { AiWebgisAssistantPart, AiWebgisChatMessage, AiWebgisInteractionDecision, AiWebgisToolStatus, AiWebgisLayerState } from '@/lib/ai-webgis-agent/actions';
import type { AiWebgisRuntimeHealthResult } from '@/lib/ai-webgis-agent/runtime';
import type { LangGraphClient } from '@/lib/ai-webgis-agent/langgraph-client';
import { useMapStore } from '@/lib/ai-webgis-agent/store';
import { MarkdownContent } from '@/components/chat/MarkdownContent';

interface ChatPanelProps {
  messages: AiWebgisChatMessage[];
  onSubmitMessage: (message: string) => void;
  onSubmitInteractionDecision: (decision: AiWebgisInteractionDecision) => void;
  onUploadFile: (file: File) => void;
  onClearHistory?: () => void;
  isBusy: boolean;
  isUploading: boolean;
  hasPendingClarification: boolean;
  runtimeHealth: AiWebgisRuntimeHealthResult | null;
  /** 是否可折叠（PC端） */
  collapsible?: boolean;
  /** 是否已折叠 */
  collapsed?: boolean;
  /** 折叠状态变更回调 */
  onCollapsedChange?: (collapsed: boolean) => void;
  /** Optional LangGraph client for direct streaming (bypasses onSubmitMessage) */
  langgraphClient?: LangGraphClient;
  /** Callback when LangGraph streaming produces messages (for parent to track) */
  onLangGraphMessage?: (message: AiWebgisChatMessage) => void;
  /** Callback when LangGraph streaming produces layer updates */
  onLayerUpdate?: (layers: AiWebgisLayerState[]) => void;
  /** Pending interrupt from Planner (intent clarification, plan confirmation) */
  pendingInterrupt?: { stage: string; message: string } | null;
  /** Callback to resume from a user-facing interrupt */
  onResumeInterrupt?: (response: string) => void;
}

function ToolStatusIcon({ status }: { status: AiWebgisToolStatus }) {
  if (status === 'success') {
    return <Check size={13} className="text-muted" aria-hidden="true" />;
  }

  if (status === 'error') {
    return <AlertCircle size={13} className="text-error" aria-hidden="true" />;
  }

  return <Clock3 size={13} className="text-muted" aria-hidden="true" />;
}

function toolTypeLabel(toolType: string): string {
  return toolType === 'guardrail' ? '运行限制' : toolType;
}

function AssistantPart({
  part,
  onSubmitInteractionDecision,
}: {
  part: AiWebgisAssistantPart;
  onSubmitInteractionDecision: (decision: AiWebgisInteractionDecision) => void;
}) {
  if (part.kind === 'text') {
    return <MarkdownContent content={part.content} />;
  }

  if (part.kind === 'clarify' || part.kind === 'interaction') {
    const disabled = part.status !== 'pending';
    const title = part.kind === 'interaction' ? part.title : null;
    return (
      <div className="space-y-2 rounded-lg border border-border bg-base p-3">
        <div className="flex gap-2 text-sm leading-5 text-secondary">
          <HelpCircle size={16} className="mt-0.5 shrink-0 text-accent" aria-hidden="true" />
          <div className="min-w-0 flex-1">
            {title ? <div className="mb-1 text-xs font-medium uppercase tracking-wide text-muted">{title}</div> : null}
            <div className="font-medium text-primary">{part.question}</div>
            {part.detail ? (
              <div className={part.status === 'error' ? 'mt-1 text-xs text-error' : 'mt-1 text-xs text-muted'}>
                {part.detail}
              </div>
            ) : null}
          </div>
        </div>
        <div className="grid gap-2">
          {part.options.map((option) => {
            const selected = part.selectedOptionId === option.id;
            return (
              <button
                key={option.id}
                type="button"
                disabled={disabled}
                onClick={() => onSubmitInteractionDecision({
                  cardId: part.id,
                  promptId: part.kind === 'clarify' ? part.clarificationId : part.promptId,
                  decisionKind: part.kind === 'clarify' ? 'clarification' : part.decisionKind,
                  optionId: option.id,
                  value: option.value,
                })}
                className={`rounded-lg border px-3 py-2 text-left text-sm transition disabled:cursor-not-allowed ${
                  selected
                    ? 'border-accent bg-accent/10 text-primary'
                    : 'border-border bg-elevated text-secondary hover:border-accent hover:bg-accent/10'
                } ${disabled && !selected ? 'opacity-70' : ''}`}
              >
                <span className="block font-medium">{option.label}</span>
                {option.description ? <span className="mt-0.5 block text-xs text-muted">{option.description}</span> : null}
              </button>
            );
          })}
        </div>
      </div>
    );
  }

  const isError = part.status === 'error';

  return (
    <div className={`flex gap-2 text-xs leading-5 ${isError ? 'text-error' : 'text-muted'}`}>
      <div className="mt-1 flex h-4 w-4 shrink-0 items-center justify-center">
        <ToolStatusIcon status={part.status} />
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 items-baseline gap-2">
          <span className={`truncate font-medium ${isError ? 'text-error' : 'text-secondary'}`}>
            {toolTypeLabel(part.toolType)}
          </span>
          <time className="shrink-0 text-[11px] text-muted">{part.timestamp}</time>
        </div>
        <div className={isError ? 'text-error' : 'text-muted'}>{part.detail}</div>
      </div>
    </div>
  );
}

/**
 * 渲染后端连接状态图标。
 */
function ConnectionStatusIcon({ health }: { health: AiWebgisRuntimeHealthResult | null }) {
  if (!health) {
    return <div className="h-3.5 w-3.5 animate-pulse rounded-full bg-muted" aria-label="检测中" />;
  }

  if (health.ok) {
    return <CheckCircle2 size={14} className="text-success" aria-label="已连接" />;
  }

  return <XCircle size={14} className="text-error" aria-label="未连接" />;
}

function ChatMessage({
  message,
  onSubmitInteractionDecision,
}: {
  message: AiWebgisChatMessage;
  onSubmitInteractionDecision: (decision: AiWebgisInteractionDecision) => void;
}) {
  if (message.role === 'user') {
    return (
      <article className="flex justify-end gap-3">
        <div className="max-w-[85%] rounded-lg bg-accent px-3 py-2 text-sm leading-5 text-white">
          {message.content}
        </div>
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-accent/10 text-accent">
          <User size={16} aria-hidden="true" />
        </div>
      </article>
    );
  }

  return (
    <article className="flex gap-3">
      <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary text-white">
        <Bot size={16} aria-hidden="true" />
      </div>
      <div className="min-w-0 flex-1 space-y-2 py-1">
        {message.parts.map((part) => (
          <AssistantPart key={part.id} part={part} onSubmitInteractionDecision={onSubmitInteractionDecision} />
        ))}
      </div>
    </article>
  );
}

/**
 * PC端侧边栏对话面板
 *
 * 支持：
 * - 正常模式：固定宽度 340px
 * - 折叠模式：宽度 48px，只显示展开按钮
 *
 * LangGraph Integration:
 * - When langgraphClient is provided, ChatPanel uses it directly for streaming
 * - Otherwise, falls back to onSubmitMessage callback (backward compatible)
 */
export function ChatPanel({
  messages,
  onSubmitMessage,
  onSubmitInteractionDecision,
  onUploadFile,
  onClearHistory,
  isBusy,
  isUploading,
  hasPendingClarification,
  runtimeHealth,
  collapsible = false,
  collapsed = false,
  onCollapsedChange,
  langgraphClient,
  onLangGraphMessage,
  onLayerUpdate,
  pendingInterrupt,
  onResumeInterrupt,
}: ChatPanelProps) {
  const [draft, setDraft] = useState('');
  const [interruptDraft, setInterruptDraft] = useState('');
  const [isLangGraphBusy, setIsLangGraphBusy] = useState(false);
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const uploadInputRef = useRef<HTMLInputElement>(null);

  // Derived busy state: use parent's isBusy or internal LangGraph busy state
  const effectiveIsBusy = isBusy || isLangGraphBusy;

  useEffect(() => {
    const container = scrollContainerRef.current;
    if (!container || collapsed) return;

    container.scrollTop = container.scrollHeight;
  }, [messages, collapsed]);

  /**
   * Handle message submission via LangGraph client.
   * Streams responses and executes map actions via zustand store.
   */
  const handleLangGraphSubmit = async (message: string) => {
    if (!langgraphClient) return;

    setIsLangGraphBusy(true);

    // Create user message for display
    const userMessage: AiWebgisChatMessage = {
      id: `user-${Date.now()}`,
      role: 'user',
      content: message,
      timestamp: new Intl.DateTimeFormat('zh-CN', {
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
      }).format(new Date()),
    };
    onLangGraphMessage?.(userMessage);

    // Create assistant message placeholder
    const assistantMessage: AiWebgisChatMessage = {
      id: `assistant-${Date.now()}`,
      role: 'assistant',
      parts: [],
      timestamp: new Intl.DateTimeFormat('zh-CN', {
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
      }).format(new Date()),
    };
    onLangGraphMessage?.(assistantMessage);

    try {
      // Stream from LangGraph client
      for await (const chunk of langgraphClient.streamRun({ message })) {
        // Handle streaming messages - note: messages streamMode is now disabled
        // This handler is kept for future use if messages mode is re-enabled
        if (chunk.type === 'messages/partial' || chunk.type === 'messages/complete') {
          // Extract text content from LangGraph message format
          const messageData = chunk.data as Array<{ type: string; content?: string }>;
          if (Array.isArray(messageData)) {
            for (const msg of messageData) {
              // Fix: LangGraph returns 'ai' type, not 'text'
              if (msg.type === 'ai' && msg.content) {
                // Update assistant message with text part
                const textPart: AiWebgisAssistantPart = {
                  id: `text-${Date.now()}`,
                  kind: 'text',
                  content: msg.content,
                };
                // Append to existing assistant message
                const updatedAssistant: AiWebgisChatMessage = {
                  ...assistantMessage,
                  parts: [...assistantMessage.parts, textPart],
                };
                onLangGraphMessage?.(updatedAssistant);
              }
            }
          }
        }

        // Handle custom events (map actions)
        if (chunk.type === 'custom') {
          const customData = chunk.data as { action?: unknown };
          if (customData?.action) {
            // Execute map action via zustand store
            const result = await useMapStore.getState().execute(customData.action as any);
            if (result.ok) {
              // Sync layers after action execution
              const layers = useMapStore.getState().layers;
              onLayerUpdate?.(layers);
            }
          }
        }

        // Handle values event (state updates)
        if (chunk.type === 'values') {
          const valuesData = chunk.data as { layers?: unknown; camera?: unknown };
          if (valuesData?.layers) {
            onLayerUpdate?.(valuesData.layers as AiWebgisLayerState[]);
          }
        }
      }
    } catch (error) {
      // Add error part to assistant message
      const errorPart: AiWebgisAssistantPart = {
        id: `error-${Date.now()}`,
        kind: 'tool',
        toolType: 'system',
        status: 'error',
        detail: error instanceof Error ? error.message : String(error),
        timestamp: new Intl.DateTimeFormat('zh-CN', {
          hour: '2-digit',
          minute: '2-digit',
          second: '2-digit',
        }).format(new Date()),
      };
      const errorAssistant: AiWebgisChatMessage = {
        ...assistantMessage,
        parts: [...assistantMessage.parts, errorPart],
      };
      onLangGraphMessage?.(errorAssistant);
    } finally {
      setIsLangGraphBusy(false);
    }
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    // If there's a pending interrupt, send resume response instead of new message
    if (pendingInterrupt && onResumeInterrupt) {
      const response = interruptDraft.trim() || draft.trim();
      if (!response) return;
      onResumeInterrupt(response);
      setInterruptDraft('');
      setDraft('');
      return;
    }

    const nextMessage = draft.trim();
    if (!nextMessage || effectiveIsBusy || hasPendingClarification) return;

    // Use LangGraph client if provided, otherwise fallback to callback
    if (langgraphClient) {
      void handleLangGraphSubmit(nextMessage);
    } else {
      onSubmitMessage(nextMessage);
    }
    setDraft('');
  };

  const handleSelectUpload = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    onUploadFile(file);
    event.target.value = '';
  };

  const toggleCollapsed = () => {
    onCollapsedChange?.(!collapsed);
  };

  // 折叠状态：只显示展开按钮
  if (collapsible && collapsed) {
    return (
      <section className="flex flex-col items-center justify-center w-12 h-full bg-elevated border-l border-border">
        <button
          type="button"
          onClick={toggleCollapsed}
          aria-label="展开对话面板"
          className="flex h-10 w-10 items-center justify-center rounded-lg text-muted transition hover:bg-hover hover:text-primary"
        >
          <ChevronRight size={18} aria-hidden="true" />
        </button>
      </section>
    );
  }

  return (
    <section className="flex h-full min-h-0 flex-col bg-elevated border-l border-border">
      {/* 标题栏：AI Chat + 状态图标 + 清除历史按钮 */}
      <div className="border-b border-border px-4 py-3">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-semibold text-primary">AI Chat</h2>
            <ConnectionStatusIcon health={runtimeHealth} />
          </div>
          <div className="flex items-center gap-1">
            {onClearHistory && (
              <button
                type="button"
                onClick={onClearHistory}
                disabled={effectiveIsBusy || hasPendingClarification}
                aria-label="清除对话历史"
                title="清除对话历史（开始新对话）"
                className="flex h-7 w-7 items-center justify-center rounded-lg text-muted transition hover:bg-hover hover:text-error disabled:opacity-50 disabled:cursor-not-allowed"
              >
                <Trash2 size={14} aria-hidden="true" />
              </button>
            )}
            {collapsible && (
              <button
                type="button"
                onClick={toggleCollapsed}
                aria-label="折叠对话面板"
                title="折叠对话面板"
                className="flex h-7 w-7 items-center justify-center rounded-lg text-muted transition hover:bg-hover hover:text-primary"
              >
                <ChevronLeft size={16} aria-hidden="true" />
              </button>
            )}
          </div>
        </div>
      </div>

      <div ref={scrollContainerRef} className="min-h-0 flex-1 overflow-auto px-4 py-4">
        {messages.length === 0 ? (
          <div className="flex h-full min-h-40 items-center justify-center rounded-lg border border-dashed border-border px-4 py-6 text-center text-sm leading-6 text-muted">
            输入"加载海淀区边界"、"加载数据"或"做缓冲区"开始演示。
          </div>
        ) : (
          <div className="space-y-4">
            {messages.map((message) => (
              <ChatMessage key={message.id} message={message} onSubmitInteractionDecision={onSubmitInteractionDecision} />
            ))}
          </div>
        )}
      </div>

      {/* Interrupt prompt banner */}
      {pendingInterrupt && (
        <div className="mx-4 my-2 rounded-lg border border-accent/40 bg-accent/5 px-3 py-2">
          <div className="flex items-center gap-2 text-sm text-primary">
            <HelpCircle size={16} className="text-accent" aria-hidden="true" />
            <span className="font-medium">{pendingInterrupt.message}</span>
          </div>
        </div>
      )}

      <form onSubmit={handleSubmit} className="border-t border-border p-4">
        <input
          ref={uploadInputRef}
          type="file"
          accept=".geojson,.json,application/geo+json,application/json"
          className="hidden"
          onChange={handleSelectUpload}
        />
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={effectiveIsBusy || isUploading}
            aria-label="上传 GeoJSON"
            title="上传 GeoJSON"
            onClick={() => uploadInputRef.current?.click()}
            className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-border bg-surface text-muted transition hover:bg-hover hover:text-primary disabled:opacity-50"
          >
            <Upload size={16} aria-hidden="true" />
          </button>
          <input
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            disabled={effectiveIsBusy || isUploading}
            placeholder={pendingInterrupt ? '请回复上述问题...' : hasPendingClarification ? '请先选择上方澄清选项' : '做缓冲区分析，或先上传 GeoJSON'}
            className="h-10 min-w-0 flex-1 rounded-lg border border-border px-3 text-sm text-primary outline-none transition placeholder:text-muted focus:border-accent focus:ring-2 focus:ring-accent/20 disabled:bg-hover"
          />
          <button
            type="submit"
            disabled={!!(effectiveIsBusy || isUploading || (!pendingInterrupt && (hasPendingClarification || draft.trim().length === 0)) || (pendingInterrupt && draft.trim().length === 0))}
            aria-label="发送"
            title="发送"
            className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-accent text-white transition hover:bg-accent-secondary disabled:opacity-50"
          >
            <Send size={16} aria-hidden="true" />
          </button>
        </div>
      </form>
    </section>
  );
}
