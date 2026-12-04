import { Metadata } from "next";

import { OrganizationAnomaliesPage } from "@/features/anomalies/components/organization-anomalies-page";

export const metadata: Metadata = {
  title: "Unusual activity | Agent Barn",
};

export default function OrganizationUnusualActivityPage() {
  return <OrganizationAnomaliesPage />;
}
