/* Shared browser/API contracts. Declaration-only: no runtime JavaScript is emitted. */
interface Window {
  PLANLINE_PREVIEW?: boolean;
  pywebview?: {
    api?: {
      close_window?: () => Promise<void>;
    };
  };
}

interface PlanlineHealthResponse {
  status?: string;
  version?: string;
  detector_weights_present?: boolean;
  ocr_available?: boolean;
  dimension_association_available?: boolean;
  manual_geometry_available?: boolean;
}

interface UpdateCheckResponse {
  detail?: string;
  current_version?: string;
  latest_version?: string;
  release_url?: string;
  release_notes?: string;
  status?: string;
  install_available?: boolean;
  installer_size?: number;
  message?: string;
}

interface UpdateInstallResponse {
  detail?: string;
  version?: string;
  message?: string;
}
