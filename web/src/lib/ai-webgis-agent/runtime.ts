/**
 * @deprecated Use LangGraph client instead.
 *
 * This module contains legacy SSE-based runtime adapter.
 * The new architecture uses LangGraph Platform with interrupt/resume mechanism.
 * See langgraph-client.ts for the new implementation.
 *
 * Type definitions are preserved for reference and potential migration use.
 */

import type { AiWebgisToolStatus, AiWebgisToolType, AiWebgisUploadedDataset, MapAction } from './actions';

// ============================================================================
// Type Definitions (Preserved for reference)
// ============================================================================

export interface AiWebgisRuntimeInput {
  message: string;
  uploadedDatasetIds?: string[];
  sessionId?: string;
}

export interface AiWebgisClarificationAnswerInput {
  runId: string;
  clarificationId: string;
  optionId: string;
  after: number;
}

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

export type AiWebgisRuntimeHealthResult = AiWebgisRuntimeHealthSuccess | AiWebgisRuntimeHealthUnavailable;

export interface AiWebgisRuntimeMessageEvent {
  type: 'message';
  content: string;
}

export interface AiWebgisRuntimeTextChunkEvent {
  type: 'text_chunk';
  content: string;
  messageId: string;
}

export interface AiWebgisRuntimeRunStartedEvent {
  type: 'run_started';
  runId: string;
}

export interface AiWebgisRuntimeToolStartEvent {
  type: 'tool_start';
  toolCallId: string;
  toolType: AiWebgisToolType;
  detail: string;
}

export interface AiWebgisRuntimeToolResultEvent {
  type: 'tool_result';
  toolCallId: string;
  status: Extract<AiWebgisToolStatus, 'success' | 'error'>;
  detail: string;
}

export interface AiWebgisRuntimeMapActionEvent {
  type: 'map_action';
  toolCallId: string;
  action: MapAction;
}

export interface AiWebgisRuntimeDoneEvent {
  type: 'done';
}

export interface AiWebgisRuntimeErrorEvent {
  type: 'error';
  message: string;
  toolCallId?: string;
}

export interface AiWebgisRuntimeClarifyOption {
  id: string;
  label: string;
  description?: string | null;
}

export interface AiWebgisRuntimeClarifyEvent {
  type: 'clarify';
  clarificationId: string;
  question: string;
  options: AiWebgisRuntimeClarifyOption[];
}

export type AiWebgisRuntimeEvent =
  | AiWebgisRuntimeRunStartedEvent
  | AiWebgisRuntimeMessageEvent
  | AiWebgisRuntimeTextChunkEvent
  | AiWebgisRuntimeToolStartEvent
  | AiWebgisRuntimeToolResultEvent
  | AiWebgisRuntimeMapActionEvent
  | AiWebgisRuntimeDoneEvent
  | AiWebgisRuntimeErrorEvent
  | AiWebgisRuntimeClarifyEvent;

export interface AiWebgisRuntimeAdapter {
  run(input: AiWebgisRuntimeInput): AsyncIterable<AiWebgisRuntimeEvent>;
  answerClarification(input: AiWebgisClarificationAnswerInput): AsyncIterable<AiWebgisRuntimeEvent>;
  checkHealth(): Promise<AiWebgisRuntimeHealthResult>;
  uploadDataset(file: File): Promise<AiWebgisUploadedDataset>;
}

// ============================================================================
// DEPRECATED: Legacy SSE implementation removed
// ============================================================================
//
// The NetworkAiWebgisRuntime class and SSE parsing functions have been removed.
// Use LangGraph client (lib/ai-webgis-agent/langgraph-client.ts) instead.
//
// Migration guide:
// - createAiWebgisRuntime() → createLangGraphClient()
// - runtime.run() → langgraphClient.streamRun()
// - runtime.checkHealth() → Use LangGraph Platform health endpoint
// - runtime.uploadDataset() → Keep using this or migrate to new upload API
// ============================================================================