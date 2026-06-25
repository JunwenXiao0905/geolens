
import { useCallback, useEffect, useRef, useState } from 'react';
import * as Cesium from 'cesium';
import { ChatPanel } from '@/components/ai-webgis-agent/ChatPanel';
import { ChatDrawer } from '@/components/ai-webgis-agent/ChatDrawer';
import { LocalOnlyNotice } from '@/components/ai-webgis-agent/LocalOnlyNotice';
import { CesiumMapPanel } from '@/components/ai-webgis-agent/CesiumMapPanel';
import { LayerPanel } from '@/components/ai-webgis-agent/LayerPanel';
import { useAiWebgisSession } from '@/hooks/useAiWebgisSession';
import type {
  AiWebgisChatMessage,
  AiWebgisInteractionDecision,
  AiWebgisLayerState,
  AiWebgisUploadedDataset,
  MapAction,
} from '@/lib/ai-webgis-agent/actions';
import { CesiumActionExecutor } from '@/lib/ai-webgis-agent/cesium-executor';
import { applyManagedLayerRemoval } from '@/lib/ai-webgis-agent/managed-layers';
import {
  createLangGraphClient,
  type LangGraphClient,
  type TimelineEntry,
} from '@/lib/ai-webgis-agent/langgraph-client';
import { useMapStore } from '@/lib/ai-webgis-agent/store';
import { mergeTimeline, timelineToMessages } from '@/lib/ai-webgis-agent/timeline';
import type { AiWebgisRuntimeHealthResult } from '@/lib/ai-webgis-agent/runtime';

function createId() {
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

// ============================================================================
// Unified timeline → chat messages
//
// The backend `timeline` is the single source of truth (user/assistant_text/
// tool/map_action entries, ordered, id'd). Live streaming and history reload
// both feed entries into the SAME client list, so they render identically.
// Local-only actions (uploads, layer toggles, interrupt prompts, errors) are
// appended as extra entries with client-generated ids — one render path for
// everything.
// ============================================================================

/**
 * AI WebGIS Agent 演示组件
 *
 * 响应式布局设计：
 * - PC端（lg）：地图占主空间（flex 1），对话侧边栏固定宽度（420px，可折叠）
 * - 移动端：地图全屏，对话为底部抽屉（向上滑出）
 *
 * 视觉风格：遵循 X-Dimension Cartographic Theme（测绘风格）
 */
export function AiWebgisAgentDemo() {
  // Session management for conversation history
  const { sessionId, isNew, clearSession } = useAiWebgisSession();
  // Single shared active viewer instance tracking
  const activeViewerInstanceIdRef = useRef('');
  const executorRef = useRef<CesiumActionExecutor | null>(null);
  const langgraphClientRef = useRef<LangGraphClient>(createLangGraphClient());
  const isBusyRef = useRef(false);
  const welcomeInitializedRef = useRef(false);

  // Unified timeline: the one list the chat renders from. timelineRef mirrors
  // state so async map replay (after viewer-ready) can read the latest entries.
  const timelineRef = useRef<TimelineEntry[]>([]);
  const executedActionIdsRef = useRef<Set<string>>(new Set());

  const [messages, setMessages] = useState<AiWebgisChatMessage[]>([]);
  const [layers, setLayers] = useState<AiWebgisLayerState[]>([]);
  const [isBusy, setIsBusy] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [health, setHealth] = useState<AiWebgisRuntimeHealthResult | null>(null);
  const [healthChecking, setHealthChecking] = useState(false);
  const [chatCollapsed, setChatCollapsed] = useState(false);
  const [pendingInterrupt, setPendingInterrupt] = useState<{ stage: string; message: string } | null>(null);
  // Screen width detection: avoid PC/mobile both rendering CesiumMapPanel
  const [isDesktop, setIsDesktop] = useState<boolean | null>(null);

  /**
   * Replay any not-yet-executed map_action entries onto the Cesium map.
   * Called after each ingest and when the viewer becomes ready (reload case:
   * timeline loads before the executor exists). Stops early if the executor
   * isn't ready yet, leaving entries to be replayed on viewer-ready.
   */
  const replayMapActions = useCallback(async () => {
    const executor = executorRef.current;
    if (!executor) return;
    for (const entry of timelineRef.current) {
      if (entry.kind !== 'map_action') continue;
      if (executedActionIdsRef.current.has(entry.id)) continue;
      try {
        const result = await executor.execute(entry.action as MapAction);
        if (result.ok) {
          executedActionIdsRef.current.add(entry.id);
          const nextLayers = executor.getLayerStates();
          setLayers(nextLayers);
          useMapStore.getState().updateLayers(nextLayers);
        } else {
          console.error('[timeline] map action replay failed:', result.message, result.errors);
        }
      } catch (error) {
        console.error('[timeline] map action replay failed:', error);
      }
    }
  }, []);

  /** Merge entries into the timeline, re-render messages, replay map actions. */
  const ingestTimeline = useCallback((incoming: TimelineEntry[]) => {
    if (!incoming || incoming.length === 0) return;
    const merged = mergeTimeline(timelineRef.current, incoming);
    timelineRef.current = merged;
    setMessages(timelineToMessages(merged));
    void replayMapActions();
  }, [replayMapActions]);

  /** Append a local-only error entry (not part of the backend timeline). */
  const ingestError = useCallback((detail: string) => {
    ingestTimeline([{
      id: `err-${createId()}`,
      kind: 'tool',
      tool_type: 'system',
      status: 'error',
      detail,
      timestamp: new Date().toISOString(),
    }]);
  }, [ingestTimeline]);

  const updateInteractionCard = useCallback((
    cardId: string,
    patch: Partial<Extract<TimelineEntry, { kind: 'interaction_card' }>>,
  ) => {
    const current = timelineRef.current.find((entry) => entry.id === cardId);
    if (!current || current.kind !== 'interaction_card') return;
    const nextEntry = { ...current, ...patch };
    const merged = mergeTimeline(timelineRef.current, [nextEntry]);
    timelineRef.current = merged;
    setMessages(timelineToMessages(merged));
  }, []);

  /**
   * 检测屏幕宽度，确保只有一个 CesiumMapPanel 挂载。
   * lg breakpoint = 1024px (Tailwind default)
   */
  useEffect(() => {
    const mediaQuery = window.matchMedia('(min-width: 1024px)');
    setIsDesktop(mediaQuery.matches);
    const handler = (event: MediaQueryListEvent) => setIsDesktop(event.matches);
    mediaQuery.addEventListener('change', handler);
    return () => mediaQuery.removeEventListener('change', handler);
  }, []);

  /** Probe backend reachability via the dedicated health route. */
  const checkHealth = useCallback(async () => {
    setHealthChecking(true);
    try {
      const res = await fetch('/api/ai-webgis-health', { cache: 'no-store' });
      if (!res.ok) {
        setHealth({ ok: false, message: '后端不可用', checkedAt: new Date() });
        return;
      }
      const data = (await res.json()) as {
        ok: boolean;
        model_configured?: boolean;
        model?: string | null;
      };
      setHealth({
        ok: true,
        status: 'ok',
        modelConfigured: !!data.model_configured,
        model: data.model ?? 'unknown',
        checkedAt: new Date(),
      });
    } catch (error) {
      setHealth({
        ok: false,
        message: error instanceof Error ? error.message : String(error),
        checkedAt: new Date(),
      });
    } finally {
      setHealthChecking(false);
    }
  }, []);

  /** Check backend health status on mount. */
  useEffect(() => {
    void checkHealth();
  }, [checkHealth]);

  // --------------------------------------------------------------------------
  // Stream handlers
  // --------------------------------------------------------------------------

  const handleInterruptChunk = useCallback((interrupts: Array<{
    stage?: string;
    question?: string;
    message?: string;
    kind?: string;
    interrupt_id?: string;
    interaction_card?: Extract<TimelineEntry, { kind: 'interaction_card' }>;
  }>) => {
    if (interrupts.length === 0) return;
    const data = interrupts[0];
    // request_state (Executor asking for map state) is auto-resumed by the
    // client and never surfaced to the user.
    if (data.kind === 'request_state') return;

    if (data.interaction_card) {
      const card = data.interaction_card;
      ingestTimeline([
        ...(data.message ? [{
          id: `interrupt-msg-${data.stage || 'x'}-${data.interrupt_id || createId()}`,
          kind: 'assistant_text' as const,
          content: data.message,
          timestamp: new Date().toISOString(),
        }] : []),
        {
          ...card,
          id: card.id || `interrupt-card-${data.stage || card.prompt_id}`,
          status: card.status ?? 'pending',
          timestamp: card.timestamp ?? new Date().toISOString(),
        },
      ]);
      setPendingInterrupt(null);
      return;
    }

    const chatText = data.message;
    const bannerText = data.question || data.message;
    if (chatText) {
      // Client-only bubble (interrupts aren't persisted in the backend
      // timeline). Stable id per stage so a re-fired interrupt replaces it.
      ingestTimeline([{
        id: `interrupt-${data.stage || 'x'}-${data.interrupt_id || createId()}`,
        kind: 'assistant_text',
        content: chatText,
        timestamp: new Date().toISOString(),
      }]);
    }
    setPendingInterrupt({ stage: data.stage || '', message: bannerText || '' });
  }, [ingestTimeline]);

  const consumeStream = useCallback(async (
    stream: AsyncIterable<{ type: string; data: unknown }>,
  ): Promise<boolean> => {
    let ok = true;
    for await (const chunk of stream) {
      if (chunk.type === 'values') {
        const values = chunk.data as { timeline?: TimelineEntry[] };
        if (Array.isArray(values.timeline)) ingestTimeline(values.timeline);
      } else if (chunk.type === 'interrupt') {
        handleInterruptChunk(chunk.data as Array<Record<string, string>>);
      } else if (chunk.type === 'error') {
        ok = false;
        const errorData = chunk.data as { error?: string; message?: string };
        ingestError(errorData?.error ?? errorData?.message ?? 'Unknown error');
      }
    }
    return ok;
  }, [ingestTimeline, handleInterruptChunk, ingestError]);

  const runLangGraph = useCallback(async (message: string, messageId?: string) => {
    if (isBusyRef.current) return;
    isBusyRef.current = true;
    setIsBusy(true);
    try {
      await consumeStream(langgraphClientRef.current.streamRun({ message, messageId }));
    } catch (error) {
      ingestError(error instanceof Error ? error.message : String(error));
    } finally {
      isBusyRef.current = false;
      setIsBusy(false);
    }
  }, [consumeStream, ingestError]);

  // --------------------------------------------------------------------------
  // Session bootstrap: welcome (new) or history reload (existing)
  // --------------------------------------------------------------------------

  useEffect(() => {
    if (typeof window === 'undefined' || !sessionId) return;
    if (welcomeInitializedRef.current) return;
    if (!health?.ok) return;
    if (isNew && messages.length === 0 && !isBusyRef.current) {
      welcomeInitializedRef.current = true;
      langgraphClientRef.current.setThreadId(sessionId);
      void runLangGraph('__welcome__');
    }
  }, [sessionId, isNew, messages.length, runLangGraph, health]);

  useEffect(() => {
    if (typeof window === 'undefined' || !sessionId) return;
    if (welcomeInitializedRef.current) return;
    if (isNew) return;
    if (!health?.ok) return;

    const loadHistory = async () => {
      try {
        const client = langgraphClientRef.current;
        client.setThreadId(sessionId);
        const timeline = await client.loadHistory(sessionId);
        if (timeline.length > 0) {
          welcomeInitializedRef.current = true;
          ingestTimeline(timeline);
        }
      } catch (error) {
        console.error('[DEBUG] Failed to load history:', error);
      }
    };
    void loadHistory();
  }, [sessionId, isNew, ingestTimeline, health]);

  // --------------------------------------------------------------------------
  // Map / Cesium
  // --------------------------------------------------------------------------

  const handleViewerReady = useCallback((viewer: Cesium.Viewer, instanceId: string) => {
    if (activeViewerInstanceIdRef.current !== instanceId) return;
    if (viewer.isDestroyed()) return;
    const executor = new CesiumActionExecutor(viewer);
    executorRef.current = executor;
    useMapStore.getState().setViewer(viewer);
    useMapStore.getState().setExecutor(executor);
    (window as any).cesiumViewer = viewer;
    // Reload case: the timeline (with map actions) loaded before the executor
    // existed — replay now so markers/layers reappear.
    void replayMapActions();
  }, [replayMapActions]);

  /** Run a map action directly (local actions: upload, layer ops). */
  const runMapAction = useCallback(async (action: MapAction) => {
    const executor = executorRef.current;
    if (!executor) {
      return { ok: false, message: 'Cesium executor 尚未初始化。', errors: [] as string[] };
    }
    const result = await executor.execute(action);
    if (result.ok) {
      const nextLayers = executor.getLayerStates();
      setLayers(nextLayers);
      useMapStore.getState().updateLayers(nextLayers);
    }
    return result;
  }, []);

  // --------------------------------------------------------------------------
  // User input
  // --------------------------------------------------------------------------

  const handleSubmitMessage = useCallback((content: string) => {
    const trimmed = content.trim();
    if (!trimmed || isBusyRef.current) return;
    const messageId = `user-${createId()}`;
    // Optimistic user bubble; the backend echoes the same id → merge replaces it.
    ingestTimeline([{ id: messageId, kind: 'user', content: trimmed, timestamp: new Date().toISOString() }]);
    void runLangGraph(trimmed, messageId);
  }, [ingestTimeline, runLangGraph]);

  /** Resume from a user-facing interrupt (clarification, plan confirmation). */
  const handleResumeInterrupt = useCallback(async (response: string) => {
    if (!pendingInterrupt || isBusyRef.current) return;
    setPendingInterrupt(null);

    const messageId = `user-${createId()}`;
    ingestTimeline([{ id: messageId, kind: 'user', content: response, timestamp: new Date().toISOString() }]);

    isBusyRef.current = true;
    setIsBusy(true);
    try {
      await consumeStream(langgraphClientRef.current.streamResume(response, messageId));
    } catch (error) {
      ingestError(error instanceof Error ? error.message : String(error));
    } finally {
      isBusyRef.current = false;
      setIsBusy(false);
    }
  }, [pendingInterrupt, ingestTimeline, consumeStream, ingestError]);

  const handleSubmitInteractionDecision = useCallback(async (decision: AiWebgisInteractionDecision) => {
    if (isBusyRef.current) return;

    updateInteractionCard(decision.cardId, {
      status: 'submitting',
      selected_option_id: decision.optionId,
      detail: '正在提交选择...',
    });

    isBusyRef.current = true;
    setIsBusy(true);
    try {
      const ok = await consumeStream(langgraphClientRef.current.streamDecision({
        cardId: decision.cardId,
        promptId: decision.promptId,
        decisionKind: decision.decisionKind,
        optionId: decision.optionId,
        value: decision.value,
      }));
      if (!ok) {
        updateInteractionCard(decision.cardId, {
          status: 'error',
          selected_option_id: decision.optionId,
          detail: '提交选择失败。',
        });
        return;
      }
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      updateInteractionCard(decision.cardId, {
        status: 'error',
        selected_option_id: decision.optionId,
        detail,
      });
      ingestError(detail);
    } finally {
      isBusyRef.current = false;
      setIsBusy(false);
    }
  }, [consumeStream, ingestError, updateInteractionCard]);

  // --------------------------------------------------------------------------
  // File upload
  // --------------------------------------------------------------------------

  const buildUploadLoadAction = useCallback((dataset: AiWebgisUploadedDataset): MapAction => ({
    type: 'load_geojson_layer',
    layerId: dataset.layerId,
    layerName: dataset.name,
    source: {
      kind: 'url',
      url: dataset.sourceUrl,
      metadata: { datasetId: dataset.datasetId, resultKind: 'uploaded_dataset' },
    },
    style: dataset.style,
    bounds: dataset.bounds,
  }), []);

  const buildUploadFitAction = useCallback((dataset: AiWebgisUploadedDataset): MapAction => ({
    type: 'fit_bounds',
    bounds: dataset.bounds,
    padding: 24,
  }), []);

  const handleUploadFile = useCallback(async (file: File) => {
    if (isUploading || isBusyRef.current) return;
    setIsUploading(true);
    ingestTimeline([{
      id: `local-${createId()}`,
      kind: 'assistant_text',
      content: `我来上传并加载 ${file.name}。`,
      timestamp: new Date().toISOString(),
    }]);

    try {
      const formData = new FormData();
      formData.set('file', file);
      const response = await fetch('/api/runtime/uploads', { method: 'POST', body: formData });
      if (!response.ok) throw new Error(`上传失败：HTTP ${response.status}`);

      const payload = await response.json() as {
        uploaded_dataset?: {
          upload_id?: string; dataset_id?: string; layer_id?: string;
          name?: string; source_url?: string; bounds?: unknown; style?: unknown;
        };
      };
      const dataset = payload.uploaded_dataset;
      if (!dataset) throw new Error('上传响应缺少 uploaded_dataset');

      const uploadedDataset: AiWebgisUploadedDataset = {
        uploadId: dataset.upload_id ?? '',
        datasetId: dataset.dataset_id ?? '',
        layerId: dataset.layer_id ?? '',
        name: dataset.name ?? '',
        description: '',
        geometryType: 'mixed',
        sourceUrl: dataset.source_url ?? '',
        bounds: dataset.bounds as AiWebgisUploadedDataset['bounds'],
        featureCount: 0,
        originalFilename: file.name,
        style: dataset.style as AiWebgisUploadedDataset['style'],
      };

      await runMapAction(buildUploadLoadAction(uploadedDataset));
      await runMapAction(buildUploadFitAction(uploadedDataset));
      ingestTimeline([{
        id: `local-${createId()}`,
        kind: 'assistant_text',
        content: `${uploadedDataset.name} 已作为上传数据加载到地图。`,
        timestamp: new Date().toISOString(),
      }]);
    } catch (error) {
      ingestError(error instanceof Error ? error.message : String(error));
    } finally {
      setIsUploading(false);
    }
  }, [buildUploadFitAction, buildUploadLoadAction, ingestError, ingestTimeline, isUploading, runMapAction]);

  // --------------------------------------------------------------------------
  // Layer panel
  // --------------------------------------------------------------------------

  const handleToggleLayer = useCallback(async (layerId: string, visible: boolean) => {
    const result = await runMapAction({ type: 'set_layer_visibility', layerId, visible });
    ingestTimeline([{
      id: `local-${createId()}`,
      kind: 'tool',
      tool_type: 'system',
      status: result.ok ? 'success' : 'error',
      detail: result.ok ? `已${visible ? '显示' : '隐藏'}图层。` : (result.message || '操作失败'),
      timestamp: new Date().toISOString(),
    }]);
  }, [ingestTimeline, runMapAction]);

  const handleRemoveLayer = useCallback(async (layerId: string) => {
    const layer = layers.find((current) => current.id === layerId);
    const executor = executorRef.current;
    if (!executor) {
      ingestError('Cesium executor 尚未初始化，地图状态未改变。');
      return;
    }
    const result = await executor.removeLayer(layerId);
    if (result.ok) {
      setLayers((current) => {
        const nextLayers = applyManagedLayerRemoval(current, result);
        useMapStore.getState().updateLayers(nextLayers);
        return nextLayers;
      });
      ingestTimeline([{
        id: `local-${createId()}`,
        kind: 'tool',
        tool_type: 'system',
        status: 'success',
        detail: `${result.message}。源 GeoJSON 文件未删除。`,
        timestamp: new Date().toISOString(),
      }]);
      return;
    }
    ingestTimeline([{
      id: `local-${createId()}`,
      kind: 'tool',
      tool_type: 'system',
      status: 'error',
      detail: `${result.message} ${result.errors.join('; ')}。地图状态未改变。`,
      timestamp: new Date().toISOString(),
    }]);
  }, [ingestError, ingestTimeline, layers]);

  // --------------------------------------------------------------------------
  // Clear history → new session
  // --------------------------------------------------------------------------

  const handleClearHistory = useCallback(async () => {
    if (isBusyRef.current) return;
    const oldThreadId = langgraphClientRef.current.getThreadId();
    if (oldThreadId) {
      try {
        await fetch(`/api/langgraph/${oldThreadId}`, { method: 'DELETE' });
      } catch (error) {
        console.error('[DEBUG] Failed to delete old thread:', error);
      }
    }

    await executorRef.current?.clearManagedLayers();
    clearSession();
    timelineRef.current = [];
    executedActionIdsRef.current = new Set();
    setMessages([]);
    setLayers([]);
    useMapStore.getState().updateLayers([]);
    setPendingInterrupt(null);

    const stored = localStorage.getItem('ai-webgis-session');
    const newThreadId = stored ? (JSON.parse(stored) as { sessionId: string }).sessionId : null;
    const newClient = createLangGraphClient();
    if (newThreadId) newClient.setThreadId(newThreadId);
    langgraphClientRef.current = newClient;

    welcomeInitializedRef.current = true;
    void runLangGraph('__welcome__');
  }, [clearSession, runLangGraph]);

  // Common chat props
  const chatProps = {
    messages,
    onSubmitMessage: handleSubmitMessage,
    onSubmitInteractionDecision: handleSubmitInteractionDecision,
    onSubmitClarification: () => {
      console.warn('onSubmitClarification is deprecated');
    },
    onUploadFile: handleUploadFile,
    onClearHistory: handleClearHistory,
    isBusy,
    isUploading,
    hasPendingClarification: false,
    runtimeHealth: health,
    pendingInterrupt,
    onResumeInterrupt: handleResumeInterrupt,
  };

  if (isDesktop === null) {
    return (
      <main className="h-screen w-screen overflow-hidden bg-base flex items-center justify-center">
        <div className="text-muted text-sm">加载中...</div>
      </main>
    );
  }

  // 后端不可达（线上未部署 / 本地未启动）：显示友好降级屏，不挂载 Cesium。
  if (!health) {
    return (
      <main className="h-screen w-screen overflow-hidden bg-base flex items-center justify-center">
        <div className="text-muted text-sm">正在检测 AI 服务…</div>
      </main>
    );
  }

  if (!health.ok) {
    return <LocalOnlyNotice onRetry={() => void checkHealth()} isRetrying={healthChecking} />;
  }

  return (
    <main className="h-screen w-screen overflow-hidden bg-base">
      {isDesktop ? (
        <div className="flex h-full">
          <div className="relative flex-1 min-w-0">
            <CesiumMapPanel onViewerReady={handleViewerReady} activeInstanceIdRef={activeViewerInstanceIdRef} />
            <LayerPanel layers={layers} onToggleLayer={handleToggleLayer} onRemoveLayer={handleRemoveLayer} />
          </div>
          <div className={`${chatCollapsed ? 'w-12' : 'w-[420px]'} h-full transition-all duration-300`}>
            <ChatPanel
              {...chatProps}
              collapsible
              collapsed={chatCollapsed}
              onCollapsedChange={setChatCollapsed}
            />
          </div>
        </div>
      ) : (
        <div className="h-full">
          <div className="relative h-full">
            <CesiumMapPanel onViewerReady={handleViewerReady} activeInstanceIdRef={activeViewerInstanceIdRef} />
            <LayerPanel layers={layers} onToggleLayer={handleToggleLayer} onRemoveLayer={handleRemoveLayer} compact />
          </div>
          <ChatDrawer {...chatProps} />
        </div>
      )}
    </main>
  );
}
