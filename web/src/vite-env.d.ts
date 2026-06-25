/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_CESIUM_ION_TOKEN?: string;
  readonly VITE_TIANDITU_TOKEN?: string;
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_STANDALONE_URL?: string;
  readonly VITE_AGENT_TARGET?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
