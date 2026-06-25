import type { AiWebgisLayerResultKind, AiWebgisLayerState, LoadGeoJsonLayerAction } from './actions';
import type { CesiumLayerRemovalResult } from './cesium-executor';

const generatedOutputPattern = /\/data\/ai-webgis-agent\/generated\/[^?#]+\.geojson(?:[?#].*)?$/;

export function inferLayerResultKind(action: LoadGeoJsonLayerAction): AiWebgisLayerResultKind {
  if (action.source.metadata?.resultKind) return action.source.metadata.resultKind;
  if (action.source.metadata?.generated) return 'generated_analysis';
  return generatedOutputPattern.test(action.source.url) ? 'generated_analysis' : 'static_dataset';
}

export function createManagedLayerFromAction(action: LoadGeoJsonLayerAction): AiWebgisLayerState {
  const metadata = action.source.metadata;
  const layer: AiWebgisLayerState = {
    id: action.layerId,
    name: action.layerName,
    visible: true,
    source: action.source.url,
    resultKind: inferLayerResultKind(action),
    removable: true,
    datasetId: metadata?.datasetId,
  };
  if (metadata?.imageryId) layer.imageryId = metadata.imageryId;
  if (metadata?.sourceModel) layer.sourceModel = metadata.sourceModel;
  if (metadata?.targetClass) layer.targetClass = metadata.targetClass;
  if (metadata?.sourceViewport) layer.sourceViewport = metadata.sourceViewport;
  if (metadata?.sourceRoi) layer.sourceRoi = metadata.sourceRoi;
  if (metadata?.supportedTasks) layer.supportedTasks = metadata.supportedTasks;
  return layer;
}

export function upsertManagedLayer(layers: AiWebgisLayerState[], layer: AiWebgisLayerState): AiWebgisLayerState[] {
  const index = layers.findIndex((current) => current.id === layer.id);
  if (index === -1) return [...layers, layer];

  const next = [...layers];
  next[index] = layer;
  return next;
}

export function updateManagedLayerVisibility(
  layers: AiWebgisLayerState[],
  layerId: string,
  visible: boolean,
): AiWebgisLayerState[] {
  return layers.map((layer) => (layer.id === layerId ? { ...layer, visible } : layer));
}

export function applyManagedLayerRemoval(
  layers: AiWebgisLayerState[],
  result: CesiumLayerRemovalResult,
): AiWebgisLayerState[] {
  if (!result.ok) return layers;
  return layers.filter((layer) => layer.id !== result.layerId);
}
