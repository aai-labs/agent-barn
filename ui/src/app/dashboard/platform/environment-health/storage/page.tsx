import { Metadata } from "next";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { StorageHealthPage } from "@/features/environment-health/components/storage-health-page";

export const metadata: Metadata = {
  title: "Environment Health: Storage | Agent Barn",
};

export default function StorageHealthRoute() {
  return (
    <PlatformAdminOnly>
      <StorageHealthPage />
    </PlatformAdminOnly>
  );
}
