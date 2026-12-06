"use client";

import { useAnomalyDetection } from "./use-anomaly-detection";
import { useCanReadAnomalies } from "./use-can-read-anomalies";

/**
 * Where unusual activity shows for the viewer in the active Organization.
 *
 * `settings`: the Settings section, for Owners and Admins while the checks are on for the
 * platform. `activity`: the Organization page and each Agent's tab, which also need the
 * Organization's tier to include the checks. Both stay hidden until the answer arrives, so
 * nothing appears and then disappears.
 */
export function useAnomalyAvailability(): { settings: boolean; activity: boolean; isLoading: boolean } {
  const canRead = useCanReadAnomalies();
  const { settings, isLoading } = useAnomalyDetection({ enabled: canRead });
  const available = canRead && Boolean(settings?.platformEnabled);
  return {
    settings: available,
    activity: available && Boolean(settings?.tierAllows),
    isLoading: canRead && isLoading,
  };
}
