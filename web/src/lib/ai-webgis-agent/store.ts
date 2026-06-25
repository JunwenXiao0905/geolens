import { create } from 'zustand';
import type { AiWebgisLayerState, MapAction, MapBounds } from './actions';
import type { CesiumActionExecutor } from './cesium-executor';

// Import Cesium types dynamically to avoid issues
declare global {
  interface CesiumViewer {
    camera: any;
    dataSources: any;
    entities: any;
    scene: any;
    isDestroyed(): boolean;
  }
}

interface CameraState {
  lng: number;
  lat: number;
  zoom: number;
  heading: number;
  pitch: number;
}

interface FrontendMapSnapshot {
  layers: AiWebgisLayerState[];
  camera: CameraState;
  viewport: MapBounds | null;
}

interface MapState {
  // State authority
  layers: AiWebgisLayerState[];
  camera: CameraState;

  // Cesium viewer reference (set externally)
  viewer: CesiumViewer | null;

  // Executor reference (set by parent when viewer is ready)
  executor: CesiumActionExecutor | null;

  // Actions
  setViewer: (viewer: CesiumViewer | null) => void;
  setExecutor: (executor: CesiumActionExecutor | null) => void;
  execute: (action: MapAction) => Promise<{ ok: boolean; message?: string; errors?: string[] }>;
  getState: () => FrontendMapSnapshot;
  removeLayer: (layerId: string) => void;
  updateCamera: (camera: Partial<CameraState>) => void;
  updateLayers: (layers: AiWebgisLayerState[]) => void;
}

const RADIANS_TO_DEGREES = 180 / Math.PI;

function toDegrees(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value * RADIANS_TO_DEGREES : null;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function snapshotCamera(viewer: CesiumViewer | null, fallback: CameraState): CameraState {
  if (!viewer || viewer.isDestroyed()) return fallback;

  const cartographic = viewer.camera?.positionCartographic;
  const lng = toDegrees(cartographic?.longitude);
  const lat = toDegrees(cartographic?.latitude);
  const heading = toDegrees(viewer.camera?.heading);
  const pitch = toDegrees(viewer.camera?.pitch);

  return {
    lng: lng ?? fallback.lng,
    lat: lat ?? fallback.lat,
    zoom: fallback.zoom,
    heading: heading ?? fallback.heading,
    pitch: pitch ?? fallback.pitch,
  };
}

function snapshotViewport(viewer: CesiumViewer | null): MapBounds | null {
  if (!viewer || viewer.isDestroyed()) return null;

  const rectangle = viewer.camera?.computeViewRectangle?.(viewer.scene?.globe?.ellipsoid);
  if (!rectangle) return null;

  const west = toDegrees(rectangle.west);
  const south = toDegrees(rectangle.south);
  const east = toDegrees(rectangle.east);
  const north = toDegrees(rectangle.north);
  if (west === null || south === null || east === null || north === null) return null;

  return {
    west: west <= east ? clamp(west, -180, 180) : -180,
    south: clamp(south, -90, 90),
    east: west <= east ? clamp(east, -180, 180) : 180,
    north: clamp(north, -90, 90),
  };
}

export const useMapStore = create<MapState>((set, get) => ({
  // Initial state
  layers: [],
  camera: { lng: 116.4, lat: 39.9, zoom: 10, heading: 0, pitch: -90 },
  viewer: null,
  executor: null,

  // Set viewer reference
  setViewer: (viewer) => {
    set({ viewer });
  },

  // Set executor reference
  setExecutor: (executor) => {
    set({ executor });
    if (executor) {
      // Sync layers from executor
      set({ layers: executor.getLayerStates() });
    }
  },

  // Execute action using CesiumActionExecutor
  execute: async (action) => {
    const { executor } = get();
    if (!executor) {
      return { ok: false, message: 'Executor not initialized', errors: ['No executor'] };
    }

    const result = await executor.execute(action);
    if (result.ok) {
      // Sync layers after successful execution
      set({ layers: executor.getLayerStates() });
      return { ok: true, message: result.message };
    }
    return { ok: false, message: result.message, errors: result.errors };
  },

  // Get state for interrupt resume
  getState: () => {
    const { executor, viewer, camera, layers } = get();
    return {
      layers: executor ? executor.getLayerStates() : layers,
      camera: snapshotCamera(viewer, camera),
      viewport: snapshotViewport(viewer),
    };
  },

  // Remove layer
  removeLayer: (layerId) => {
    const { executor, layers } = get();
    if (!executor) {
      set({ layers: layers.filter((l) => l.id !== layerId) });
      return;
    }

    // Execute removal through executor
    executor.removeLayer(layerId).then((result) => {
      if (result.ok) {
        set({ layers: executor.getLayerStates() });
      }
    });
  },

  // Update camera state
  updateCamera: (camera) => {
    set((state) => ({ camera: { ...state.camera, ...camera } }));
  },

  // Update layers state
  updateLayers: (layers) => {
    set({ layers });
  },
}));
