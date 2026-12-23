import { ShieldAlert } from "lucide-react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";

/** What someone who is not a Platform admin sees in place of a Platform page. */
export function PlatformAdminRequired() {
  return (
    <div className="p-4 md:p-6">
      <Alert variant="destructive">
        <ShieldAlert className="size-4" />
        <AlertTitle>Platform admin access required</AlertTitle>
        <AlertDescription>You do not have permission to view this page.</AlertDescription>
      </Alert>
    </div>
  );
}
