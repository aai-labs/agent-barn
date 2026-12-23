"use client";

import { usePlatformView } from "@/features/organizations/hooks/use-platform-view";

import { useAnomalyDetection } from "./use-anomaly-detection";
import { useCanReadAnomalies } from "./use-can-read-anomalies";

/**
 * Where unusual activity shows for the viewer in the active Organization.
 *
 * `settings`: the Settings section, for Owners and Admins while the checks are on for the
 * platform. `activity`: the Organization page and each Agent's tab, which also need the
 * Organization's tier to include the checks. Both stay hidden until the answer arrives, so
 * nothing appears and then disappears. Platform View shows neither, so it does not ask.
 */
export function useAnomalyAvailability(): { settings: boolean; activity: boolean; isLoading: boolean } {
  const isPlatformView = usePlatformView();
  const canRead = useCanReadAnomalies() && !isPlatformView;
  const { settings, isLoading } = useAnomalyDetection({ enabled: canRead });
  const available = canRead && Boolean(settings?.platformEnabled);
  return {
    settings: available,
    activity: available && Boolean(settings?.tierAllows),
    isLoading: canRead && isLoading,
  };
}
