/**
 * UI / state types for the AI WebGIS Agent chat surface.
 *
 * The MapAction wire contract (action variants, validation) now lives in `./schemas`
 * (Zod-derived). It is re-exported below so existing `from './actions'` imports keep
 * resolving. This file only owns UI/state types that are NOT part of the backend
 * contract (layer state, chat messages, assistant parts, events).
 */
import type {
  AiWebgisLayerResultKind,
  GeoJsonLayerStyle,
  MapActionType,
  MapBounds,
} from './schemas';

// Re-export the contract so consumers importing from './actions' are unaffected.
export type {
  ActionValidationFailure,
  ActionValidationResult,
  ActionValidationSuccess,
  AddPolygonAction,
  AiWebgisLayerResultKind,
  FitBoundsAction,
  FlyToAction,
  GeoJsonLayerStyle,
  LoadGeoJsonLayerAction,
  MapAction,
  MapActionType,
  MapBounds,
  MarkLocationAction,
  MeasureDistanceAction,
  POIItem,
  POISearchResultAction,
  RemoveLayerAction,
  RequestLocationAction,
  RouteLayerAction,
  SetLayerVisibilityAction,
  ShowAnalysisSummaryAction,
} from './schemas';

// ===================== UI / state types (not part of the wire contract) =====================

export interface AiWebgisLayerState {
  id: string;
  name: string;
  visible: boolean;
  source: string;
  resultKind: AiWebgisLayerResultKind;
  removable: boolean;
  datasetId?: string;
  imageryId?: string;
  sourceModel?: string;
  targetClass?: string;
  sourceViewport?: MapBounds;
  sourceRoi?: {
    bounds?: MapBounds;
    width?: number;
    height?: number;
    pixelCount?: number;
    areaSqKm?: number;
  };
  supportedTasks?: string[];
}

export interface AiWebgisUploadedDataset {
  uploadId: string;
  datasetId: string;
  layerId: string;
  name: string;
  description: string;
  geometryType: 'point' | 'line' | 'polygon' | 'mixed';
  sourceUrl: string;
  bounds: MapBounds;
  featureCount: number;
  originalFilename: string;
  style: GeoJsonLayerStyle;
}

export interface AiWebgisEvent {
  id: string;
  type: MapActionType | 'system' | 'guardrail';
  status: 'pending' | 'success' | 'error';
  message: string;
  timestamp: string;
}

export type AiWebgisToolStatus = AiWebgisEvent['status'];
export type AiWebgisToolType = AiWebgisEvent['type'];

export interface AiWebgisAssistantTextPart {
  id: string;
  kind: 'text';
  content: string;
}

export interface AiWebgisAssistantToolPart {
  id: string;
  kind: 'tool';
  toolType: AiWebgisToolType;
  status: AiWebgisToolStatus;
  detail: string;
  timestamp: string;
}

export interface AiWebgisAssistantClarifyOption {
  id: string;
  label: string;
  description?: string | null;
  value?: unknown;
}

export interface AiWebgisAssistantClarifyPart {
  id: string;
  kind: 'clarify';
  clarificationId: string;
  question: string;
  options: AiWebgisAssistantClarifyOption[];
  status: 'pending' | 'submitting' | 'resolved' | 'error';
  selectedOptionId?: string;
  detail?: string;
}

export interface AiWebgisAssistantInteractionPart {
  id: string;
  kind: 'interaction';
  promptId: string;
  decisionKind: string;
  title?: string | null;
  question: string;
  options: AiWebgisAssistantClarifyOption[];
  status: 'pending' | 'submitting' | 'resolved' | 'error';
  selectedOptionId?: string;
  detail?: string;
}

export type AiWebgisAssistantPart =
  | AiWebgisAssistantTextPart
  | AiWebgisAssistantToolPart
  | AiWebgisAssistantClarifyPart
  | AiWebgisAssistantInteractionPart;

export interface AiWebgisInteractionDecision {
  cardId: string;
  promptId: string;
  decisionKind: string;
  optionId: string;
  value?: unknown;
}

export interface AiWebgisUserMessage {
  id: string;
  role: 'user';
  content: string;
  timestamp: string;
}

export interface AiWebgisAssistantMessage {
  id: string;
  role: 'assistant';
  parts: AiWebgisAssistantPart[];
  timestamp: string;
}

export type AiWebgisChatMessage = AiWebgisUserMessage | AiWebgisAssistantMessage;
