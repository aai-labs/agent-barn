import { createFileRoute } from "@tanstack/react-router";
import { PlatformTemplatesPage } from "@/features/templates/components/platform-templates-page";

function PlatformTemplatesRoute() {
  return <PlatformTemplatesPage />;
}

export const Route = createFileRoute("/_app/dashboard/platform/templates/")({
  component: PlatformTemplatesRoute,
});
