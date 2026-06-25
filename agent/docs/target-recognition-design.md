# Target Recognition Design Draft

> Status: design memo only. This document was written from discussion on an older
> `codex/add-stac-geoai-tools` worktree that is known to lag behind the real
> active branch. Before implementation, first inspect the current branch and
> reconcile this design with the existing frontend-interaction agent and any
> newer graph/state contracts. Do not delete or bypass existing frontend
> interaction design while applying this memo.

## 1. Goal

Add a natural WebGIS target-recognition flow to AI WebGIS Agent:

1. The user loads an imagery coverage dataset from the existing dataset flow.
2. The map loads a GeoJSON coverage polygon and moves the camera to it.
3. The user asks questions such as:
   - 标注出这个区域的水体
   - 描述一下当前视角
   - 标注出这个区域的建筑物
4. The backend resolves the current viewport and loaded coverage layer from
   frontend state, crops the matching raster imagery ROI, runs the selected
   model workflow, writes generated results, and returns existing map actions.

The first version should prefer a small, demonstrable workflow over arbitrary
area support.

## 2. Ground Rules

- Do not add a parallel imagery API if the existing dataset loading flow can
  carry the experience.
- The visible base map is only a positioning aid. Model input must come from a
  backend-controlled raster source tied to a loaded coverage dataset.
- Target recognition should not treat arbitrary frontend tile URLs or STAC asset
  hrefs as trusted GeoJSON sources.
- Failed recognition must return clear errors and must not emit fake
  `load_geojson_layer` actions.
- Model dependencies and weights are optional runtime capabilities and must be
  checked lazily.

## 3. Demo Imagery And Coverage Datasets

Three GeoAI sample rasters were downloaded for investigation under:

```text
D:\projects\x-dimension-add-stac-geoai-tools\agents\ai-webgis-agent\data\imagery\
  whu_building_test.tif
  naip_water_test.tif
  s2_water_6bands.tif
```

These files are currently in the `D:\projects\x-dimension-add-stac-geoai-tools`
worktree, not the main project directory. When applying this design on the real
branch, either copy/download the files into that branch's backend data directory
or update the paths to the branch's actual absolute locations.

For the first target-recognition demo, integrate these two:

| Raster | Size | Bands | Resolution | Ground Size | Area | Primary Use |
|---|---:|---:|---:|---:|---:|---|
| `whu_building_test.tif` | 42.05 MB | RGB | 0.075 m | 400.12 m x 206.47 m | 0.0826 km2 | building, SAM, Moondream |
| `naip_water_test.tif` | 157.54 MB | RGB+NIR | 1 m | 5.39 km x 7.58 km | 40.86 km2 | water, SAM, Moondream |

Current absolute paths:

```text
D:\projects\x-dimension-add-stac-geoai-tools\agents\ai-webgis-agent\data\imagery\whu_building_test.tif
D:\projects\x-dimension-add-stac-geoai-tools\agents\ai-webgis-agent\data\imagery\naip_water_test.tif
```

Original download URLs:

```text
https://huggingface.co/datasets/giswqs/geospatial/resolve/main/whu_building_test.tif
https://huggingface.co/datasets/giswqs/geospatial/resolve/main/naip/naip_water_test.tif
```

Create two coverage GeoJSON files in the public data directory:

```text
public/data/ai-webgis-agent/whu-building-coverage.geojson
public/data/ai-webgis-agent/naip-water-coverage.geojson
```

Each file should contain a single polygon matching the raster coverage. The
properties should carry enough metadata for the backend to resolve model input:

```json
{
  "imagery_id": "whu_building_test",
  "raster_path": "agents/ai-webgis-agent/data/imagery/whu_building_test.tif",
  "resolution_m": 0.075,
  "bands": ["red", "green", "blue"],
  "result_kind": "imagery_coverage",
  "supported_tasks": [
    "building_extraction",
    "sam_prompt_segmentation",
    "moondream_describe"
  ]
}
```

```json
{
  "imagery_id": "naip_water_test",
  "raster_path": "agents/ai-webgis-agent/data/imagery/naip_water_test.tif",
  "resolution_m": 1.0,
  "bands": ["red", "green", "blue", "nir"],
  "result_kind": "imagery_coverage",
  "supported_tasks": [
    "water_segmentation",
    "sam_prompt_segmentation",
    "moondream_describe"
  ]
}
```

Register both coverage files in the existing static dataset metadata/catalog so
the user can discover them through "有哪些数据可以加载" and load them like any
other GeoJSON layer.

## 4. Frontend State Requirements

The current older branch only obtains frontend state at Executor time through
`request_state`. The real branch reportedly has a dedicated frontend-interaction
agent. Implementation should reuse that agent rather than inventing a second
state channel.

The target-recognition workflow needs frontend state before model execution:

```json
{
  "layers": [
    {
      "id": "whu-building-coverage",
      "name": "WHU 建筑识别样例影像覆盖面",
      "source": "/data/ai-webgis-agent/whu-building-coverage.geojson",
      "visible": true,
      "metadata": {
        "resultKind": "imagery_coverage",
        "imageryId": "whu_building_test"
      }
    }
  ],
  "camera": {
    "lng": 0,
    "lat": 0,
    "zoom": 0,
    "heading": 0,
    "pitch": 0
  },
  "viewport": {
    "west": 0,
    "south": 0,
    "east": 0,
    "north": 0
  }
}
```

Required frontend additions:

- Maintain `viewport` bounds in map state, not only camera center.
- Compute bounds from Cesium viewer state, preferably on camera move end.
- Include loaded layer metadata in state, especially coverage layer identity.
- Let the existing frontend-interaction agent request this state when a target
  recognition task needs the current view.

If the current branch already has these fields, adapt this design to match the
actual names and schemas.

## 5. Agent Responsibility

The newer branch has a frontend-interaction agent. Prefer this graph-level split:

```text
Planner
-> Manager
-> FrontendInteractionAgent, when current viewport/layers are needed
-> TargetRecognitionAgent
-> Reviewer
-> Manager
-> Executor
```

The exact graph edges must be corrected against the current branch before
implementation. The intended responsibilities are:

- Planner: classify user intent into target-recognition subtasks.
- FrontendInteractionAgent: request current frontend state and return a state
  snapshot to the graph.
- TargetRecognitionAgent: resolve imagery, crop ROI, route model workflow, and
  return structured actions or summaries.
- Executor: keep final map-action normalization and timeline emission.

If adding a new graph node is too disruptive, target-recognition execution can
temporarily remain a deterministic CoderAgent branch. Long term, a dedicated
TargetRecognitionAgent is cleaner because it owns imagery/model execution rather
than code generation.

## 6. Target Recognition Task Types

Initial tasks:

```text
target_extract_buildings
target_segment_water
target_prompt_segment
target_describe_view
```

Natural-language routing examples:

| User request | Preferred task | Required imagery |
|---|---|---|
| 标注出这个区域的建筑物 | `target_extract_buildings` | high-res RGB, WHU coverage |
| 标注出这个区域的水体 | `target_segment_water` | NAIP RGB+NIR coverage |
| 标注出这个区域的树木/道路/车辆 | `target_prompt_segment` | high-res RGB coverage |
| 描述一下当前视角 / 当前视角有什么 | `target_describe_view` | RGB preview from any coverage |

Routing must check both intent and imagery capability. If the current viewport
does not intersect a loaded coverage dataset, return a clarification or clear
error:

```text
当前视角没有加载可用于目标识别的影像覆盖面。请先加载 WHU/NAIP 演示影像覆盖面。
```

## 7. Service Decomposition

Use service modules underneath the agent. Do not put model-specific code inside
the graph node.

Suggested modules:

```text
ai_webgis_agent/modules/imagery/
  models.py
  coverage.py
  roi.py
  preview.py

ai_webgis_agent/modules/target_recognition/
  models.py
  service.py
  building.py
  water.py
  sam.py
  moondream.py
  postprocess.py
```

### 7.1 Imagery Resolution

Resolve active imagery from frontend state:

1. Read visible loaded layers.
2. Find layers whose metadata/properties mark them as `imagery_coverage`.
3. Intersect their coverage polygons with `viewport`.
4. Pick the largest overlap if unambiguous.
5. If multiple overlaps are plausible, ask the user to choose.
6. If none overlap, return a controlled error.

### 7.2 ROI Crop

Model execution should operate on a cropped backend raster, not a frontend map
screenshot.

Input:

```json
{
  "imagery_id": "naip_water_test",
  "viewport": {"west": 0, "south": 0, "east": 0, "north": 0}
}
```

Process:

1. Transform viewport bounds into the raster CRS.
2. Intersect with raster bounds.
3. Enforce max ROI limits by task.
4. Read a raster window.
5. Write a generated ROI GeoTIFF:

```text
public/data/ai-webgis-agent/generated/{run_id}-{imagery_id}-roi.tif
```

Suggested limits:

- WHU building: allow full image for the first demo.
- NAIP water: default to current viewport ROI; cap at 1-4 km2 until runtime cost
  is measured.
- SAM: cap by pixels, for example 1024x1024 or 2048x2048.
- Moondream: render a preview PNG, not the full raster.

### 7.3 Output Contract

Extraction tasks return existing action shapes:

```json
{
  "success": true,
  "type": "target_segment_water",
  "source_url": "/data/ai-webgis-agent/generated/run-water.geojson",
  "feature_count": 42,
  "bounds": {"west": 0, "south": 0, "east": 0, "north": 0},
  "actions": [
    {"type": "load_geojson_layer"},
    {"type": "fit_bounds"},
    {"type": "show_analysis_summary"}
  ]
}
```

Description tasks return assistant text or a `show_analysis_summary` action and
should not create a map layer by default.

## 8. Model Workflows

### 8.1 Building Extraction

Primary first-demo model:

```text
GeoAI WHU building segmentation
HuggingFace repo: giswqs/whu-building-unetplusplus-efficientnet-b4
```

Expected call pattern:

```python
geoai.timm_segmentation_from_hub(
    input_path=roi_tif,
    output_path=mask_tif,
    repo_id="giswqs/whu-building-unetplusplus-efficientnet-b4",
    window_size=512,
    overlap=256,
    batch_size=4,
)
geoai.orthogonalize(mask_tif, output_geojson)
```

Requirements:

- RGB high-resolution GeoTIFF.
- Python packages: `geoai-py`, `torch`, `timm`,
  `segmentation-models-pytorch`, plus raster/GIS dependencies such as
  `rasterio`, `geopandas`, `shapely` as required by GeoAI.
- Model weights downloaded from HuggingFace/ModelScope or pre-seeded cache.
- GPU recommended; CPU may be slow but WHU demo image is small enough for
  experimentation.

### 8.2 Water Segmentation

Primary first-demo model:

```text
GeoAI segment_water / OmniWaterMask
Input: naip_water_test.tif, band_order="naip"
```

Expected call pattern:

```python
geoai.segment_water(
    input_path=roi_tif,
    band_order="naip",
    output_raster=mask_tif,
    output_vector=output_geojson,
)
```

Requirements:

- NAIP RGB+NIR works for the demo.
- Sentinel/Landsat water workflows usually benefit from multispectral bands.
- Model/cache dependencies are managed by the GeoAI water stack. Treat missing
  packages or model files as controlled errors.

### 8.3 SAM Prompt Segmentation

Purpose: generic visible-object segmentation when the user asks to mark an
object class outside the dedicated building/water routes.

Expected flow:

```text
ROI RGB GeoTIFF or preview
-> SamGeo/SAM text prompt
-> mask raster
-> polygonize/vectorize
-> generated GeoJSON
```

Requirements:

- High-resolution RGB input where the target is visually clear.
- SAM/SamGeo model weights, which may be large.
- GPU strongly recommended.
- Prompt should be bounded: short text, no arbitrary code or filesystem paths.

### 8.4 Moondream Description

Purpose: semantic fallback and visual question answering, not GeoJSON production.

Expected flow:

```text
ROI RGB preview PNG
-> Moondream caption/VQA
-> assistant text / summary
```

Requirements:

- RGB preview image.
- Moondream model weights or package-managed model download.
- CPU may work slowly; GPU recommended for responsive demo.

Moondream output should not be treated as authoritative geometry. If it returns
points/boxes later, a separate pixel-to-map conversion design is required before
loading map layers.

## 9. Model Weights And Runtime Conditions

All model dependencies must be lazy-loaded and guarded.

Recommended configuration:

```text
TARGET_RECOGNITION_ENABLED=true
GEOAI_MODEL_CACHE_DIR=agents/ai-webgis-agent/data/models
GEOAI_MAX_ROI_PIXELS=4194304
GEOAI_MAX_WATER_ROI_SQKM=4
GEOAI_BUILDING_MODEL_REPO=giswqs/whu-building-unetplusplus-efficientnet-b4
```

Model download policy:

- Do not download models implicitly during a user-facing request unless the UX
  explicitly allows a long first-run delay.
- Prefer a setup command or admin task that pre-downloads weights into
  `data/models`.
- Support HuggingFace and, if needed for network reliability, ModelScope mirrors.
- If weights are absent, return a clear `MISSING_MODEL` or `MISSING_DEPENDENCY`
  error and no map action.

Minimum practical runtime:

| Capability | CPU | Recommended GPU | Notes |
|---|---:|---:|---|
| WHU building | possible for small ROI | 6-8 GB VRAM | demo image is small |
| Water segmentation | possible, measure first | 4-8 GB VRAM | ROI cap important |
| SAM/SamGeo | not ideal | 8-16 GB VRAM | heavy weights |
| Moondream | possible slowly | 4-8 GB VRAM | text-only output |

## 10. Frontend Experience

The first demo can remain natural without a box-selection tool:

1. User asks: `有哪些数据可以加载`.
2. The assistant offers the WHU and NAIP coverage datasets.
3. User chooses one.
4. Existing map action loads the coverage polygon and fits bounds.
5. User asks: `标注出这个区域的水体` or `描述一下当前视角`.
6. Frontend-interaction agent requests current state.
7. TargetRecognitionAgent executes the matching workflow.
8. Executor streams generated map actions.

Later enhancements:

- Add explicit box selection.
- Add an input attachment card for selected ROI.
- Add task availability chips based on active coverage.
- Add progress events for long-running inference.

## 11. Validation Plan

Backend tests:

- Coverage dataset metadata is discoverable through existing dataset tools.
- Frontend state with a loaded coverage layer resolves to the correct imagery.
- Viewport outside coverage returns a controlled error.
- ROI crop respects max area and pixel limits.
- Building/water model calls can be mocked and produce valid action contracts.
- Missing model/dependency returns errors with `actions=[]`.

Frontend tests:

- Loading coverage datasets adds normal layers.
- `request_state` includes `viewport` and loaded coverage metadata.
- Generated `load_geojson_layer` actions appear in the layer panel.

E2E tests:

1. Load WHU coverage dataset.
2. Ask `标注出这个区域的建筑物`.
3. Verify generated building layer appears.
4. Load NAIP coverage dataset.
5. Ask `标注出这个区域的水体`.
6. Verify generated water layer appears.
7. Ask `描述一下当前视角`.
8. Verify assistant text/summary appears and no fake layer is added.

## 12. Open Questions For Current Branch Reconciliation

- What is the current frontend-interaction agent's exact node name and state
  schema?
- Does it already request `viewport` bounds, or only `layers/camera`?
- How are loaded layer metadata and GeoJSON feature properties represented in
  frontend state?
- Does Manager route through the frontend-interaction agent before execution, or
  should TargetRecognitionAgent request it directly?
- Are current branch task types still under CoderAgent, or is there already a
  generic tool/agent execution abstraction?
- Is there an existing generated-output helper that should own ROI GeoTIFF,
  preview PNG, mask TIFF, and GeoJSON paths?

Resolve these questions before implementing. The design intent is stable, but
the graph wiring must match the real branch, not this older worktree.
