/**
 * Health-probe result types for the AI WebGIS Agent backend.
 *
 * The legacy SSE-based NetworkAiWebgisRuntime adapter was removed when the
 * frontend moved to the LangGraph client (langgraph-client.ts). Only the
 * health-result shape remains in use (consumed by the chat UI + health probe).
 */
export interface AiWebgisRuntimeHealthSuccess {
  ok: true;
  status: 'ok';
  modelConfigured: boolean;
  model: string;
  checkedAt: Date;
}

export interface AiWebgisRuntimeHealthUnavailable {
  ok: false;
  message: string;
  checkedAt: Date;
}

export type AiWebgisRuntimeHealthResult =
  | AiWebgisRuntimeHealthSuccess
  | AiWebgisRuntimeHealthUnavailable;
