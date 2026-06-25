
import { useEffect, useRef, useState, useCallback, type FormEvent, type ChangeEvent } from 'react';
import { AlertCircle, Bot, Check, Clock3, HelpCircle, Send, Upload, User, X, CheckCircle2, Trash2 } from 'lucide-react';
import type { AiWebgisAssistantPart, AiWebgisChatMessage, AiWebgisInteractionDecision, AiWebgisToolStatus } from '@/lib/ai-webgis-agent/actions';
import type { AiWebgisRuntimeHealthResult } from '@/lib/ai-webgis-agent/runtime';
import { MarkdownContent } from '@/components/chat/MarkdownContent';

interface ChatDrawerProps {
  messages: AiWebgisChatMessage[];
  onSubmitMessage: (message: string) => void;
  onSubmitInteractionDecision: (decision: AiWebgisInteractionDecision) => void;
  onUploadFile: (file: File) => void;
  onClearHistory?: () => void;
  isBusy: boolean;
  isUploading: boolean;
  hasPendingClarification: boolean;
  runtimeHealth: AiWebgisRuntimeHealthResult | null;
  /** Pending interrupt from Planner */
  pendingInterrupt?: { stage: string; message: string } | null;
  /** Callback to resume from a user-facing interrupt */
  onResumeInterrupt?: (response: string) => void;
}

// 高度常量（vh percentage）
const MIN_HEIGHT = 12; // 拖动条 + 输入区域的最小高度
const CONTENT_THRESHOLD = 30; // 开始显示对话内容
const DEFAULT_EXPANDED_HEIGHT = 60; // 发送后默认高度
const MAX_HEIGHT = 85;

// 固定高度像素值
const DRAG_BAR_HEIGHT = 24; // 拖动条高度
const INPUT_AREA_HEIGHT = 58; // 输入区域高度（py-3 + h-10 + border-t）

function ToolStatusIcon({ status }: { status: AiWebgisToolStatus }) {
  if (status === 'success') {
    return <Check size={13} className="text-muted" aria-hidden="true" />;
  }

  if (status === 'error') {
    return <AlertCircle size={13} className="text-error" aria-hidden="true" />;
  }

  return <Clock3 size={13} className="text-muted" aria-hidden="true" />;
}

function ConnectionStatusIcon({ health }: { health: AiWebgisRuntimeHealthResult | null }) {
  if (!health) {
    return <div className="h-3.5 w-3.5 animate-pulse rounded-full bg-muted" aria-label="检测中" />;
  }

  if (health.ok) {
    return <CheckCircle2 size={14} className="text-success" aria-label="已连接" />;
  }

  return <X size={14} className="text-error" aria-label="未连接" />;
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
          <span className={`truncate font-medium ${isError ? 'text-error' : 'text-muted'}`}>
            {toolTypeLabel(part.toolType)}
          </span>
          <time className="shrink-0 text-[11px] text-muted">{part.timestamp}</time>
        </div>
        <div className={isError ? 'text-error' : 'text-muted'}>{part.detail}</div>
      </div>
    </div>
  );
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
 * 移动端底部抽屉式对话面板
 *
 * 使用绝对定位实现稳定的布局：
 * - 拖动条固定在 drawer 顶部
 * - 输入区域固定在 drawer 底部
 * - 对话内容填充中间区域，用 opacity 控制可见性
 */
export function ChatDrawer({
  messages,
  onSubmitMessage,
  onSubmitInteractionDecision,
  onUploadFile,
  onClearHistory,
  isBusy,
  isUploading,
  hasPendingClarification,
  runtimeHealth,
  pendingInterrupt,
  onResumeInterrupt,
}: ChatDrawerProps) {
  const [draft, setDraft] = useState('');
  const [interruptDraft, setInterruptDraft] = useState('');
  const [drawerHeight, setDrawerHeight] = useState(MIN_HEIGHT);
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const uploadInputRef = useRef<HTMLInputElement>(null);
  const drawerRef = useRef<HTMLDivElement>(null);
  const [dragY, setDragY] = useState<number | null>(null);

  // 是否显示对话内容
  const showContent = drawerHeight >= CONTENT_THRESHOLD;

  // 滚动到最新消息
  useEffect(() => {
    const container = scrollContainerRef.current;
    if (!container || !showContent) return;

    container.scrollTop = container.scrollHeight;
  }, [messages, showContent]);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    // If there's a pending interrupt, send resume response
    if (pendingInterrupt && onResumeInterrupt) {
      const response = interruptDraft.trim() || draft.trim();
      if (!response) return;
      onResumeInterrupt(response);
      setInterruptDraft('');
      setDraft('');
      setDrawerHeight(DEFAULT_EXPANDED_HEIGHT);
      return;
    }

    const nextMessage = draft.trim();
    if (!nextMessage || isBusy || hasPendingClarification) return;

    onSubmitMessage(nextMessage);
    setDraft('');
    setDrawerHeight(DEFAULT_EXPANDED_HEIGHT);
  };

  const handleSelectUpload = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    onUploadFile(file);
    event.target.value = '';
  };

  // 拖动开始
  const handleDragStart = useCallback((clientY: number) => {
    setDragY(clientY);
  }, []);

  // 拖动移动
  const handleDragMove = useCallback((clientY: number) => {
    if (dragY === null) return;
    const deltaY = dragY - clientY;
    const newHeight = Math.max(MIN_HEIGHT, Math.min(MAX_HEIGHT, drawerHeight + deltaY / window.innerHeight * 100));
    setDrawerHeight(newHeight);
    setDragY(clientY);
  }, [dragY, drawerHeight]);

  // 拖动结束
  const handleDragEnd = useCallback(() => {
    setDragY(null);

    // 自动吸附到最近的边界
    if (drawerHeight > MIN_HEIGHT && drawerHeight < CONTENT_THRESHOLD) {
      const midpoint = (MIN_HEIGHT + CONTENT_THRESHOLD) / 2;
      setDrawerHeight(drawerHeight < midpoint ? MIN_HEIGHT : CONTENT_THRESHOLD);
    }
  }, [drawerHeight]);

  // 拖动事件监听
  useEffect(() => {
    if (dragY === null) return;

    const handleTouchMove = (e: TouchEvent) => {
      handleDragMove(e.touches[0].clientY);
    };

    const handleMouseMove = (e: MouseEvent) => {
      handleDragMove(e.clientY);
    };

    const handleEnd = () => handleDragEnd();

    window.addEventListener('touchmove', handleTouchMove, { passive: true });
    window.addEventListener('mousemove', handleMouseMove);
    window.addEventListener('touchend', handleEnd);
    window.addEventListener('mouseup', handleEnd);

    return () => {
      window.removeEventListener('touchmove', handleTouchMove);
      window.removeEventListener('mousemove', handleMouseMove);
      window.removeEventListener('touchend', handleEnd);
      window.removeEventListener('mouseup', handleEnd);
    };
  }, [dragY, handleDragMove, handleDragEnd]);

  // 计算内容区域的定位
  // 当 showContent = false 时，设置 height: 0 避免负高度导致的空白
  const contentStyle: React.CSSProperties = showContent
    ? {
        top: DRAG_BAR_HEIGHT,
        bottom: INPUT_AREA_HEIGHT,
        opacity: 1,
        pointerEvents: 'auto',
      }
    : {
        top: DRAG_BAR_HEIGHT,
        height: 0,
        opacity: 0,
        pointerEvents: 'none',
      };

  return (
    <div
      ref={drawerRef}
      className="fixed bottom-0 left-0 right-0 z-50 bg-elevated border-t border-border shadow-lg lg:hidden"
      style={{
        height: `${drawerHeight}vh`,
        maxHeight: `${MAX_HEIGHT}vh`,
      }}
    >
      {/* 顶部拖动条（绝对定位在 drawer 顶部） */}
      <div
        className="absolute top-0 left-0 right-0 flex h-6 items-center justify-center cursor-grab active:cursor-grabbing touch-none z-10"
        onMouseDown={(e) => handleDragStart(e.clientY)}
        onTouchStart={(e) => handleDragStart(e.touches[0].clientY)}
      >
        <div className="w-10 h-1 rounded-full bg-muted/50" />
      </div>

      {/* 对话内容区域（绝对定位，填充拖动条和输入区域之间的空间） */}
      <div
        className="absolute left-0 right-0 overflow-hidden transition-opacity duration-150 ease-out"
        style={contentStyle}
      >
        <div className="flex h-full flex-col">
          {/* 顶部栏 */}
          <div className="shrink-0 flex items-center justify-between px-4 py-2 border-b border-border">
            <div className="flex items-center gap-2">
              <ConnectionStatusIcon health={runtimeHealth} />
              <h2 className="text-sm font-semibold text-primary">AI Chat</h2>
            </div>
            <div className="flex items-center gap-1">
              {onClearHistory && (
                <button
                  type="button"
                  onClick={onClearHistory}
                  disabled={isBusy || hasPendingClarification}
                  aria-label="清除对话历史"
                  title="清除对话历史"
                  className="flex h-8 w-8 items-center justify-center rounded-lg text-muted transition hover:bg-hover hover:text-error disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  <Trash2 size={16} aria-hidden="true" />
                </button>
              )}
              <button
                type="button"
                onClick={() => setDrawerHeight(MIN_HEIGHT)}
                aria-label="收起对话面板"
                className="flex h-8 w-8 items-center justify-center rounded-lg text-muted transition hover:bg-hover hover:text-primary"
              >
                <X size={18} aria-hidden="true" />
              </button>
            </div>
          </div>

          {/* 消息列表 */}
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
        </div>
      </div>

      {/* 输入区域（绝对定位在 drawer 底部） */}
      <form
        onSubmit={handleSubmit}
        className="absolute bottom-0 left-0 right-0 px-4 py-3 border-t border-border bg-elevated"
        style={{ height: INPUT_AREA_HEIGHT }}
      >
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
            disabled={isBusy || hasPendingClarification || isUploading}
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
            disabled={isBusy || hasPendingClarification || isUploading}
            placeholder={hasPendingClarification ? '请先选择上方澄清选项' : showContent ? '做缓冲区分析，或先上传 GeoJSON' : '输入指令开始对话'}
            className="h-10 min-w-0 flex-1 rounded-lg border border-border px-3 text-sm text-primary outline-none transition placeholder:text-muted focus:border-accent focus:ring-2 focus:ring-accent/20 disabled:bg-hover"
          />
          <button
            type="submit"
            disabled={isBusy || hasPendingClarification || isUploading || draft.trim().length === 0}
            aria-label="发送"
            className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-accent text-white transition hover:bg-accent-secondary disabled:opacity-50"
          >
            <Send size={16} aria-hidden="true" />
          </button>
        </div>
      </form>
    </div>
  );
}
