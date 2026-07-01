/**
 * MapAction contract — the single source of truth for the structured map actions
 * the LangGraph backend streams to the frontend (mirrors the backend Pydantic
 * schemas in agent/ai_webgis_agent/schemas/action.py).
 *
 * Types are derived from the Zod schemas via `z.infer`; `validateMapAction` is the
 * runtime guard used by the Cesium executor before executing an action. This replaces
 * the former hand-written validator.ts (parity preserved on accept/reject).
 */
import { z } from 'zod';

// ===================== shared primitives =====================

export const AiWebgisLayerResultKindSchema = z.enum([
  'static_dataset',
  'uploaded_dataset',
  'generated_analysis',
  'runtime_result',
  'imagery_coverage',
]);

/**
 * Bounding box: 4 finite numbers, west ≤ east, south ≤ north,
 * longitude within [-180, 180], latitude within [-90, 90].
 */
export const MapBoundsSchema = z
  .object({
    west: z.number().finite().min(-180).max(180),
    south: z.number().finite().min(-90).max(90),
    east: z.number().finite().min(-180).max(180),
    north: z.number().finite().min(-90).max(90),
  })
  .refine((b) => b.west <= b.east, { message: 'bounds.west must be less than or equal to bounds.east' })
  .refine((b) => b.south <= b.north, { message: 'bounds.south must be less than or equal to bounds.north' });

export const GeoJsonLayerStyleSchema = z.object({
  strokeColor: z.string().min(1),
  fillColor: z.string().min(1),
  strokeWidth: z.number().finite().positive(),
  fillOpacity: z.number().finite().min(0).max(1),
});

const CoordSystemSchema = z.enum(['gcj02', 'wgs84']).nullish();
const RouteModeSchema = z.enum(['driving', 'walking', 'transit']).nullish();

// ===================== load_geojson_layer metadata =====================

const SourceRoiSchema = z
  .object({
    bounds: MapBoundsSchema.optional(),
    width: z.number().finite().positive().optional(),
    height: z.number().finite().positive().optional(),
    pixelCount: z.number().finite().positive().optional(),
    areaSqKm: z.number().finite().positive().optional(),
  })
  .optional();

const LayerSourceMetadataSchema = z
  .object({
    resultKind: AiWebgisLayerResultKindSchema.optional(),
    datasetId: z.string().min(1).optional(),
    imageryId: z.string().min(1).optional(),
    sourceModel: z.string().min(1).optional(),
    targetClass: z.string().min(1).optional(),
    sourceViewport: MapBoundsSchema.optional(),
    sourceRoi: SourceRoiSchema,
    supportedTasks: z.array(z.string().min(1)).optional(),
    generated: z.boolean().optional(),
  })
  .refine((m) => m.sourceModel !== 'moondream', {
    message: 'source.metadata.sourceModel "moondream" cannot be used for load_geojson_layer actions',
  });

const LoadLayerSourceSchema = z.object({
  kind: z.literal('url'),
  url: z.string().min(1),
  metadata: LayerSourceMetadataSchema.optional(),
});

// ===================== action variants =====================

export const LoadGeoJsonLayerActionSchema = z.object({
  type: z.literal('load_geojson_layer'),
  layerId: z.string().min(1),
  layerName: z.string().min(1),
  source: LoadLayerSourceSchema,
  style: GeoJsonLayerStyleSchema,
  bounds: MapBoundsSchema.optional(),
});

export const FitBoundsActionSchema = z.object({
  type: z.literal('fit_bounds'),
  bounds: MapBoundsSchema,
  padding: z.number().finite().min(0).optional(),
});

export const SetLayerVisibilityActionSchema = z.object({
  type: z.literal('set_layer_visibility'),
  layerId: z.string().min(1),
  visible: z.boolean(),
});

const AnalysisMetricSchema = z.object({
  label: z.string().min(1),
  value: z.string().min(1),
});

export const ShowAnalysisSummaryActionSchema = z.object({
  type: z.literal('show_analysis_summary'),
  title: z.string().min(1),
  summary: z.string().min(1),
  metrics: z.array(AnalysisMetricSchema).optional(),
});

export const POIItemSchema = z.object({
  id: z.string().optional(),
  name: z.string().min(1),
  address: z.string().nullable().optional(),
  location: z.string(),
  rating: z.number().nullable().optional(),
  cost: z.number().nullable().optional(),
  distance: z.number().nullable().optional(),
});

export const POISearchResultActionSchema = z.object({
  type: z.literal('poi_search_result'),
  layerId: z.string().min(1).optional(),
  layerName: z.string().min(1).optional(),
  query: z.string().min(1),
  location: z.string(),
  pois: z.array(POIItemSchema),
  total_count: z.number().finite().min(0),
  limit: z.number().finite().positive().optional(),
  page: z.number().finite().positive().optional(),
});

const RouteEndpointSchema = z.object({
  name: z.string().min(1),
  location: z.string().optional(),
});

const RouteStepSchema = z.object({
  instruction: z.string(),
  distance: z.number(),
  duration: z.number(),
});

export const RouteLayerActionSchema = z.object({
  type: z.literal('route_layer'),
  routeId: z.string().min(1),
  routeName: z.string().min(1),
  polyline: z.string().min(1),
  origin: RouteEndpointSchema,
  destination: RouteEndpointSchema,
  distance: z.number().finite().min(0),
  duration: z.number().finite().min(0),
  steps: z.array(RouteStepSchema),
  coordSystem: CoordSystemSchema,
  mode: RouteModeSchema,
});

export const RequestLocationActionSchema = z.object({
  type: z.literal('request_location'),
  reason: z.string().min(1),
  fallback_prompt: z.string().min(1),
});

export const MarkLocationActionSchema = z.object({
  type: z.literal('mark_location'),
  name: z.string().min(1),
  location: z
    .string()
    .min(1)
    .refine(
      (s) => /^\s*-?\d+(\.\d+)?\s*,\s*-?\d+(\.\d+)?\s*$/.test(s),
      { message: 'location must be in "lng,lat" format' },
    ),
  description: z.string().nullable().optional(),
  coordSystem: CoordSystemSchema,
});

export const FlyToActionSchema = z.object({
  type: z.literal('fly_to'),
  lng: z.number().finite().min(-180).max(180),
  lat: z.number().finite().min(-90).max(90),
  height: z.number().finite().min(0),
  duration: z.number().finite().min(0).optional(),
});

const LngLatTupleSchema = z.tuple([
  z.number().finite().min(-180).max(180),
  z.number().finite().min(-90).max(90),
]);

const PolygonStyleSchema = z
  .object({
    fill: z.string().min(1).optional(),
    stroke: z.string().min(1).optional(),
    strokeWidth: z.number().finite().positive().optional(),
  })
  .optional();

export const AddPolygonActionSchema = z.object({
  type: z.literal('add_polygon'),
  id: z.string().min(1),
  coordinates: z.array(LngLatTupleSchema).min(3),
  style: PolygonStyleSchema,
});

export const RemoveLayerActionSchema = z.object({
  type: z.literal('remove_layer'),
  layerId: z.string().min(1),
});

const CoordPointSchema = z.object({
  lng: z.number().finite().min(-180).max(180),
  lat: z.number().finite().min(-90).max(90),
});

export const MeasureDistanceActionSchema = z.object({
  type: z.literal('measure_distance'),
  from: CoordPointSchema,
  to: CoordPointSchema,
});

// ===================== discriminated union =====================

export const MapActionSchema = z.discriminatedUnion('type', [
  LoadGeoJsonLayerActionSchema,
  FitBoundsActionSchema,
  SetLayerVisibilityActionSchema,
  ShowAnalysisSummaryActionSchema,
  POISearchResultActionSchema,
  RouteLayerActionSchema,
  RequestLocationActionSchema,
  MarkLocationActionSchema,
  FlyToActionSchema,
  AddPolygonActionSchema,
  RemoveLayerActionSchema,
  MeasureDistanceActionSchema,
]);

// ===================== derived types =====================

export type AiWebgisLayerResultKind = z.infer<typeof AiWebgisLayerResultKindSchema>;
export type MapBounds = z.infer<typeof MapBoundsSchema>;
export type GeoJsonLayerStyle = z.infer<typeof GeoJsonLayerStyleSchema>;
export type LoadGeoJsonLayerAction = z.infer<typeof LoadGeoJsonLayerActionSchema>;
export type FitBoundsAction = z.infer<typeof FitBoundsActionSchema>;
export type SetLayerVisibilityAction = z.infer<typeof SetLayerVisibilityActionSchema>;
export type ShowAnalysisSummaryAction = z.infer<typeof ShowAnalysisSummaryActionSchema>;
export type POIItem = z.infer<typeof POIItemSchema>;
export type POISearchResultAction = z.infer<typeof POISearchResultActionSchema>;
export type RouteLayerAction = z.infer<typeof RouteLayerActionSchema>;
export type RequestLocationAction = z.infer<typeof RequestLocationActionSchema>;
export type MarkLocationAction = z.infer<typeof MarkLocationActionSchema>;
export type FlyToAction = z.infer<typeof FlyToActionSchema>;
export type AddPolygonAction = z.infer<typeof AddPolygonActionSchema>;
export type RemoveLayerAction = z.infer<typeof RemoveLayerActionSchema>;
export type MeasureDistanceAction = z.infer<typeof MeasureDistanceActionSchema>;

export type MapAction = z.infer<typeof MapActionSchema>;
export type MapActionType = MapAction['type'];

// ===================== validation shim (compatible return shape) =====================

export interface ActionValidationSuccess {
  ok: true;
  action: MapAction;
}
export interface ActionValidationFailure {
  ok: false;
  errors: string[];
}
export type ActionValidationResult = ActionValidationSuccess | ActionValidationFailure;

/**
 * Validate an unknown value as a MapAction. Returns `{ ok, action }` on success or
 * `{ ok: false, errors }` with human-readable, path-prefixed messages on failure.
 * Drop-in replacement for the former validator.ts export.
 */
export function validateMapAction(value: unknown): ActionValidationResult {
  const parsed = MapActionSchema.safeParse(value);
  if (parsed.success) {
    return { ok: true, action: parsed.data };
  }
  const errors = parsed.error.issues.map((i) =>
    i.path.length > 0 ? `${i.path.join('.')}: ${i.message}` : i.message,
  );
  return { ok: false, errors };
}
