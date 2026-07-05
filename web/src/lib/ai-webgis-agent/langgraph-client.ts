/**
 * LangGraph client wrapper for AI WebGIS Agent.
 *
 * Uses local FastAPI backend via Next.js proxy instead of SDK.
 * Handles SSE streaming for run execution and interrupt/resume.
 */

import { useMapStore } from './store';

/**
 * A single entry in the unified conversation timeline (backend source of truth).
 * Rendered identically by live streaming and history reload.
 */
export type TimelineEntry =
  | { id: string; kind: 'user'; content: string; timestamp?: string }
  | { id: string; kind: 'assistant_text'; content: string; timestamp?: string }
  | {
      id: string;
      kind: 'tool';
      tool_type: string;
      status: string;
      detail: string;
      timestamp?: string;
      guardrail?: {
        kind?: string;
        code?: string;
        message?: string;
        [key: string]: unknown;
      };
    }
  | {
      id: string;
      kind: 'interaction_card';
      prompt_id: string;
      decision_kind: string;
      title?: string | null;
      question: string;
      options: Array<{ id: string; label: string; description?: string | null; value?: unknown }>;
      status?: string;
      selected_option_id?: string;
      detail?: string;
      timestamp?: string;
    }
  | { id: string; kind: 'map_action'; action: unknown; timestamp?: string };

export class LangGraphClient {
  private threadId: string | null = null;

  /**
   * Create a new thread for conversation.
   * @returns The thread ID.
   */
  async createThread(): Promise<string> {
    const response = await fetch('/api/langgraph', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
    });

    if (!response.ok) {
      throw new Error(`Failed to create thread: ${response.statusText}`);
    }

    const data = await response.json() as { thread_id: string };
    this.threadId = data.thread_id;
    return this.threadId;
  }

  /**
   * Get the current thread ID.
   */
  getThreadId(): string | null {
    return this.threadId;
  }

  /**
   * Set the thread ID (e.g., to resume an existing conversation).
   */
  setThreadId(threadId: string): void {
    this.threadId = threadId;
  }

  /**
   * Load thread timeline from local API.
   *
   * Returns the unified `timeline` array — the single source of truth the live
   * UI also renders from — so a reloaded conversation reproduces user bubbles,
   * tool cards, and map actions identically (not just assistant text).
   */
  async loadHistory(threadId: string): Promise<TimelineEntry[]> {
    const response = await fetch(`/api/langgraph/${threadId}/history`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ limit: 100 }),
    });

    if (!response.ok) {
      throw new Error(`Failed to load history: ${response.statusText}`);
    }

    const history = await response.json() as Array<{ values?: { timeline?: TimelineEntry[] } }>;

    // History items are ordered newest-first; the first with a populated
    // timeline holds the full accumulated conversation (add_timeline reducer).
    for (const item of history) {
      const timeline = item.values?.timeline;
      if (timeline && timeline.length > 0) {
        return timeline;
      }
    }

    return [];
  }

  /**
   * POST to the streaming run endpoint, retrying on transient 5xx responses.
   *
   * The Next.js webpack dev server intermittently 500s route-handler streaming
   * requests with "Manifest file is empty" — a dev-only manifest race
   * (vercel/next.js#88316; absent under Turbopack, but we're pinned to --webpack
   * for the Cesium config). It surfaces before streaming starts, so a short
   * backoff + retry on the initial fetch reliably recovers.
   */
  private async postStream(label: string, body: unknown, retries = 3): Promise<Response> {
    const threadId = this.threadId as string;
    let lastStatus = '';
    for (let attempt = 0; attempt <= retries; attempt++) {
      const response = await fetch(`/api/langgraph/${threadId}/runs/stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (response.ok) return response;
      lastStatus = response.statusText || String(response.status);
      // Only retry transient server errors; client errors won't self-heal.
      if (response.status < 500 || attempt === retries) break;
      await new Promise((resolve) => setTimeout(resolve, 300 * (attempt + 1)));
    }
    throw new Error(`${label}: ${lastStatus}`);
  }

  /**
   * Stream a run via SSE. Auto-resumes request_state interrupts with zustand state.
   *
   * @param input The user message input.
   * @yields Stream events from the local API.
   */
  async *streamRun(input: { message: string; messageId?: string }): AsyncIterable<{ type: string; data: unknown }> {
    // Ensure thread exists
    if (!this.threadId) {
      await this.createThread();
    }

    // Send currently-loaded layers with the first message so the InteractionAgent
    // can resolve deictic refs ("这些咖啡店") without a request_state round-trip.
    const loadedLayers = useMapStore.getState().getState().layers;
    const response = await this.postStream('Failed to stream run', {
      input: {
        message: input.message,
        loaded_datasets: loadedLayers.map((l) => ({
          id: l.id,
          name: l.name,
          type: l.resultKind,
          datasetId: l.datasetId,
          visible: l.visible,
        })),
      },
      message_id: input.messageId,
    });

    const chunks = this.parseSSEStream(response);
    let lastInterrupt: Array<Record<string, unknown>> | null = null;

    for await (const chunk of chunks) {
      if (chunk.type === 'interrupt') {
        lastInterrupt = chunk.data as Array<Record<string, unknown>>;
      }
      yield chunk;
    }

    // Auto-resume for request_state interrupts (Executor needs frontend map state)
    if (lastInterrupt && lastInterrupt.length > 0) {
      const interruptData = lastInterrupt[0];

      if (interruptData?.kind === 'request_state') {
        const mapState = useMapStore.getState().getState();
        yield* this.streamResume(mapState);
      }
    }
  }

  /**
   * Resume from an interrupt by sending the resume value to the backend.
   *
   * @param resumeValue The value to resume with (string for Planner, state dict for Executor).
   * @yields Stream events from the resumed graph execution.
   */
  async *streamResume(resumeValue: unknown, messageId?: string): AsyncIterable<{ type: string; data: unknown }> {
    if (!this.threadId) return;

    const response = await this.postStream('Failed to resume run', {
      input: {},
      command: { resume: resumeValue },
      message_id: messageId,
    });

    let lastInterrupt: Array<Record<string, unknown>> | null = null;

    const chunks = this.parseSSEStream(response);
    for await (const chunk of chunks) {
      if (chunk.type === 'interrupt') {
        lastInterrupt = chunk.data as Array<Record<string, unknown>>;
      }
      yield chunk;
    }

    // Handle nested request_state interrupts after resume
    if (lastInterrupt && lastInterrupt.length > 0) {
      const interruptData = lastInterrupt[0];

      if (interruptData?.kind === 'request_state') {
        const mapState = useMapStore.getState().getState();
        yield* this.streamResume(mapState);
      }
    }
  }

  async *streamDecision(input: {
    cardId: string;
    promptId: string;
    decisionKind: string;
    optionId: string;
    value?: unknown;
  }): AsyncIterable<{ type: string; data: unknown }> {
    if (!this.threadId) return;

    const response = await this.postStream('Failed to submit decision', {
      input: {
        decision: {
          card_id: input.cardId,
          prompt_id: input.promptId,
          decision_kind: input.decisionKind,
          option_id: input.optionId,
          value: input.value,
        },
      },
    });

    const chunks = this.parseSSEStream(response);
    for await (const chunk of chunks) {
      yield chunk;
    }
  }

  /**
   * Parse an SSE stream response into typed chunks.
   */
  private async *parseSSEStream(response: Response): AsyncIterable<{ type: string; data: unknown }> {
    const reader = response.body?.getReader();
    if (!reader) return;

    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });

      // Parse SSE format: "event: xxx\ndata: xxx\n\n"
      const events = buffer.split('\n\n');
      buffer = events.pop() || '';

      for (const event of events) {
        if (!event.trim()) continue;

        const eventMatch = event.match(/^event: (\w+)\ndata: (.+)$/);
        if (eventMatch) {
          const eventType = eventMatch[1];
          const eventData = eventMatch[2];

          try {
            yield {
              type: eventType,
              data: JSON.parse(eventData),
            };
          } catch {
            yield {
              type: eventType,
              data: eventData,
            };
          }
        }
      }
    }
  }
}

/**
 * Create a LangGraph client with default configuration.
 */
export function createLangGraphClient(): LangGraphClient {
  return new LangGraphClient();
}
